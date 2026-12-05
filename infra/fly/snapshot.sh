#!/usr/bin/env bash
# Copy the live database into the previews' template, the database `site` on
# the template machine (infra/README.md, "The nightly copy"; Decision 0045).
#
# It runs on a machine of the app openantiquity-snapshot, in the pinned PostGIS
# image, which has bash, psql, pg_dump and pg_restore and no Python. Fly
# writes this file into the machine (`--file-local`, infra/fly_snapshot.py).
#
# It reads four settings from its environment:
#   DATABASE_URL         the live cluster's pooled address, a read-only login
#   TEMPLATE_PGPASSWORD  the template's `postgres` password
#   TEMPLATE_WAKE        the template app's private address, which starts its machine
#   TEMPLATE_HOST        the template machine's own name, used for all the work
# and SNAPSHOT_WORK, the folder the dump is written to, /var/tmp/snapshot unless
# set, and SNAPSHOT_WAKE_SECONDS, how long to wait for the template, 180 unless set.
#
# One session on the live database counts every table of `public` and runs the
# dump inside one exported snapshot, so the dump holds exactly the rows counted.
# The dump goes to this machine's disk and is then restored, never piped: a
# restore is slower than a dump, and the live server cut a piped one off after
# eight minutes. The template is woken after the dump, and the copy takes a
# lock on it so that no other copy can run at once. The copy is restored into
# `incoming`, counted again, and swapped for `site` in one transaction only
# when the two listings are identical. A fork taken at any moment gets a whole
# copy, the new one or the last good one. Then the template is stopped.
#
# It prints one line for each step, with the time in UTC, and never either
# secret. The live password reaches the tools in PGPASSWORD, never on a
# command line. What the Postgres tools say passes through a filter that drops
# any line holding a connection address.

set -uo pipefail

work="${SNAPSHOT_WORK:-/var/tmp/snapshot}"
wake_seconds="${SNAPSHOT_WAKE_SECONDS:-180}"
# The copy's advisory lock on the template, held for the whole of its work.
# fly_snapshot.py's `age` looks for it before it stops the template.
LOCK_KEY=4507001
STOP_SQL="COPY (SELECT 1) TO PROGRAM 'pg_ctl stop -m fast --no-wait'"
made_incoming=""
holds_lock=""
lock_pid=""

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

# Stop the template from inside, with a clean shutdown that writes a checkpoint,
# so a fork taken later has no log to replay. The server ends the very session
# that asks, so psql reports the program failed and the connection was ended:
# that is the stop working.
stop_template() {
    local said
    if said="$(PGPASSWORD="$TEMPLATE_PGPASSWORD" psql -X -At -h "$TEMPLATE_HOST" -U postgres \
        -d postgres -c "$STOP_SQL" 2>&1)" ||
        grep -q -E 'terminating connection due to administrator command|program "pg_ctl stop' <<<"$said"; then
        say "stopped the template"
    else
        say "the template's stop gave an unexpected answer: $(redact <<<"$said" | head -n 1)"
    fi
}

# Take the copy's lock in a session of its own, kept open until the copy ends.
# The answer is read from a file, which psql writes whole when `\o` closes it.
take_lock() {
    local _
    coproc LOCK {
        PGPASSWORD="$TEMPLATE_PGPASSWORD" exec psql -X -At -h "$TEMPLATE_HOST" -U postgres \
            -d postgres >"$work/lock.log" 2>&1
    }
    # shellcheck disable=SC2153 # LOCK_PID is set by coproc
    lock_pid="$LOCK_PID"
    rm -f "$work/lock.txt"
    printf '\\o %s\nSELECT pg_try_advisory_lock(%s);\n\\o\n' "$work/lock.txt" "$LOCK_KEY" >&"${LOCK[1]}"
    for _ in $(seq 1 300); do
        [[ -s "$work/lock.txt" ]] && break
        kill -0 "$lock_pid" 2>/dev/null || break
        sleep 0.1
    done
    [[ "$(cat "$work/lock.txt" 2>/dev/null)" == t ]]
}

# End the lock's session, if there is one. The stop may have ended it already.
end_lock_session() {
    if [[ -n "$lock_pid" ]]; then
        if [[ -n "${LOCK[1]:-}" ]]; then
            { printf '\\q\n' >&"${LOCK[1]}"; } 2>/dev/null || true
        fi
        wait "$lock_pid" 2>/dev/null || true
        lock_pid=""
    fi
}

# However the copy ends: stop the template once if this copy holds the lock.
finish() {
    if [[ -n "$holds_lock" ]]; then
        stop_template
        holds_lock=""
    fi
    end_lock_session
}

fail() {
    trap - TERM INT
    if [[ -n "$made_incoming" ]]; then
        template -d postgres -c "DROP DATABASE IF EXISTS incoming WITH (FORCE)" || true
    fi
    finish
    say "failed: $1"
    exit 1
}

# Knock on the private address, which starts the machine, until the machine
# answers by its own name.
wake_template() {
    local deadline=$((SECONDS + wake_seconds))
    while :; do
        pg_isready -q -h "$TEMPLATE_WAKE" -p 5432 -t 5 >/dev/null 2>&1 || true
        pg_isready -q -h "$TEMPLATE_HOST" -p 5432 -t 5 >/dev/null 2>&1 && return 0
        ((SECONDS < deadline)) || return 1
        sleep 2
    done
}

for name in DATABASE_URL TEMPLATE_PGPASSWORD TEMPLATE_HOST TEMPLATE_WAKE; do
    [[ -n "${!name:-}" ]] || fail "$name isn't set"
done

# pg_dump needs the cluster's direct address, and the secret holds the pooled
# one. The password is taken out of the address and given in PGPASSWORD, so
# `ps` on this machine never shows it.
case "$DATABASE_URL" in
    postgres://*@* | postgresql://*@*) ;;
    *) fail "DATABASE_URL isn't a Postgres address with a login" ;;
esac
after_login="${DATABASE_URL##*@}"
[[ "$after_login" == pgbouncer.* ]] ||
    fail "DATABASE_URL's host doesn't start pgbouncer., so it isn't the live cluster's pooled address"
login="${DATABASE_URL%@*}"
scheme="${login%%://*}"
credentials="${login#*://}"
live_password=""
if [[ "$credentials" == *:* ]]; then
    # Percent-encoded characters, as an address carries them, decoded.
    encoded="${credentials#*:}"
    printf -v live_password '%b' "${encoded//%/\\x}"
fi
direct="$scheme://${credentials%%:*}@direct.${after_login#pgbouncer.}"

trap 'fail "stopped by a signal"' TERM INT
# The stop ends the lock's session, and a write to it then must not end this script.
trap '' PIPE
mkdir -p "$work" || fail "the work folder $work couldn't be made"
# A dump left by a run that was cut short.
rm -rf "$work/dump" "$work/dump.status"

# Every table in `public` and its rows, one `name|count` line each, in an order
# that doesn't depend on either server's collation. Written to the file `out`.
cat >"$work/counts.sql" <<'SQL'
\o :out
SELECT format('SELECT %L || %L || count(*) FROM public.%I', c.relname, '|', c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') ORDER BY c.relname COLLATE "C" \gexec
\o
SQL

# The live session: the counts and the dump in one exported snapshot.
cat >"$work/live.sql" <<SQL
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot() AS snapshot \\gset
\\setenv SNAPSHOT_ID :snapshot
\\i $work/counts.sql
\\! pg_dump --snapshot="\$SNAPSHOT_ID" -d "\$LIVE_ADDRESS" -Fd -j 2 -Z zstd:3 --no-owner --no-privileges --exclude-extension=pg_stat_monitor --exclude-extension=pgaudit -f '$work/dump' >'$work/dump.log' 2>&1; echo \$? >'$work/dump.status'
COMMIT;
SQL

dumped_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
say "counting and dumping the live database in one snapshot"
LIVE_ADDRESS="$direct" PGPASSWORD="$live_password" quietly psql -X -v ON_ERROR_STOP=1 -At \
    -d "$direct" -v out="$work/live.txt" -f "$work/live.sql" ||
    fail "the live database couldn't be counted and dumped, and the template is as it was"
if [[ "$(cat "$work/dump.status" 2>/dev/null)" != 0 ]]; then
    redact <"$work/dump.log" >&2
    fail "the dump of the live database failed, and the template is as it was"
fi
[[ -s "$work/live.txt" ]] || fail "the live database has no tables in public, and the template is as it was"
say "dumped $(du -sh "$work/dump" | awk '{print $1}') and counted $(wc -l <"$work/live.txt" | tr -d ' ') tables"

say "waking the template"
wake_template || fail "the template didn't answer within $wake_seconds seconds"
take_lock || fail "another copy is at work on the template, so this one touches nothing"
holds_lock=yes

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

say "checking the copy's counts against the dump's"
template -d incoming -v out="$work/restored.txt" -f "$work/counts.sql" ||
    fail "the copy's tables couldn't be counted"
if ! cmp -s "$work/live.txt" "$work/restored.txt"; then
    # `<` is a line only the dump's counts have, `>` one only the copy's have.
    first="$(diff "$work/live.txt" "$work/restored.txt" | grep -E '^[<>]' | head -n 1)"
    case "$first" in
        "<"*) fail "the copy's counts differ from the dump's: the dump has ${first#< }" ;;
        *) fail "the copy's counts differ from the dump's: the copy has ${first#> }" ;;
    esac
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
rm -rf "$work/dump"
finish
say "done: site holds the live database as dumped at $dumped_at"
