# Plan — Interface leftovers: routes for what the interface still holds, and the small faults wave f3 turned up

**Status:** Proposed.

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

Give the interface, from the API, the last rules, numbers and words it still keeps copies of, and clear the small faults that wave f3 of the interface work turned up. Each item below is also a row under Implementation status in the area doc it belongs to.

## Prerequisites

- Wave f3 is on `main` and live. It landed on 2026-11-29 and changed no backend code.
- The area docs under [`architecture/`](../architecture/README.md) describe what the code does today for each item.

## Where things stand (2026-11-30)

- WS1 Routes for what the interface still holds: not started.
- WS2 Small faults in the interface: not started.
- WS3 The LERC abort, reported upstream: not started.
- Three choices wait for the owner. They are listed under "Choices for the owner".

## Choices for the owner

Wave f3 changed three things the owner may want a say in. Each stays as it is until the owner says otherwise.

- **Where a ban is given.** A reported person's card in the report queue and each "Could be trusted" card used to carry a Ban button, offered by a rule of the interface's own. They now link to the member lookup, where the server says what may be done. That is one more press for a moderator handling a report. Putting the button back is the fourth item of WS1.
- **"Compare two layers" opens on the 2016 satellite view.** The second pane takes the first view of another group (`map/store.ts`). On the live site that has been the satellite view since the layer was added.
- **A refused tile's notice has no "Try again" of its own.** The notice says why terrain is blank. The layer's own toast offers "Try again" when the layer goes on failing, as for every layer. Both can be on screen at once.

## Workstreams

### WS1 — Routes for what the interface still holds

**Status:** Not started. About a day.

The interface decides or words each of these itself because no route gives it. They are in rough order of worth.

**Deliverables:**

- **A finding's steps on the ladder, with the finding.** The timeline asks `GET /activity?finding=…&kind=tier_changed&limit=100` for every finding's page, and again whenever the finding is asked for again. Each entry carries a whole copy of the finding. A list of steps on the finding's own answer, each with its cause, removes the request and lets a step with no item say why it happened. See [Evidence and discussion](../architecture/evidence-and-discussion.md).
- **Why an action isn't allowed, in the server's words.** `actions` on `GET /mod/users/{handle}` gives a code for each thing not allowed. The interface writes one general sentence for each code (`moderation/personActions.ts`), and the route's own message is more exact. See [Moderation](../architecture/moderation.md).
- **What a moderator may do to a finding.** `FindingModeration.tsx` decides by a rule of its own when to show itself, and offers levels from a list in the client. The finding's `actions` should say whether hiding and setting a level are allowed.
- **The report queue's people.** `actions` for each reported person, so a ban can be offered on the card again.
- **`who_sees` for the protected level as one sentence**, with the rule about downloads in a field of its own. It is three sentences today, which is long for the marking form on a phone. See [Location sensitivity](../architecture/sensitivity.md).
- **Ladder numbers as exact fractions.** `/meta` gives the disputed share as 0.33, so the guide writes "33%" beside "67%". One third would read better. The sentences around the numbers are the client's, and `/meta` has no field saying that moderators and admins weigh as trusted. See [Confidence and second looks](../architecture/confidence.md).
- **Elevation words.** A sentence for each `elevation_status` of `GET /geo/point`, a status that tells "this server isn't set up to fetch" from "failed", and a sentence for each terrain refusal code, tile and profile alike. See [Terrain](../architecture/terrain.md).
- **A notebook note that joins figures into a grid reference.** Markup such as `SU 123**456**` makes a reference the text as typed doesn't hold. The printable report shows such a note as plain text (`services/notes_markdown.py`), and the interface's renderer can't know to. The server should refuse the note when it is saved, or tell the interface to show it plain. A test should first settle whether the check at saving reads only the typed text.
- **Numbers and lists with no route:** the points needed for trusted (`TRUSTED_AT` in `moderation/access.ts`), which parts of moderation a role opens, the classes that invite a line (`LINEAR_CLASSES`), the zoom from which records are drawn one by one, a profile's caps, the scan limits and the repository's address.
- **Words with no route:** the kinds of helper in Help wanted and each strand's name, the names of roles, of moderation actions and of what they act on, and the words for a stance, an outcome and a kind of credit.

**Exit criteria:**

- Each item is served by a route and read by the interface, or is struck from this list with the reason.
- The interface's copy of each served item is gone, and `pnpm gen:api` has been run.

### WS2 — Small faults in the interface

**Status:** Not started. Hours.

**Deliverables:**

- Dates are formatted in local time on a record's page and in investigations, and in UTC on a finding's page. West of Greenwich a date with no time can show a day early. One rule for all three. See [The interface](../architecture/interface.md).
- With every terrain tile in view refused and the street overlay off, the map is black apart from the notice. The default layers include the streets. See [The map](../architecture/map.md).
- The terrain notice watches the main pane only. A refused tile in the comparison pane gets the layer's toast and no reason.
- The reason a height is approximate is a tooltip and hidden text for a screen reader. A sighted person using a keyboard or a tablet doesn't meet it.
- The guide has no notes for the two hillshade layers other publishers serve, `ea_hillshade` and `nls_hillshade`.
- `finding/NextSteps.tsx` shows a step code `/meta` doesn't name by its prompt, with no button. It could use the step's label.
- The shots spec for investigations, "the lists", failed once with two "Accept" buttons and passed in the runs either side. The cause isn't known. The in-memory stand-in isn't shared: each page gets a new one, and the shots run one at a time. CI doesn't run shots. See [Testing](../architecture/testing.md).
- Form screenshots scroll 4 to 16 pixels differently from run to run, so they can't be compared exactly.

**Exit criteria:**

- Each fault is fixed with a test that fails without the fix, or is struck from this list with the reason.

### WS3 — The LERC abort, reported upstream

**Status:** Not started. The owner wants faults in dependencies reported.

A process aborts in LERC when `pyogrio`'s GDAL loads before `rasterio`'s. `ingest/adapters/ogr.py` works round it, and `tests/ingest/adapters/test_ogr.py` reproduces it. See [Ingest, the refresh and jobs](../architecture/ingest.md).

**Deliverables:**

- The fault reduced to a few lines that use none of this project's code.
- A report to the project at fault, with those lines, after a search for an existing report.

**Exit criteria:**

- The report is filed and linked from the comment beside the workaround.

## Phase exit criteria

When all of these are true, this plan closes:

- [ ] Every item of WS1 and WS2 is done or struck with its reason.
- [ ] The owner has answered each of the three choices, and the answer is in the area doc it changes.
- [ ] The LERC abort is reported upstream.
- [ ] Each area doc's Implementation status no longer lists an item this plan closed.

## References

- [`v1-england.md`](v1-england.md): WS7, the interface work this plan follows.
- [`architecture/README.md`](../architecture/README.md): the area docs.
- [libgeos/geos#1604](https://github.com/libgeos/geos/issues/1604): the earlier upstream report, fixed by pull request 1607. The project's guards against it stay.
