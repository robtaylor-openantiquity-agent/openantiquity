# Handoff — Pull-request previews (designed and half tried; nothing built)

**Created:** 2026-12-05
**Working tree:** clean
**Branch:** main

<!--
Reminder: a handoff is ephemeral. At resolution, every load-bearing piece
below migrates into a docs/architecture/ (area doc, decision, spike) or
docs/plans/ home, and this file is then `git rm`'d in the same commit as the migration.

See docs/handoff-discipline.md for the migration table.
-->

## Goal & next-up

**Goal of this session:** settle with the owner how a pull request by a maintainer gets a preview of the whole site, and try the parts of the design that could fail. The design is [Decision 0045](../architecture/decisions/0045-a-maintainer-s-pull-request-gets-a-preview-at-one-of-ten-fixed-addresses-with-a-database-forked-from-a-nightly-copy-of-the-live-one.md), the trial is [the spike](../architecture/decisions/spikes/pull-request-previews-on-fly.md), and the order of the work is [the plan](../plans/pull-request-previews.md).

**Next session should pick up:** WS4 of the plan, the application's change that makes a preview say it is one. It needs nothing from Fly or from the owner. In the same sitting, ask the owner for their word on the three steps in follow-up 1, which the rest of the trial (WS1) waits on.

**Verification command:**

```sh
git status --short && git log --oneline -1
# Expect: clean
uv run docs/scripts/doctool.py lint
# Expect: 0 errors, 0 warnings
fly apps list --org openantiquity
# Expect four apps: openantiquity, openantiquity-jobs, openantiquity-preview-01, openantiquity-previews-db
fly machine list --app openantiquity-previews-db
# Expect one machine, db, stopped, running postgis/postgis:17-3.6
fly volumes list --app openantiquity-previews-db
# Expect one volume, pgdata, 30GB, in lhr
fly machine list --app openantiquity-preview-01
# Expect no machines
fly mpg list --org openantiquity
# Expect one cluster, openantiquity, id d2gznoqz2n8opkm8
test -s var/previews/postgres-password && echo "the previews' database password is here"
# Expect that line, from the main checkout on the owner's Mac
```

## Done this session

| Commit | Subject | Notes |
|---|---|---|
| `6b792b7` | Open a spike on pull-request previews, with its first findings | Questions 1 to 3, all on a trial app with made-up data. Nothing touched the live site or its database |
| this one | Record how pull requests get previews, and hand the build on | Decision 0045, the plan, this handoff, and a "Previews" section in `infra/README.md` that says what exists |

On Fly, in the organisation `openantiquity`, the session made the app `openantiquity-previews-db`, with one small machine and a 30 GB volume, and the empty app `openantiquity-preview-01`. It read the live database's size, its largest tables and three counts with `fly mpg connect`, and changed nothing there. A fork of the live cluster was asked for once, on the Developer plan, and Fly refused it: no cluster was made.

## Open follow-ups (priority-ordered)

### 1. The owner's word on three steps (a message)

The session put these to the owner as questions. The reply was "that sounds about right to me", which agreed the design as a whole, and then asked for it to be recorded and handed on. Treat that as agreement in principle, and ask again when each step is reached, since each is a new grant of access or a new key:

- an app `openantiquity-snapshot` attached to the live database, which gives it the live database's login;
- a storage key for previews, which can only read the elevation bucket and can write a new previews bucket;
- eleven deploy tokens in a GitHub environment `preview`, one for each preview app and one for `openantiquity-previews-db`.

A fourth thing only the owner can do, and it can come last: a sign-in client for previews at Google and at OpenStreetMap. The plan's WS5 gives the callback addresses.

### 2. WS4, a preview says that it is one (a day)

[The plan, WS4](../plans/pull-request-previews.md#ws4--a-preview-says-that-it-is-one). Application code, test first, with the usual review before it lands.

### 3. WS1, the rest of the trial (a day, after follow-up 1)

[The plan, WS1](../plans/pull-request-previews.md#ws1--the-rest-of-the-trial). The trial's database app is there to carry on with: start its machine with `fly machine start 83d1e61b676118 --app openantiquity-previews-db`.

### 4. WS2, WS3, WS5 and WS6 (several days)

In the plan's order. WS5's steps are spread through the others, each when its turn comes.

## Critical context

- **Every step on Fly, Tigris, GitHub's secrets and Gandi is the main session's.** Sub-agents and workflow agents don't touch them and don't read `.env`. The organisation is `openantiquity` and the region `lhr`. The organisation `personal` holds the owner's unrelated apps: never list, name or touch them, and pass `--app` or `--org openantiquity` on every command.
- **Never show a secret.** `fly mpg attach`, `fly storage create` and `fly tokens create` print one: send the output through a filter, or straight into the store that needs it. `fly secrets set NAME=- --app <app> --stage` reads a value from standard input.
- **Never destroy one of the ten preview apps**, and never run `fly mpg destroy` on anything but a cluster the session made itself, by an id it has just read. The live cluster is `d2gznoqz2n8opkm8`.
- **The previews' database password** was made without being shown. It is the secret `POSTGRES_PASSWORD` of `openantiquity-previews-db`, and a copy is in `var/previews/postgres-password` in the main checkout, which git ignores. A fork carries its source's roles, so every preview's Postgres will have the template's password.
- **Inside a database machine no password is needed.** `fly ssh console --app openantiquity-previews-db --machine <id> -C "psql -U postgres -Atc '<sql>'"` works, because the image trusts its own socket. On its first start the image sets itself up and restarts, so a connection in the first seconds is refused.
- **`pg_dump` needs the cluster's direct address.** The login Fly attaches names the pooled host, `pgbouncer.<cluster>.flympg.net`. `config.database_address` shows the change to `direct.<cluster>.flympg.net`.
- **Shell quoting through `fly ssh console -C` is fragile.** The session got round it by writing a script, sending it base64-encoded in the command, and running it there.
- **A local browser suite can't be trusted from a Mac that sleeps.** CI is the check. Docker wasn't running on the owner's Mac on 2026-12-05: start it before the backend's tests.
- **Flyctl is 0.5.8**, the version `deploy.yml` pins. Check a command's `--help` before trusting a flag from memory.
- **Two things the owner said that day**, which bear on choices still to come. A cut to what a preview holds should be made only when it is strictly necessary, because it removes something that could be tested. And cost matters to a decision by its rough size, not as an itemised estimate.

## References

- [`../plans/pull-request-previews.md`](../plans/pull-request-previews.md) — the workstreams and where each stands
- [Decision 0045](../architecture/decisions/0045-a-maintainer-s-pull-request-gets-a-preview-at-one-of-ten-fixed-addresses-with-a-database-forked-from-a-nightly-copy-of-the-live-one.md) — the design, and what was turned down
- [`../architecture/decisions/spikes/pull-request-previews-on-fly.md`](../architecture/decisions/spikes/pull-request-previews-on-fly.md) — what the trial measured
- [`hosting-on-fly-handoff.md`](hosting-on-fly-handoff.md) — the other open thread. Its next step is a deploy of `main`, which holds a privacy fix the live site doesn't run yet
- [`../../infra/README.md`](../../infra/README.md) — the hosting runbook, and `infra/fly_jobs.py` beside it, the model for the previews script

## Migration note

- Follow-up 1 → the plan's WS5, as each step is taken, and `infra/README.md`, "Previews"
- Follow-ups 2 to 4 → already the plan's workstreams: update each one's status there
- Critical context → `infra/README.md`, "Previews", for the rules about secrets, the ten apps and the database machines; a comment beside the code for the direct address
- The owner's two sayings → Decision 0045 already holds both
- Then `git rm docs/handoffs/pull-request-previews-handoff.md` in the migration commit
