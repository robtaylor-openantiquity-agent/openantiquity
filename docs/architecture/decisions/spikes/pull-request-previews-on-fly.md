# Spike — Pull-request previews on Fly

**Status:** Open. Time-box: two days; stop if a preview can't be given its own copy of the live database in a few minutes.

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

## Outcome

(Single short paragraph at resolution. The conclusion sentence becomes the Status line.)
