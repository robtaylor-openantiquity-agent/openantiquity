# Spike — Pull-request previews on Fly

**Status:** Resolved (2026-12-06) — YES; a pull request from a branch of the repository gets a preview of the whole site on Fly at one of ten fixed addresses, with its own fork of a nightly copy of the live database, sign-in with Google and OpenStreetMap, and no token or login that can change production.

<!--
At resolution, update Status to one of:
  Resolved (YYYY-MM-DD) — YES; <one-line outcome>
  Resolved (YYYY-MM-DD) — NO; <one-line outcome>
  Resolved (YYYY-MM-DD) — PARTIAL; <one-line outcome>
And fill in the Outcome section below. A resolved spike is never deleted
or archived; the decision that follows from it cites it.
-->

## Question

Can a pull request from a maintainer get a preview of the whole site on Fly, at one of ten fixed addresses, with its own copy of the live database, and with no way for the preview to change production's data?

## Why this is in question

The owner asked on 2026-12-05 for a pull request by a maintainer to deploy a preview of the whole site. Fly's [review apps guide](https://fly.io/docs/blueprints/review-apps-guide) and the [action it uses](https://github.com/superfly/fly-pr-review-apps) don't fit as they are:

- The action attaches only unmanaged Fly Postgres, with `flyctl postgres attach`. The site runs on Managed Postgres with PostGIS.
- It sets secrets with `flyctl secrets import`, which the runbook found strips a pair of quotes from around a value.
- Neither page says anything about sign-in. Google matches a redirect address exactly, so a preview at a new address each time can't offer Google sign-in.

Three things the owner settled the same day shape what has to be shown:

- **A preview's database is a copy of the whole live database**, taken from a daily snapshot, with nothing cut. On 2026-12-05 the live database held two accounts, one email address, 30 findings and no photos, and was 7.8 GB, of which the record index is 7.4 GB.
- **A preview can't use production's Managed Postgres.** Its logins have one of three roles for the whole cluster (`fly mpg users create --help`), so a preview's login could read and write the live database. Previews get a PostGIS server of their own, on a small machine.
- **Previews answer at ten fixed `fly.dev` names**, `openantiquity-preview-01` to `-10`, so Google and OpenStreetMap can be given their callback addresses once. They stay off `openantiquity.org`, because the sign-in flow's cookies aren't locked to one host.

## Approach

Sub-questions, cheapest first.

- **Q1.** Does PostGIS run on a plain Fly machine with a volume, at the live database's version?
- **Q2.** How long does it take to give a preview its own copy of a database the size of the live one?
- **Q3.** Can a preview's name be taken again after its app is destroyed?
- **Q4.** Can the copy be refreshed from production each night, and what does that cost the live database?
- **Q5.** Does a preview app deploy end to end: the release command, terrain from the read-only mirror, sign-in at its fixed address?
- **Q6.** What does the GitHub workflow need to hold?

## Decision matrix

| Outcome | Means | Action |
|---|---|---|
| Q1 or Q2 fails | Previews can't have a database of their own cheaply | Fall back to a second Managed Postgres cluster, or to previews with public records only |
| Q4 fails | A whole copy can't be taken nightly | Copy the record index weekly and the rest nightly, or seed previews another way |
| Q5 fails on sign-in | A fixed address isn't enough for a provider | Previews use another way to sign in |
| All pass | The design holds | Write the decision and build it |

## Findings

- 2026-12-05, Q1: yes. A trial app, `openantiquity-previews-db`, ran the image `postgis/postgis:17-3.6` on one `shared-cpu-1x` machine with 1 GB and a 30 GB volume, in `lhr`, with no public address. It reported PostgreSQL 17.11 and PostGIS 3.6.4, the version the runbook records on the live cluster. `PGDATA` was a folder inside the volume, because the volume's root holds `lost+found`. Its password was a Fly secret, generated without being shown.
- 2026-12-05, Q3: yes, and it shouldn't be relied on. `openantiquity-preview-01` was created, destroyed and created again at once. Between the two a name belongs to nobody, and Fly's app names are shared by every customer. A callback address registered with a sign-in provider must never be free for someone else to take, so the ten apps stay in existence, and a pull request's closing removes their machines and database, not the app.
- 2026-12-05, Q2, copying a database: slow on a small machine, and the disk is why. A load of made-up rows grew its table at about 4 MB a second. The machine's processor was 4% busy and 96% waiting on the disk, the loading process waited on the write-ahead log in nine samples of ten, and the volume took a steady 16 MB a second. That is Fly's ceiling for a volume on `shared-cpu-1x` and `shared-cpu-2x` ([Volume limits](https://docs.fly.io/volumes/overview): 16 MiB/s, then 32 for `shared-cpu-4x` and 48 for `performance-1x`). Postgres writes a bulk load several times over. At that rate `CREATE DATABASE … TEMPLATE … STRATEGY FILE_COPY` of 7.8 GB would take about eight minutes. It wasn't timed, because the next finding made it moot.
- 2026-12-05, Q2, forking a volume: fast. `fly volumes fork` of the 30 GB volume, holding 4.6 GB, returned in 20 seconds with the new volume `hydrating`, on another host in `lhr`. A machine started on it 45 seconds after the fork began, and Postgres read its files while the volume was still hydrating. The volume was `created` within three minutes. The database took 103 seconds more to replay its log, only because the fork was taken from a database in the middle of a load: a template whose machine was stopped cleanly needs no replay. So a preview gets a Postgres machine of its own on a fork of a template volume, in about a minute, instead of a copied database on a shared server.
- 2026-12-05, a fork keeps its source's size, and a volume can't be made smaller. The template volume's size is what every preview's volume costs.
- 2026-12-05, forking the live cluster: possible, and too dear for ten. `fly mpg fork` makes a new Managed Postgres cluster from the live one's data, with no nightly copy to run. `--plan developer`, Fly's $4 plan, was refused with "plan is invalid", so the smallest fork is a Basic cluster, the price of the live database again for each open preview.
- 2026-12-05, a copy-on-write copy inside Postgres: not available. PostgreSQL 18 can clone a database's files on a filesystem that supports it. The volume is ext4, and the machine's kernel (6.12.119-fly) offers ext2, ext3, ext4, squashfs, erofs and fuse.

- 2026-12-05: the trial's two apps, `openantiquity-previews-db` and `openantiquity-preview-01`, were removed the same day at the owner's asking, so nothing was left on Fly. The database app was made with these, each checked against `--help` of flyctl 0.5.8:

  ```sh
  fly apps create openantiquity-previews-db --org openantiquity
  openssl rand -hex 24 | tr -d '\n' | fly secrets set POSTGRES_PASSWORD=- --app openantiquity-previews-db --stage
  fly volumes create pgdata --app openantiquity-previews-db --region lhr --size 30 --yes
  fly machine run postgis/postgis:17-3.6 --app openantiquity-previews-db --region lhr --name db \
    --vm-size shared-cpu-1x --vm-memory 1024 --volume pgdata:/var/lib/postgresql/data \
    --env PGDATA=/var/lib/postgresql/data/pgdata --restart always --detach
  fly volumes fork <volume id> --app openantiquity-previews-db --name <name> --json
  ```

  The image sets itself up on its first start and then restarts, so a connection in the first seconds is refused.

- 2026-12-05, the apps were made again that night for the build, with a 20 GB template volume and the image pinned by its digest: `openantiquity-previews-db`, `openantiquity-snapshot` and the ten preview apps. [The runbook](../../../../infra/README.md#previews) says what exists.
- 2026-12-05, Q4, the login: the copy needs no more than to read. `fly mpg users create <cluster> --username snapshot_reader --role reader` made a login that can read every table and write none, and `fly mpg attach --username snapshot_reader` gave it to `openantiquity-snapshot` as `DATABASE_URL`. `pg_dump` ran as that login with nothing refused.
- 2026-12-05, Q4, a dump piped into a restore: failed. `pg_dump | pg_restore` from a machine in `openantiquity-snapshot` into the template lost its connection to the live server after 8 minutes 22 seconds, with the record index a quarter sent. The restore is slower than the dump, so the live server held one connection open and waiting for the whole run. The live database was unharmed: its server had been up since 2026-11-12, and the site answered throughout. A pipe also holds a transaction open on the live database for as long as the slower side takes.
- 2026-12-05, Q4, a dump to disk and then a restore: works. `pg_dump -Fd -j 2 -Z zstd:3` to the copy machine's own disk took 2 minutes 55 seconds and then 2 minutes 52 seconds on a `performance-1x` machine, and made 2.4 GB from the 7.8 GB database. `--rootfs-size 12` gives the machine room for it with no volume. The live server is busy for those three minutes and not after.
- 2026-12-05, Q4, what a Managed Postgres dump needs on a plain server: two extensions left out. `pg_stat_monitor` and `pgaudit` are Fly's and don't exist in the PostGIS image, so the dump takes `--exclude-extension` for each. With `--no-owner --no-privileges` nothing else was refused.
- 2026-12-05, Q4, the template's machine: `shared-cpu-1x` is too slow to restore into. Fly lets a shared processor run flat out for a few minutes and then holds it to a sixteenth of a core. Four minutes into the restore `top` showed 92% of its processor time withheld, its `st` column, and the load fell from 11 MB a second to 2.5. The rest would have taken hours.
- 2026-12-05, Q4, the whole copy: nineteen minutes, with the template on `performance-1x`. The restore, `pg_restore -j 2` from the dump on disk, took 13 minutes 16 seconds and complained of nothing. `VACUUM (ANALYZE)` took 1 minute 41 seconds. All 34 tables in `public` had the same count on both sides: 1,245,743 records, 30 findings and two accounts among them. The restored database is 5.5 GB against the live one's 7.8 GB. It was restored as `incoming` and renamed to `site`, so the last good copy stays until the new one is whole.
- 2026-12-05, Q4, a template that sleeps: works, and costs pennies. An always-running template has to be either slow or dear, so its machine is stopped except while it is used. `openantiquity-previews-db` was given a private address (`fly ips allocate-v6 --private`) and the template machine a service on port 5432 with `autostart` on and `autostop` off. A connection from a machine in `openantiquity-snapshot` to `openantiquity-previews-db.flycast:5432` made Fly's proxy start it, and it answered 13 seconds after the first try. A connection through the proxy sat idle for ten minutes and was not cut. A superuser stopped the server with `COPY (SELECT 1) TO PROGRAM 'pg_ctl stop -m fast --no-wait'`, and with the restart policy `on-failure` the machine stayed stopped. Any later connection to the `.flycast` name starts it again.
- 2026-12-05, a clean fork: best taken from a stopped template, and good enough from a running one. A fork of the volume with the template stopped gave a database that started with "database system was shut down" and no recovery, 24 seconds after the fork began. A fork taken while the template ran idle, just after a checkpoint, replayed its log in under a second and was ready 22 seconds after `fly machine run`.
- 2026-12-05, how a preview finds its database: by a name that stays the same. A machine started with the metadata `fly_process_group=preview-03` answers at `preview-03.process.openantiquity-previews-db.internal`, so each preview app's `DATABASE_URL` is set once and never changes.
- 2026-12-05, how one pull request alone gets a slot: Fly refuses a second machine of the same name in an app, with "unique machine name violation". The database machine's name is the lock, and no run has to wait for another.
- 2026-12-05, Q5, a preview by hand: the site answers, and terrain waits for one grant. With a deploy token for `openantiquity-preview-01` alone, `fly deploy` built `main`, ran the release command against the forked database and started one machine in 93 seconds. `https://openantiquity-preview-01.fly.dev` then served the live site's findings from its own database. `[build] dockerfile` in a configuration file is found from that file's folder and wins over `--dockerfile`, so a configuration under `infra/fly/` leaves the line out and the command passes `--dockerfile` with a whole path. Terrain tiles answered 500, `AccessDenied` on `GetObject`: the previews' storage key can't read `openantiquity-elevation` until it is given the read-only role there, which Fly's command line can't do and Tigris's console can. The release command for a preview is `python -m fieldclub.db`, the schema step alone, because `fieldclub-release` first checks the elevation mirror.
- 2026-12-05, Q5, sign-in: not tried. The preview sign-in clients at Google and OpenStreetMap don't exist yet, and only the owner can make them.
- 2026-12-06, Q5, terrain: yes. The owner gave the previews' storage key the role ReadOnly on `openantiquity-elevation` in the Tigris console. The previews for pull requests 40 and 45, on slots 01 and 04, then each answered 200 to six terrain tiles at three places, a shaded tile at zoom 14 and an elevation tile at zoom 12 for each, with the same number of bytes as the live site gave for each tile.
- 2026-12-05, Q6, a token for one app: enough, and no more. A deploy token for `openantiquity-previews-db` alone listed, started, entered and destroyed machines there, and was refused by `openantiquity`, `openantiquity-jobs` and `openantiquity-snapshot` with "unauthorized". `fly apps list` with it showed that one app.
- 2026-12-05, Q6, the rest: a deploy token for `openantiquity-previews-db` alone forked the template's volume in 15 seconds, started a machine on the fork, and destroyed a machine and then its volume with no wait between. `fly ssh console -C` with it ran `psql` inside a machine. It exits 1 when the remote command fails, whatever that command's status.
- 2026-12-05, a clean stop: `fly machine run` has no flag for how long a machine is given to stop. `--machine-config '{"stop_config":{"timeout":"120s","signal":"SIGINT"}}'` sets it, and merges with the other flags.
- 2026-12-05, what a preview can reach on the private network: its own database, the other previews' databases, and the template while it runs, all with the one password. `openantiquity.internal` resolved from inside a preview and refused a connection on the app's port, so the live app is reached only through its public address. The live database needs a login no preview holds.
- 2026-12-06, the nightly copy as built: nineteen minutes again, by `infra/fly/snapshot.sh` on a machine `infra/fly_snapshot.py run` started. One session on the live database counted its 34 tables and dumped 2.4 GB inside one exported snapshot, with two workers, in 3 minutes 10 seconds. The template woke 4 seconds after the first knock on its private address. The restore took 13 minutes 27 seconds, the count of the copy 40 seconds, and `VACUUM (ANALYZE)` 1 minute 40 seconds. Every count matched, the copy was swapped in, and the template stopped itself. `fly_snapshot.py age` then started the template, read the stamp and stopped it again in 13 seconds.
- 2026-12-05, the previews script as built, by hand with tokens for one app each: a first claim took 44 seconds, a second by the same pull request 7, a deploy 68 with the build cached, and a release 6. The template and its volume were untouched each time.
- 2026-12-06, the whole path: pull request 36, which added the workflow, was the first it previewed. The run claimed slot 01 by forking the template 28 seconds after the copy above had stopped it, so the fork's database started with no recovery and held that night's copy. It built and deployed the pull request's head commit, and wrote the address in a comment. The preview answered at `https://openantiquity-preview-01.fly.dev` with that commit, the pull request's number in `/meta`, `X-Robots-Tag: noindex`, and the live site's 30 findings.
- 2026-12-06, the copy as it landed: a second run, after two reviews had changed the script, took nineteen minutes again. The swap went on only once the copy's own session was seen to hold its lock, and the stop, now sent from inside a `DO` block that first looks for another copy's lock, stopped the template as before. Pull request 38, which added the copy, was previewed while that run was dumping: its fork was taken from the stopped template and started with no recovery.
- 2026-12-06, a pull request that changes only documents: pull request 37 got no preview and no comment, and its run passed.
- 2026-12-06, closing: when pull request 36 landed, its run removed the preview's machine, the database machine and the volume in seconds, changed the comment to say so, and left ten free slots and the template.
- 2026-12-06, a second run for the same pull request: kept its database. A database made by hand on pull request 39's preview was still there after its workflow ran again, on the same machine, and the comment was edited, not written twice.
- 2026-12-06, two pull requests at once: pull request 39 took slot 02 while pull request 38 held slot 01.
- 2026-12-06, the daily machine: `fly_snapshot.py schedule` made `copy` in `openantiquity-snapshot` and its first copy ran at once, from 01:20 to 01:39 UTC, and stopped the template. `age` read it back.
- 2026-12-06, a fork taken while a copy runs: holds a whole copy, and was on course to take hours to answer. Pull request 40 was opened during that copy. Its claim forked the template at 01:38:56, in the copy's last minute, and the fork's Postgres began crash recovery from the template's last checkpoint, at 01:24:08, before the restore began. It had 110 segments of log to replay, about 1.8 GB, and replayed about 0.1 MB a second on the slot's `shared-cpu-1x` machine. The claim gave up after its 300 seconds, the run failed, and the slot stayed held by a database that couldn't answer. `release --pr 40` and a second run, with the template stopped, gave a clean one. So "good enough from a running one", above, holds only for a template that is idle. A claim has to wait for the template to stop before it forks.
- 2026-12-06, the morning check on GitHub: failed on its first run, for lack of `fly`. `template-check.yml` had landed without being run there. Run by hand, it ended with "No such file or directory: 'fly'": the action that installs flyctl gave the runner `flyctl` alone, and `fly_snapshot.py` runs `fly`. With the step that links the two, which `preview.yml` already had, it woke the template, read "copied from the live database at 2026-12-06 01:20 UTC, 0.5 hours ago", raised no issue and left the template stopped.
- 2026-12-06, the morning check on its own schedule: passed. GitHub started it at 07:50 UTC, three minutes after the 07:47 it is set for. It read "copied from the live database at 2026-12-06 01:20 UTC, 6.5 hours ago" and raised no issue. That copy was the one `schedule` had started: Fly had not yet started `copy` by itself.
- 2026-12-06, a claim that waits: forks only a stopped template. With the template started by hand, a claim by the changed script said once that it was waiting, and after 40 seconds had made nothing. The template was stopped at 01:58:00 and the claim forked it within half a minute. The fork's Postgres said "database system was shut down at 2026-12-06 01:58:01 UTC" and took connections in the same second. Pull request 42, which carried the change, got its own preview from GitHub the same way.
- 2026-12-06, four previews at once: pull requests 39, 40, 41 and 42 held slots 02, 01, 03 and 04, and each answered. Closing pull request 41 freed slot 03 and left the other three.
- 2026-12-06, Q5, sign-in: yes. The owner made one client at Google and one at OpenStreetMap, each with the ten callbacks, and their ids and secrets were set on the ten apps as secrets. On the preview in slot 01 the owner signed in with Google and was in their own account, with no welcome step. The owner signed in with OpenStreetMap too, and the preview made a new account, because the copy of the live database held no account of the owner's by OpenStreetMap. Google accepted each of the ten callbacks and refused an eleventh that isn't registered. OpenStreetMap's other nine weren't tried. The first values set were the id of one Google client and the secret of another, and Google's token endpoint answered 401 `invalid_client` until the two were a pair. `fly secrets deploy` gave each suspended preview's machine the new values with no new build.

## Outcome

Yes. PostGIS runs on a plain machine at the live versions. A read-only login dumps the live database to disk in three minutes, and the template is refilled from that in sixteen more, on a machine that sleeps for the rest of the day. A fork of the stopped template's volume gives a preview its database in about twenty seconds. A fork taken while a copy runs would need hours to answer, so a claim waits for the template to stop. A deploy token for one app is enough for each step, so GitHub holds none that reaches production. A preview draws terrain once the previews' storage key has the read-only role on the elevation bucket, and it offers sign-in with Google and OpenStreetMap through clients that hold the ten addresses. Sign-in by OpenStreetMap was seen in one slot, and only into a new account. One thing wasn't measured: what the template's turned-down write-ahead logging saves on the restore.
