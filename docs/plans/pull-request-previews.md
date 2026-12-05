# Plan — Pull-request previews: a maintainer's pull request deploys a preview of the whole site

**Status:** Active. The trial's first three questions are answered, and the previews script and workflow are built and not yet run against Fly.

<!--
Status lifecycle:
  Proposed → Active → Implemented (YYYY-MM-DD)
  (also: Deferred; Withdrawn (YYYY-MM-DD) if dropped)
The first word must be one of these; doctool.py lint checks it.
Update in place; don't stack past states.
When Implemented or Withdrawn, move this file to docs/plans/archive/ with
  uv run docs/scripts/doctool.py archive docs/plans/<this-file>.md
so links to and from it are repointed.
-->

## Goal

A pull request from a branch of the repository gets a preview of the whole site at a fixed address, with its own copy of the live database, and gives it up when it closes. [Decision 0045](../architecture/decisions/0045-a-maintainer-s-pull-request-gets-a-preview-at-one-of-ten-fixed-addresses-with-a-database-forked-from-a-nightly-copy-of-the-live-one.md) says what was chosen and why.

## Prerequisites

- Decision 0045 is Proposed. The owner agreed to its design on 2026-12-05.
- [The spike](../architecture/decisions/spikes/pull-request-previews-on-fly.md) has answered its first three questions: PostGIS on a plain machine, a database for each preview by forking a volume, and names that must stay taken.
- Every step on Fly, Tigris, GitHub's secrets and the sign-in providers is taken in the main session, never by a sub-agent, and each step that touches production waits for the owner's word (WS5).

## Where things stand (2026-12-05)

- WS1 The rest of the trial: three questions open. They need the steps of WS5 that touch production.
- WS2 The template and the nightly copy: built and tested against stand-ins, on no machine yet. The template exists on Fly.
- WS3 The previews script and the workflow: built and tested against a stand-in for `fly`. Its exit criteria wait for the template (WS2) and the set-up (WS5).
- WS4 A preview says that it is one: built on the branch `preview-says-so`, waiting for review. `FIELDCLUB_PREVIEW` is the setting.
- WS5 Set-up: not started. Nothing for previews exists on Fly: the trial's two apps were removed the day they were made.
- WS6 Documents: the decision, the spike and this plan are written.

## Workstreams

### WS1 — The rest of the trial

**Status:** Open. Questions 4 to 6 of the spike.

Each answer goes in the spike's Findings as it is found. Decision 0045 is still Proposed, so a finding that changes the design changes the record.

**Deliverables:**

- **The nightly copy, by hand once.** An app `openantiquity-snapshot`, attached to the live cluster, runs the PostGIS image and pipes `pg_dump` of the live database into `pg_restore` on the template machine over Fly's private network. Find out:
  - how long it takes at the volume's 16 MB a second, and what it does to the live database while it runs;
  - what a dump of a Managed Postgres database needs to restore on a plain one: who owns what, which extensions need a superuser, anything Fly's own;
  - that `fieldclub-release` finds nothing to add to the restored schema, and the application runs on it.
- **The template's settings.** It has no replica and can be made again from the live database, so its write-ahead logging can be turned down. Measure what that saves on the restore.
- **The template's size.** A fork keeps its source's size and a volume can't be made smaller. Make the template's volume about twice the database.
- **A clean fork.** Find out whether a fork has to be taken with the template's machine stopped for the fork's database to start without replaying its log.
- **A preview by hand, end to end.** Fork the template, start a Postgres machine on the fork, deploy the web app's image to `openantiquity-preview-01` against it, and check the release command, terrain from the live elevation bucket, and sign-in at the fixed address once a preview sign-in client exists.
- **How a preview finds its database.** Either a name that stays the same for each app's database machine, or the machine's own address set as a secret when the app is taken.
- **What a deploy token can do.** Check that a token for `openantiquity-previews-db` alone can fork a volume and start and destroy a machine there, and that a token for a preview app alone can deploy to it, destroy its machines and set a secret on it.

**Exit criteria:**

- The spike is Resolved, with its Outcome written.
- Decision 0045 says what was found, where a finding changed it.

### WS2 — The template and the nightly copy

**Status:** Built, not yet run on Fly. `infra/fly/snapshot.sh` makes the copy, `infra/fly_snapshot.py` keeps its daily machine and reads the template's age, and `template-check.yml` raises an issue when the template is more than two days old. The runbook is `infra/README.md`, "The nightly copy". Next: `fly_snapshot.py schedule` in the main session, then the exit criteria.

**Deliverables:**

- The nightly copy as a scheduled machine in `openantiquity-snapshot`, made and kept up to date by a script in `infra/`, in the manner of `infra/fly_jobs.py`: settings in a file under `infra/fly/`, `--dry-run`, and no secret read by the script.
- The image pinned by its digest. The trial ran `postgis/postgis:17-3.6`, which Fly's mirror gave as `sha256:5d4c5c5d10b415bec52b0b9cea1ae93ace3a451ff10ab8f8974988e336274452`.
- A copy that either replaces the template whole or leaves the last good one in place. A fork taken while a copy runs gets the last good one.
- A way to see the template's age, and something that tells the owner when it is more than two days old, as `refresh-check.yml` does for the source refresh.
- Tests in `backend/tests/infra/`, each against a stand-in for the command it drives.

**Exit criteria:**

- The template is refreshed on two nights running with nobody's help.
- A fork of it starts a database with the live site's findings in it.

### WS3 — The previews script and the workflow

**Status:** Built. `infra/fly_previews.py`, `infra/fly/preview-slots.toml`, `infra/fly/preview.toml` and `.github/workflows/preview.yml`, with `backend/tests/infra/test_fly_previews.py`. None of it has run against Fly, so no exit criterion is met yet.

**Deliverables:**

- `infra/fly_previews.py`: take the lowest free app for a pull request, fork the template and start its database, deploy, and give the app up. Which pull request holds an app is read from Fly, from what its machines carry, and kept nowhere else.
- `infra/fly/preview.toml`: the web app's settings for a preview. One machine, suspended when idle. `backend/tests/infra/test_fly_config.py` starts the application's settings from it, as it does from `fly.toml`.
- `.github/workflows/preview.yml`:
  - on `pull_request`, for `opened`, `reopened`, `synchronize` and `closed`;
  - only when the pull request's branch is in this repository;
  - in a `preview` environment that holds the tokens;
  - one run at a time for each pull request. Different pull requests run at once, and two can't take the same app because Fly refuses a second database machine of the same name. One group for all pull requests would lose events, because GitHub cancels a waiting run when another joins the group;
  - the preview's address as a comment on the pull request, written once and kept up to date;
  - third-party actions pinned by commit, and `actionlint` clean.
- A push to a pull request deploys again and keeps its database. Closing removes the preview's machines, its database machine and its volume.
- When all ten are taken, a comment says so and the run doesn't fail the pull request's checks.

**Exit criteria:**

- A pull request from a branch gets its address in a comment, and the site answers there with the pull request's build and the template's data.
- A push to it redeploys with what was made on the preview still there.
- Closing it leaves ten apps and no machine or volume of its own.
- A pull request from a fork gets nothing, and reads no secret.

### WS4 — A preview says that it is one

**Status:** Built on the branch `preview-says-so`, waiting for review before it lands. The setting is `FIELDCLUB_PREVIEW`, the pull request's number as digits.

A change to the application, test first. One setting marks a deployment as a preview.

**Deliverables:**

- A banner on every page that says this is a test copy of a pull request and that what is made here is thrown away. `docs/UI.md` fixes its place and words.
- `X-Robots-Tag: noindex` on every answer.
- No mail sent, whatever the mail settings say.
- The setting in `/meta`, optional to the interface's parser, and in `backend/.env.example`.
- The area docs that describe what changed: [The API](../architecture/api.md), [The interface](../architecture/interface.md) and the settings table in [Layout and conventions](../architecture/layout-and-conventions.md).

**Exit criteria:**

- Both check suites and the browser tests pass, with a test for each deliverable that fails without it.
- With the setting off, nothing a visitor to the live site is sent changes.

### WS5 — Set-up, with the owner's word at each step that touches production

**Status:** Not started.

The owner agreed to the design on 2026-12-05. A new grant of access or a new key still waits for the owner's word when the step is reached.

**Deliverables:**

- The ten apps, `openantiquity-preview-01` to `-10`, made once and never destroyed.
- `openantiquity-previews-db`, which holds the template's machine and volume and each preview's database machine. The spike's last finding gives the commands the trial made it with.
- `openantiquity-snapshot`, attached to the live cluster. `fly mpg attach` prints the secret it sets: send its output through a filter.
- A bucket for previews' rendered tiles and photos, and one storage key that can write it and can only read `openantiquity-elevation`, set on the ten apps. `fly storage create` prints the key: capture it to an untracked file without showing it.
- On each preview app: a session key of its own, and the database's password.
- A deploy token for each of the ten apps and for `openantiquity-previews-db`, piped into the GitHub environment `preview` without being shown, each with an expiry.
- Sign-in clients for previews, which only the owner can make: one at Google and one at OpenStreetMap, each with the ten callbacks `https://openantiquity-preview-NN.fly.dev/api/v1/auth/oauth/<provider>/callback`, where `<provider>` is `google` or `osm`. Their ids and secrets are then set on the ten apps.

**Exit criteria:**

- Each of the ten apps holds every secret a preview needs and no machine.
- GitHub holds eleven tokens, and none for the organisation, `openantiquity`, `openantiquity-jobs` or `openantiquity-snapshot`.

### WS6 — Documents

**Status:** The decision, the spike and this plan are written.

**Deliverables:**

- `infra/README.md`, "Previews", as the runbook: what exists, what each set-up step was, how to see what holds each app, how to free one by hand, and how to make the template again.
- [Testing](../architecture/testing.md): how to try a pull request on a preview.
- [Layout and conventions](../architecture/layout-and-conventions.md): the new files under `infra/`, and its row for previews under Implementation status gone.
- Decision 0045's status set from what the code does, and its forward-link checked.
- `CHANGELOG.md`.
- [Owner actions](owner-actions.md), WS16, already says what has to be settled before anyone but the owner has an account: either the privacy notice says copies are made for testing, or the nightly copy is narrowed. Check it is settled before the site opens to others.
- The handoff folded into these and removed.

**Exit criteria:**

- `uv run docs/scripts/doctool.py lint` reports no errors and no warnings.

## Phase exit criteria

When all of these are true, this plan closes:

- [ ] A pull request from a branch of the repository gets a preview's address as a comment, and the preview has the pull request's build and yesterday's live data.
- [ ] Signing in on a preview with Google or OpenStreetMap works, and lands the owner in their own account.
- [ ] Closing the pull request removes the preview's machines and database and leaves its app.
- [ ] The template is refreshed each night, and the owner is told when it isn't.
- [ ] GitHub holds no token that can deploy to production.
- [ ] All workstreams shipped or explicitly deferred to a successor plan.

## References

- [Decision 0045](../architecture/decisions/0045-a-maintainer-s-pull-request-gets-a-preview-at-one-of-ten-fixed-addresses-with-a-database-forked-from-a-nightly-copy-of-the-live-one.md) — what was chosen, and what was turned down
- [`architecture/decisions/spikes/pull-request-previews-on-fly.md`](../architecture/decisions/spikes/pull-request-previews-on-fly.md) — what the trial measured
- [`infra/README.md`](../../infra/README.md) — the hosting runbook
- [`handoffs/pull-request-previews-handoff.md`](../handoffs/pull-request-previews-handoff.md) — where the work stopped
