# Handoff — Interface sync and verification (wave f3 is on `main`; WS9's documents still to do)

**Created:** 2026-11-12
**Updated:** 2026-11-29
**Working tree:** clean
**Branch:** main

<!--
Reminder: a handoff is ephemeral. At resolution, every load-bearing piece
below migrates into a docs/architecture/ (area doc, decision, spike) or
docs/plans/ home, and this file is then `git rm`'d in the same commit as the migration.

See docs/handoff-discipline.md for the migration table.
-->

## Goal & next-up

**Goal of this session:** run wave f3 of the interface work and land it. It is on `main` as of 2026-11-29 and not yet on the live site.

**Next session should pick up:** the deploy if it hasn't been done (follow-up 1), then WS9's documents (follow-up 2).

**Verification command:**

```sh
git status --short && git log --oneline -1 && git worktree list
# Expect: clean, and no worktree named f3-sync
curl -s https://openantiquity.org/api/v1/meta | python3 -c "import json,sys; print(json.load(sys.stdin)['app']['commit'])"
# Expect: the commit of main that holds wave f3, once follow-up 1 is done. 32f62d6 is the release before it
docker compose -f infra/docker-compose.yml up -d db
cd backend && uv run pytest -q
# Expect: 6319 passed, 5 skipped, 1 deselected, in about twelve minutes
cd ../frontend && pnpm test && pnpm typecheck && pnpm lint && pnpm build
# Expect: 1919 unit tests pass in 141 files
FIELDCLUB_E2E_PORT=8465 pnpm e2e
# Expect: 452 passed, 58 skipped. markers.spec's 3D test is the slowest: it draws two panes of terrain in software
FIELDCLUB_E2E_API_PORT=8471 pnpm e2e:full
# Expect: 44 passed, 2 skipped, with no Content-Security-Policy violation
uv run docs/scripts/doctool.py lint
# Expect: 0 errors, and twelve D005 warnings, for Decisions 0001 to 0012
```

The counts are from this Mac on 2026-11-29, on the branch that became `main`. When the Vite server under `pnpm e2e` dies with Node's "Lazy deopt" abort, the tests after it fail with `ERR_CONNECTION_REFUSED`: run it once more.

Port 8000 on this machine belongs to an unrelated service: never use it for the API.

## Done this session

- Wave f3 ran as one workflow of seven agents in one worktree: four builders in turn, two reviewers, one fix pass. Four more Opus reviewers then read its whole diff for reuse, needless complexity, wasted requests and fixes at the wrong depth, and a second fix pass acted on what they found. It changed the interface and `docs/ARCHITECTURE.md` only.
- The interface now reads from the API what it used to keep copies of. `CHANGELOG.md` says what that means for a reader, and WS7 in the plan says what was adopted.
- Before the wave landed, its parsers were run over the live site's own `/meta` and `/geo/point` answers, and they accept them.

Three things changed that the owner may want a say in:

- **Where a ban is given.** A reported person's card in the report queue and each "Could be trusted" card used to carry a Ban button, offered by the interface's own rule. They now link to the member lookup, where the server says what may be done. That is one more press for a moderator handling a report. Putting the button back needs the report queue's answer to carry `actions` for each person.
- **"Compare two layers" opens on "Satellite, 2016"** in the tests, now that they use the real layer list. The second pane takes the first view of another group (`map/store.ts`), and on the live site that has been the satellite view since the layer was added.
- **A refused tile's notice has no "Try again" of its own.** The notice says why terrain is blank. The layer's own toast offers "Try again" when the layer goes on failing, as for every layer. Both can be on screen at once.

## Open follow-ups (priority-ordered)

### 1. Deploy wave f3 (minutes)

Deploy the web app with `deploy.yml`, then the jobs image's `build` and `schedule` in the same sitting ([the hosting handoff](hosting-on-fly-handoff.md)). Don't deploy before the refresh check of 2026-11-29 has been read on that thread, so that the check is of one release. Afterwards the live site's `/meta` gives the new commit, and this follow-up and the first line of the goal come out of this file.

### 2. WS9's documents (a day)

[`v1-england.md`](../plans/v1-england.md), WS9. The security review is done. Left:

- Area docs under `docs/architecture/` for every area, each written from the code and checked against it. They replace `docs/ARCHITECTURE.md`, which has grown past 200 KB. Only `findings.md` exists so far.
- A status for each of Decisions 0001 to 0044 set from what the code does, and a forward-link on each. All 44 are Proposed. The docs lint's D005 warnings list the twelve without a forward-link.
- An end-to-end run of the whole loop on a clean database.
- `CHANGELOG.md` and the plan brought up to date.

### 3. A small backend track for what the interface still holds (a day)

Wave f3 changed no backend code. The interface still decides or words these itself because no route gives them. Each is a candidate for the API, in rough order of worth:

- **A finding's steps on the ladder, with the finding.** The timeline asks `GET /activity?finding=…&kind=tier_changed&limit=100` for every finding's page, and again whenever the finding is asked for again. Each entry carries a whole copy of the finding. A list of steps on the finding's own answer, each with its cause, would remove the request and let a step with no item say why it happened.
- **Why an action isn't allowed, in the server's words.** `actions` on `GET /mod/users/{handle}` gives a code for each thing not allowed. The interface writes one general sentence for each code (`moderation/personActions.ts`), and the route's own message is more exact.
- **What a moderator may do to a finding.** `FindingModeration.tsx` decides by a rule of its own when to show itself: to a moderator who isn't the finder. It offers levels from a list in the client. The finding's `actions` should say whether hiding and setting a level are allowed.
- **The report queue's people.** `actions` for each reported person, so a ban can be offered on the card again.
- **`who_sees` for the protected level as one sentence**, with the rule about downloads in a field of its own. It is three sentences today, which is long for the marking form on a phone.
- **Ladder numbers as exact fractions.** `/meta` gives the disputed share as 0.33, so the guide writes "33%" beside "67%". One third would read better. The sentences around the numbers are the client's, and `/meta` has no field saying that moderators and admins weigh as trusted.
- **Elevation words.** A sentence for each `elevation_status` of `GET /geo/point`, a status that tells "this server isn't set up to fetch" from "failed", and a sentence for each terrain refusal code, tile and profile alike.
- **A notebook note that joins figures into a grid reference.** Markup such as `SU 123**456**` makes a reference the text as typed doesn't hold. The printable report shows such a note as plain text (`services/notes_markdown.py`), and the interface's renderer can't know to. The server should refuse the note when it is saved, or tell the interface to show it plain. That the check at saving reads only the typed text is an audit's reading, not yet checked by a test.
- **Numbers and lists with no route:** the points needed for trusted (`TRUSTED_AT` in `moderation/access.ts`), which parts of moderation a role opens, the classes that invite a line (`LINEAR_CLASSES`), the zoom from which records are drawn one by one, a profile's caps, the scan limits and the repository's address.
- **Words with no route:** the kinds of helper in Help wanted and each strand's name, the names of roles, of moderation actions and of what they act on, and the words for a stance, an outcome and a kind of credit.
- A comment in `schemas/activity.py` says a vote's ladder step names its item. It doesn't: `evidence_id` is null for a vote.

### 4. Interface leftovers the wave turned up (hours)

- Dates are formatted in local time on a record's page and in investigations, and in UTC on a finding's page. West of Greenwich a date with no time can show a day early.
- With every terrain tile in view refused and the street overlay off, the map is black apart from the notice. The default layers include the streets.
- The terrain notice watches the main pane only. A refused tile in the comparison pane gets the layer's toast and no reason.
- The reason a height is approximate is a tooltip and hidden text for a screen reader. A sighted person using a keyboard or a tablet doesn't meet it.
- The guide has no notes for the two hillshade layers other publishers serve, `ea_hillshade` and `nls_hillshade`.
- `finding/NextSteps.tsx` shows a step code `/meta` doesn't name by its prompt, with no button. It could use the step's label.
- The shots spec for investigations, "the lists", failed once with two "Accept" buttons and passed in the runs either side. The in-memory stand-in looks shared between parallel tests. CI doesn't run shots.
- Form screenshots scroll 4 to 16 pixels differently from run to run, so they can't be compared exactly.

### 5. Upstream reports (minutes each)

- [libgeos/geos#1604](https://github.com/libgeos/geos/issues/1604) was closed on 2026-11-13 as fixed by [pull request 1607](https://github.com/libgeos/geos/pull/1607). The project still ships GEOS 3.14.1, which has the fault. `check_shape` in `schemas/shapes.py` and `without_empty_parts` in `ingest/base.py` keep such a shape from GEOS whatever version is installed, and stay.
- Not filed: the abort in LERC when `pyogrio`'s GDAL loads before `rasterio`'s (`ingest/adapters/ogr.py` works round it, and `tests/ingest/adapters/test_ogr.py` reproduces it). It needs reducing to a few lines without this project's code first. The owner wants upstream bugs reported.

## Critical context

- The development database on port 54329 is shared and holds real records. Never drop or truncate it.
- A draft made signed out belongs to the browser tab that made it, and every draft taken over at sign-in waits for the person to press Send (Decisions 0022 and 0024). The browser tests press it.
- `pnpm e2e:full` builds the interface and has the backend serve it under the production security headers. A test fails on any Content-Security-Policy violation, so a new host for tiles, images or live records has to be in `layers.py` or `data/live_sources.json` before the interface uses it.
- The interface fails as a whole when `/meta` lacks a field its parser requires (`src/api/meta.ts`), after asking once more past the browser's cache. A new required field therefore has to be in the API's answer in the same release or an earlier one. The interface and the API ship in one image, so a release that adds both is safe.
- A backend started without the elevation supply's login draws the eleven local tiles and refuses the rest as `elevation_credentials_missing`. The interface draws those blank and says why. Nobody outside the project has that login, so this is what a contributor sees.
- The session's working notes, the workflow scripts, the security review's findings and each agent's report are in `var/handoff/` (ignored by git). The tools for launching a long workflow script are in `var/handoff/tools/`.
- Models: the main session plans and lands; Opus agents make judgements and do every review; Sonnet agents do patterned work. Each parallel track gets its own worktree and branch.

## References

- [`v1-england.md`](../plans/v1-england.md): WS7 and WS9
- [`hosting-on-fly-handoff.md`](hosting-on-fly-handoff.md): the other open thread
- Decisions [`0019`](../architecture/decisions/0019-answers-and-votes-keep-the-weight-they-were-given-with.md) to [`0024`](../architecture/decisions/0024-drafts-taken-over-at-sign-in-wait-to-be-sent.md): what the security review decided
- Decision [`0027`](../architecture/decisions/0027-the-web-app-never-fetches-elevation-and-a-deploy-checks-the-mirror-first.md): why the live site sends only some of the terrain refusals
- Decision [`0032`](../architecture/decisions/0032-findings-are-open-or-protected-and-the-restricted-level-is-dropped.md): two sensitivity levels

## Migration note

- Follow-up 1 → nothing to keep once the release is recorded in the hosting handoff
- Follow-up 2 → the area docs themselves, and WS9's status
- Follow-up 3 → the plan, as a small backend track, or an issue each
- Follow-up 4 → an issue each, or the area doc for the map and for records under Implementation status
- Follow-up 5 → a comment beside each workaround, and nothing else
- Critical context → the area docs for accounts, drafts, the interface and testing
- Then `git rm docs/handoffs/interface-sync-and-verification-handoff.md` in the migration commit
