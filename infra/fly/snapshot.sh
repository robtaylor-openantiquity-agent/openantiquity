#!/usr/bin/env bash
# Copy the live database into the previews' template, the database `site` on
# the template machine (infra/README.md, "The nightly copy"; Decision 0045).
#
# It runs on a machine of the app openantiquity-snapshot, in the pinned PostGIS
# image, which has bash, psql, pg_dump and pg_restore and no Python. Fly
# writes this file into the machine (`--file-local`, infra/fly_snapshot.py).
#
# It reads three settings from its environment:
#   DATABASE_URL         the live cluster's pooled address, a read-only login
#   TEMPLATE_PGPASSWORD  the template's `postgres` password
#   TEMPLATE_HOST        the template machine's private name
# and SNAPSHOT_WORK, the folder the dump is written to, /var/tmp/snapshot unless set.
#
# The live database is dumped to this machine's disk and then restored, never
# piped: a restore is slower than a dump, and the live server cut a piped one
# off after eight minutes. The copy is restored into `incoming` and checked,
# and only then swapped for `site` in one transaction. A fork taken at any
# moment gets a whole copy, the new one or the last good one.
#
# It prints one line for each step, with the time in UTC, and never either
# secret. What the Postgres tools say passes through a filter that drops any
# line holding a connection address.

set -uo pipefail

work="${SNAPSHOT_WORK:-/var/tmp/snapshot}"
made_incoming=""

say() {
    printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

# Drop every line that could hold an address, a login or a password.
redact() {
    grep -v -i -E '://|@|password|pgbouncer\.|direct\.|host=|user=' || true
}

# Run a Postgres tool. What it says goes through `redact`; its own status is returned.
quietly() {
    local status
    "$@" >"$work/tool.log" 2>&1
    status=$?
    redact <"$work/tool.log" >&2
    return "$status"
}

# psql on the template machine, with its own password and nothing of the live database's.
template() {
    PGPASSWORD="$TEMPLATE_PGPASSWORD" quietly psql -X -v ON_ERROR_STOP=1 -At \
        -h "$TEMPLATE_HOST" -U postgres "$@"
}

fail() {
    trap - TERM INT
    if [[ -n "$made_incoming" ]]; then
        template -d postgres -c "DROP DATABASE IF EXISTS incoming WITH (FORCE)" || true
    fi
    say "failed: $1"
    exit 1
}

# Every table in `public` and its rows, one `name|count` line each, in one statement.
COUNT_SQL="SELECT c.relname || '|' || (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') ORDER BY c.relname"

# The live database, counted into the file named.
count_live() {
    quietly psql -X -v ON_ERROR_STOP=1 -At -d "$direct" -o "$1" -c "$COUNT_SQL"
}

# Each problem with the copy, one line each: a live table missing from it, or a
# count outside what the live table held before the dump and after it.
check_counts() {
    {
        sed 's/^/before|/' "$work/before.txt"
        sed 's/^/after|/' "$work/after.txt"
        sed 's/^/copy|/' "$work/restored.txt"
    } | awk -F'|' '
        $1 == "before" { before[$2] = $3 + 0 }
        $1 == "after" { after[$2] = $3 + 0 }
        $1 == "copy" { copy[$2] = $3 + 0 }
        END {
            for (t in before) {
                if (!(t in after)) { print "the live table " t " was gone after the dump"; continue }
                if (!(t in copy)) { print "the table " t " is missing from the copy"; continue }
                low = before[t] < after[t] ? before[t] : after[t]
                high = before[t] < after[t] ? after[t] : before[t]
                if (copy[t] < low || copy[t] > high) {
                    print "the table " t " has " copy[t] " rows in the copy, and " low " to " high " live"
                }
            }
            for (t in after) if (!(t in before)) print "the live table " t " appeared during the dump"
        }'
}

for name in DATABASE_URL TEMPLATE_PGPASSWORD TEMPLATE_HOST; do
    [[ -n "${!name:-}" ]] || fail "$name isn't set"
done

# pg_dump needs the cluster's direct address, and the secret holds the pooled one.
case "$DATABASE_URL" in
    postgres://*@* | postgresql://*@*) ;;
    *) fail "DATABASE_URL isn't a Postgres address with a login" ;;
esac
after_login="${DATABASE_URL##*@}"
[[ "$after_login" == pgbouncer.* ]] ||
    fail "DATABASE_URL's host doesn't start pgbouncer., so it isn't the live cluster's pooled address"
direct="${DATABASE_URL%@*}@direct.${after_login#pgbouncer.}"

trap 'fail "stopped by a signal"' TERM INT
mkdir -p "$work" || fail "the work folder $work couldn't be made"
# A dump left by a run that was cut short.
rm -rf "$work/dump"

say "counting the live tables"
count_live "$work/before.txt" || fail "the live tables couldn't be counted before the dump"
[[ -s "$work/before.txt" ]] || fail "the live database has no tables in public"

dumped_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
say "dumping the live database"
quietly pg_dump -d "$direct" -Fd -j 2 -Z zstd:3 --no-owner --no-privileges \
    --exclude-extension=pg_stat_monitor --exclude-extension=pgaudit -f "$work/dump" ||
    fail "the dump of the live database failed, and the template is as it was"
say "dumped $(du -sh "$work/dump" | cut -f1)"

say "counting the live tables again"
count_live "$work/after.txt" || fail "the live tables couldn't be counted after the dump"

say "making incoming on the template"
template -d postgres -c "DROP DATABASE IF EXISTS incoming WITH (FORCE)" ||
    fail "a leftover incoming couldn't be dropped"
template -d postgres -c "DROP DATABASE IF EXISTS site_old WITH (FORCE)" ||
    fail "a leftover site_old couldn't be dropped"
made_incoming=yes
template -d postgres -c "CREATE DATABASE incoming" || fail "incoming couldn't be made"

say "restoring into incoming"
PGPASSWORD="$TEMPLATE_PGPASSWORD" PGOPTIONS="-c maintenance_work_mem=128MB" quietly pg_restore \
    -h "$TEMPLATE_HOST" -U postgres -d incoming -j 2 --no-owner --no-privileges "$work/dump" ||
    fail "the restore into incoming failed"

say "checking the copy's tables against the live ones"
template -d incoming -o "$work/restored.txt" -c "$COUNT_SQL" ||
    fail "the copy's tables couldn't be counted"
problems="$(check_counts)"
if [[ -n "$problems" ]]; then
    others=$(($(printf '%s\n' "$problems" | wc -l) - 1))
    more=""
    if ((others > 0)); then more=", and $others more"; fi
    fail "$(printf '%s\n' "$problems" | head -n 1)$more"
fi

say "vacuuming incoming"
template -d incoming -c "VACUUM (ANALYZE)" || fail "incoming couldn't be vacuumed"
template -d postgres -c "COMMENT ON DATABASE incoming IS 'dumped $dumped_at'" ||
    fail "incoming couldn't be stamped"

template -d postgres -o "$work/site.txt" -c "SELECT 1 FROM pg_database WHERE datname = 'site'" ||
    fail "the template couldn't say whether it has a site"
swap="ALTER DATABASE incoming RENAME TO site"
if [[ -s "$work/site.txt" ]]; then
    swap="ALTER DATABASE site RENAME TO site_old; $swap"
fi
say "swapping incoming in for site"
# Nothing may be connected to a database that is renamed. One statement string
# is one transaction: both names change, or neither does.
template -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('site', 'incoming') AND pid <> pg_backend_pid(); $swap" ||
    fail "incoming couldn't be swapped in for site"
made_incoming=""

if [[ -s "$work/site.txt" ]]; then
    say "dropping the last copy"
    template -d postgres -c "DROP DATABASE site_old WITH (FORCE)" ||
        fail "the new copy is in place, and site_old couldn't be dropped"
fi
# A fork taken after this has no log to replay.
template -d postgres -c "CHECKPOINT" || fail "the new copy is in place, and the checkpoint failed"
rm -rf "$work/dump"
say "done: site holds the live database as dumped at $dumped_at"
