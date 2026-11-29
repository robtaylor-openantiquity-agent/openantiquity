# Handoff — Interface sync and verification (wave f3 is running; WS9's documents still to do)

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

**Goal of this session:** check wave f3's briefs against `main`, which had moved 248 commits since they were written on 2026-11-12, and run the wave. The briefs are corrected and the wave is running since 01:25 UTC on 2026-11-29: workflow run `wf_d7be61d7-50b`, in the worktree `.claude/worktrees/f3-sync` on branch `f3/sync`.

**Next session should pick up:** landing wave f3 (follow-up 1), then WS9's documents (follow-up 2).

**Verification command:**

```sh
git status --short && git log --oneline -1 && git worktree list
# Expect: clean, and the worktree f3-sync on branch f3/sync until the wave has landed
git log --oneline main..f3/sync
# Expect: the wave's commits, from four builders and one fix pass. None means the run did nothing: see follow-up 1
docker compose -f infra/docker-compose.yml up -d db
cd backend && uv run pytest -q
# Expect on main at c74d489: 6319 passed, 5 skipped, 1 deselected, in about fifteen minutes
cd ../frontend && pnpm test && pnpm typecheck && pnpm lint && pnpm build
# Expect on main at c74d489: 1784 unit tests pass
FIELDCLUB_E2E_PORT=8465 pnpm e2e
# Expect on main at c74d489: 373 passed, 51 skipped. markers.spec's 3D test is the slowest: it draws two panes of terrain in software
FIELDCLUB_E2E_API_PORT=8471 pnpm e2e:full
# Expect on main at c74d489: 44 passed, 2 skipped, with no Content-Security-Policy violation
uv run docs/scripts/doctool.py lint
# Expect: 0 errors, and twelve D005 warnings, for Decisions 0001 to 0012
```

The counts are from CI's run on `main` at `c74d489` on 2026-11-28. Wave f3 adds tests and may remove some. Its fourth builder names each test it removed.

Port 8000 on this machine belongs to an unrelated service: never use it for the API.

## Done this session

Nothing on this thread reached `main` before this handoff's own commit. The work was outside git:

- Three Opus agents each read one of the wave's sync briefs against the code on both sides of the API, and the main session checked their main claims. What they found is under follow-up 1.
- The workflow script `var/handoff/workflows/f-frontend.js` was corrected from that. Beside it are the script as it stood before (`f-frontend.before-2026-11-28.js`) and the corrected script before its long lines were wrapped (`f-frontend.unwrapped.js`).
- The owner chose on 2026-11-29 to run all four stages, and to build on the terrain side only what the live site can show. The two screens that left out are in the plan's deferred list.

## Open follow-ups (priority-ordered)

### 1. Land wave f3 (hours once the run has finished)

The run is one track of seven agents in one worktree. Four builders work in turn: the map and records, the findings side, moderation and people, then one simplification pass over the whole interface. Two reviewers follow, then one fix pass.

When it finishes:

1. Read each agent's report in the run's journal, `journal.jsonl`. It is in this project's folder under `~/.claude/projects/`, at `16c19bce-cdc3-4c0a-bce7-1f10ee24f56b/subagents/workflows/wf_d7be61d7-50b/`. A report that says a suite passed proves nothing: every suite is run again in step 4.
2. Gather what the builders list under `backend_needs` and `open_items`, and put what is worth doing in the plan (follow-up 3 has what is known already).
3. Have Opus reviewers read the wave's whole diff, `git diff main...f3/sync`, for reuse, simplification, wasted work and fixes at the wrong depth. Fix what they find in the worktree.
4. Rebase `f3/sync` onto `main`, then run every suite in the verification block with real exit statuses, and the screenshot specs for the screens that changed (`pnpm shots <spec>`, which CI doesn't run). The owner's standing approval covers rebasing a finished, reviewed track and fast-forwarding `main` when the suites pass.
5. Push the branch and open a pull request so CI runs on it. When it passes, fast-forward `main` and push.
6. Deploy the web app with `deploy.yml`, then the jobs image's `build` and `schedule` in the same sitting ([the hosting handoff](hosting-on-fly-handoff.md)). Don't deploy before the refresh check of 2026-11-29 has been read on that thread, so that the check is of one release.
7. Take the `var` link out of the worktree, then remove the worktree and the branch. Add what changed for a reader to `CHANGELOG.md`, and take "Left" out of WS7's status in the plan.

If the run was cut off, it can be resumed by its id only in the session that started it. In a new session, read `git log --oneline main..f3/sync` and the journal to see which stages finished. Then launch the script again with `args: {wave: "f3", stageNotes: {...}}`, where the note for the first unfinished stage says what is already committed.

What the check of 2026-11-28 found, for reading the reports against:

- **Already on `main` before the wave.** Tiles ask again on a 503 that names a wait (`map/patientTiles.ts`, commit `4ad51d7`). Empty layer groups are left out. Live sources' credits use the short forms. The feed and notifications read the same with an item and without one. A display name's refusal shows the server's message.
- **Never called by the interface.** `GET /mod/users/{handle}` gives one person as a moderator sees them, with what may be done to them. The member lookup asks for the public profile, so it can't find a banned or deleted person, and `roleChoices` and `mayBan` in `moderation/access.ts` decide what is offered.
- **Copies the client still holds, which the wave replaces.** The sensitivity levels' words (`whoSees`, `SQUARE_SENTENCE`, `LEVEL_NAMES`), the link vocabulary in `OpenElsewherePanel.tsx`, the licence addresses in `about/facts.ts`, the follow-up groups and the matching of a ladder step to its item by time. The guide gives no ladder numbers, and `/meta` has them.
- **The hand-written `Meta` type lags the server.** The interface reads `/meta` through `src/api/meta.ts`, which lacks `ladder`, `app.contribution_licence_url`, `vocab.sensitivity_levels` and a next step's `label` and `description`. The meta fixture lacks them too.
- **A fault in default titles.** For a line or shape the interface sends a suggested title built from its own guess at the anchor (`anchorOf` in `mark/path.ts`). The server's anchor (`derived_anchor` in `services/shapes.py`) can fall in another square. The server then takes the title for one a person typed and never rewrites it on a move. This comes from reading the two rules, not from a run. The wave's fix is to send no title when none was typed.
- **Wrong in the old briefs.** They named a third sensitivity level, which Decision 0032 dropped. They said `/meta` names the evidence strands, which it doesn't. They asked for the server's position test to be copied into the notebook's renderer (follow-up 3).
- **Stays on the client, because no route gives it.** The names for kinds of helper in Help wanted, the points needed for trusted, the role checks that gate tabs, the repository's address, the classes that invite a line, and several limits on the map side. The builders list each under `backend_needs`.

### 2. WS9's documents (a day)

[`v1-england.md`](../plans/v1-england.md), WS9. The security review is done. Left:

- Area docs under `docs/architecture/` for every area, each written from the code and checked against it. They replace `docs/ARCHITECTURE.md`, which has grown to 204 KB. Only `findings.md` exists so far.
- A status for each of Decisions 0001 to 0044 set from what the code does, and a forward-link on each. All 44 are Proposed. The docs lint's D005 warnings list the twelve without a forward-link.
- An end-to-end run of the whole loop on a clean database.
- `CHANGELOG.md` and the plan brought up to date.

The link to the source on the about page was added on 2026-11-14 and is no longer on this list.

### 3. Backend changes the check turned up (hours)

Wave f3 changes no backend code. These wait for a small track of their own, with whatever the builders add:

- A notebook note's markup can join figures into a grid reference that the text as typed doesn't hold, such as `SU 123**456**`. The server's printable report shows such a note as plain text (`services/notes_markdown.py`). The interface's renderer has no such guard, and can't have one without a copy of the server's position test. The server should refuse such a note when it is saved, or tell the interface to show it plain. That the check at saving reads only the typed text is the audit's reading, not yet checked by a test.
- A comment in `schemas/activity.py` says a vote's ladder step names its item. It doesn't: `evidence_id` is null for a vote.

### 4. Upstream reports (minutes each)

- [libgeos/geos#1604](https://github.com/libgeos/geos/issues/1604) was closed on 2026-11-13 as fixed by [pull request 1607](https://github.com/libgeos/geos/pull/1607). The project still ships GEOS 3.14.1, which has the fault. `check_shape` in `schemas/shapes.py` and `without_empty_parts` in `ingest/base.py` keep such a shape from GEOS whatever version is installed, and stay.
- Not filed: the abort in LERC when `pyogrio`'s GDAL loads before `rasterio`'s (`ingest/adapters/ogr.py` works round it, and `tests/ingest/adapters/test_ogr.py` reproduces it). It needs reducing to a few lines without this project's code first. The owner wants upstream bugs reported.

## Critical context

- The development database on port 54329 is shared and holds real records. Never drop or truncate it.
- A draft made signed out belongs to the browser tab that made it, and every draft taken over at sign-in waits for the person to press Send (Decisions 0022 and 0024). The browser tests press it.
- `pnpm e2e:full` builds the interface and has the backend serve it under the production security headers. A test fails on any Content-Security-Policy violation, so a new host for tiles, images or live records has to be in `layers.py` or `data/live_sources.json` before the interface uses it.
- The wave's worktree has `var` linked from the main checkout and no `.env`. The builders don't need one. Without the supply's login a backend they start draws the eleven local elevation tiles and fetches nothing from Defra.
- Claude Code's approval dialog shows a workflow script only when its lines fit a budget: the squares of the line lengths must sum to under 67,108,864, and no line may pass 4,096 characters. Over that, the dialog offers no "Yes". `var/handoff/tools/wrap_template_lines.py` wraps the long lines inside the briefs without changing them, and `compare_workflow_prompts.mjs` beside it proves the prompts are the same.
- Each workflow agent is handed the owner's latest typed message as the request its task serves. A launch on 2026-11-29 ended in 80 seconds with nothing done, because that message was about the dialog and not about the work. Launch straight after a message that asks for the wave.
- The session's working notes, the workflow scripts, the security review's findings and each agent's report are in `var/handoff/` (ignored by git).
- Models: the main session plans and lands; Opus agents make judgements and do every review; Sonnet agents do patterned work. Each parallel track gets its own worktree and branch.

## References

- [`v1-england.md`](../plans/v1-england.md): WS7 and WS9
- [`hosting-on-fly-handoff.md`](hosting-on-fly-handoff.md): the other open thread
- Decisions [`0019`](../architecture/decisions/0019-answers-and-votes-keep-the-weight-they-were-given-with.md) to [`0024`](../architecture/decisions/0024-drafts-taken-over-at-sign-in-wait-to-be-sent.md): what the security review decided
- Decision [`0027`](../architecture/decisions/0027-the-web-app-never-fetches-elevation-and-a-deploy-checks-the-mirror-first.md): why the live site sends only some of the terrain refusals
- Decision [`0032`](../architecture/decisions/0032-findings-are-open-or-protected-and-the-restricted-level-is-dropped.md): two sensitivity levels

## Migration note

- Follow-up 1 → `docs/plans/v1-england.md`, WS7, and `CHANGELOG.md`, when f3 is on `main`
- Follow-up 2 → the area docs themselves, and WS9's status
- Follow-up 3 → the plan, as a small backend track, or an issue each
- Follow-up 4 → a comment beside each workaround, and nothing else
- Critical context → the area docs for accounts, drafts and testing. The two notes on launching a workflow are about the tool, and stay in the session's memory
- Then `git rm docs/handoffs/interface-sync-and-verification-handoff.md` in the migration commit
