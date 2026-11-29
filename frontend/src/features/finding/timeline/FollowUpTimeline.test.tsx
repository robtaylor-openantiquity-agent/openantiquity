import { screen, waitFor, within } from "@testing-library/react";
import { userEvent } from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { type ApiRoutes, apiError, routeApi } from "../../../test/apiRoutes.js";
import {
  EXPERT,
  evidenceFixture,
  OTHER,
  seenFixture,
  squareFixture,
  suggestionsFixture,
} from "../../../test/fixtures/findingPage.js";
import { meFixture } from "../../../test/fixtures/me.js";
import { json, mapReady, renderShell, setUpShellTests, signedOutResponse } from "../../../test/shellHarness.js";
import type { Me } from "../../account/api.js";
import { useAccountUi } from "../../account/requireAccount.js";
import { resetDraftsForTests } from "../../drafts/store.js";
import type { FindingDetail } from "../types.js";
import type { ActivityEvent } from "./followUps.js";

vi.mock("maplibre-gl", async () => {
  const fake = await import("../../../test/fakeMapLibre.js");
  return { Map: fake.FakeMap };
});

const harness = setUpShellTests();

const MEMBER = meFixture({ handle: "BrightBank3", display_name: "Gertrude Bell" });

beforeEach(() => {
  useAccountUi.setState({ sheet: null, waiting: [] });
  localStorage.clear();
  resetDraftsForTests();
});

/** A dig in September that moved the finding up, a visit in June, and an old map that isn't a follow-up. */
function withFollowUps(overrides: Partial<FindingDetail> = {}): FindingDetail {
  return seenFixture({
    evidence: [
      evidenceFixture({ id: 1, kind: "historic_map" }),
      evidenceFixture({
        id: 2,
        kind: "excavation",
        title: "Trial trench across the ditch",
        occurred_on: "2026-09-01",
        organisation: "Wessex Archaeology",
        outcome: "supports",
        url: "https://reports.example.org/trench",
        contributor: EXPERT,
        created_at: "2026-11-01T00:00:00Z",
      }),
      evidenceFixture({
        id: 3,
        kind: "field_visit",
        title: null,
        url: null,
        note: "A low bank, just visible in the grass.",
        occurred_on: "2026-06-12",
        outcome: "inconclusive",
        created_at: "2026-11-03T00:00:00Z",
      }),
    ],
    ...overrides,
  });
}

function tierChanged(
  id: number,
  createdAt: string,
  from: string,
  to: string,
  evidenceId: number | null,
  actor: ActivityEvent["actor"] = null,
): ActivityEvent {
  return {
    id,
    kind: "tier_changed",
    created_at: createdAt,
    actor,
    finding: null,
    investigation: null,
    details: {
      tier_from: from as ActivityEvent["details"]["tier_from"],
      tier_to: to as ActivityEvent["details"]["tier_to"],
      ...(evidenceId === null ? {} : { evidence_id: evidenceId }),
    },
  };
}

/**
 * Newest first, as the feed sends them: the dig moved it up, a second look
 * moved it before that and names no item, and an item since deleted took it
 * back once.
 */
const EVENTS: ActivityEvent[] = [
  tierChanged(43, "2026-11-01T00:00:01Z", "probable", "ground_checked", 2, EXPERT),
  tierChanged(42, "2026-10-20T09:00:00Z", "ground_checked", "probable", 99, OTHER),
  tierChanged(41, "2026-10-10T09:00:00Z", "spotted", "seen", null),
];

function serve(finding: FindingDetail, me: Me | null = MEMBER): ApiRoutes {
  return routeApi(harness.fetchMock(), {
    "GET /auth/me": () => (me ? json(me) : signedOutResponse()),
    "GET /findings/f-ring": () => json(finding),
    "GET /findings/f-ring/comments": () => json({ items: [], next_cursor: null }),
    "GET /findings/f-ring/suggested-records": () => json(suggestionsFixture([])),
    "GET /findings/f-ring/mentions": () => json({ items: [], next_cursor: null }),
    "GET /activity": () => json({ items: EVENTS, next_cursor: null }),
  });
}

async function open(routes: ApiRoutes, finding: FindingDetail) {
  void routes;
  renderShell(`/f/${finding.public_id}`);
  await mapReady();
  const panel = within(await screen.findByRole("complementary", { name: finding.title }));
  const section = within(await panel.findByRole("region", { name: "Timeline" }));
  return { panel, section };
}

describe("the follow-up timeline", () => {
  it("lists what happened on the ground in date order, with who, what it found, a link and the move it made", async () => {
    const finding = withFollowUps();
    const routes = serve(finding);
    const { section } = await open(routes, finding);
    const list = within(section.getByRole("list", { name: "What happened, oldest first" }));
    await waitFor(() => expect(list.getAllByRole("listitem")).toHaveLength(4));
    const [visit, dig, ...steps] = list.getAllByRole("listitem");

    const theVisit = within(visit as HTMLElement);
    expect(theVisit.getByText("12 June 2026")).toBeVisible();
    expect(theVisit.getByText("Site visit")).toBeVisible();
    expect(theVisit.getByText(`Logged by ${OTHER.display_name}`)).toBeVisible();
    expect(theVisit.getByText("Couldn't tell")).toBeVisible();
    expect(theVisit.getByText("A low bank, just visible in the grass.")).toBeVisible();
    expect(theVisit.queryByRole("link")).toBeNull();

    const theDig = within(dig as HTMLElement);
    expect(theDig.getByText("1 September 2026")).toBeVisible();
    expect(theDig.getByText("Trial trench across the ditch")).toBeVisible();
    expect(theDig.getByText(`By Wessex Archaeology, logged by ${EXPERT.display_name}`)).toBeVisible();
    expect(theDig.getByText("Found it")).toBeVisible();
    // Named for its entry, so it stands apart in a list of the page's links.
    expect(
      theDig.getByRole("link", { name: "Open the link for Excavation, 1 September 2026 (opens in a new tab)" }),
    ).toHaveAttribute("href", "https://reports.example.org/trench");
    // The dig moved it up, as its step names it, and the label says so in words as well as colour.
    expect(await theDig.findByText(/It moved the finding up to/)).toHaveTextContent("Checked on the ground");
    expect(theVisit.queryByText(/It moved the finding/)).toBeNull();

    // A step a second look caused names no item, and one whose item is gone is a step with no item too.
    const [looked, gone] = steps.map((step) => within(step as HTMLElement));
    expect(looked?.getByText("10 October 2026")).toBeVisible();
    expect(looked?.getByText(/^It moved up to/)).toHaveTextContent("Seen by others");
    expect(gone?.getByText("20 October 2026")).toBeVisible();
    expect(gone?.getByText(/^It went back to/)).toHaveTextContent("Probable");
    expect(section.queryByRole("alert")).toBeNull();

    // The steps come from the finding's own tier changes in the public feed.
    const [call] = routes.callsTo("GET /activity");
    expect(call?.url.searchParams.get("finding")).toBe("f-ring");
    expect(call?.url.searchParams.getAll("kind")).toEqual(["tier_changed"]);
  });

  it("names desk evidence still on the page that moved it, on a step of its own", async () => {
    const finding = withFollowUps();
    const routes = serve(finding);
    routes.on("GET /activity", () =>
      json({ items: [tierChanged(50, "2026-11-04T09:00:00Z", "seen", "corroborated", 1, OTHER)], next_cursor: null }),
    );
    const { section } = await open(routes, finding);
    const step = await section.findByText(/^It moved up to/);
    expect(step).toHaveTextContent("Corroborated");
    expect(
      within(step.closest("li") as HTMLElement).getByText("This followed the old map added under Evidence."),
    ).toBeVisible();
  });

  it("links nothing that isn't a web address", async () => {
    const finding = withFollowUps();
    const [first, dig, visit] = finding.evidence;
    if (!first || !dig || !visit) throw new Error("the fixture has three items");
    const unsafe = { ...finding, evidence: [first, { ...dig, url: "javascript:alert(1)" }, visit] };
    const { section } = await open(serve(unsafe), unsafe);
    expect(await section.findByText("Trial trench across the ditch")).toBeVisible();
    expect(section.queryByRole("link")).toBeNull();
  });

  it("says what goes there when nothing has happened yet", async () => {
    const finding = seenFixture({ evidence: [evidenceFixture({ id: 1, kind: "historic_map" })] });
    const routes = serve(finding);
    routes.on("GET /activity", () => json({ items: [], next_cursor: null }));
    const { section } = await open(routes, finding);
    await waitFor(() => expect(routes.callsTo("GET /activity")).toHaveLength(1));
    expect(
      section.getByText(/Nothing yet\. A site visit, a survey, a dig or a new heritage record goes here/),
    ).toBeVisible();
  });

  it("still lists the entries when the moves couldn't be loaded, and tries again", async () => {
    const finding = withFollowUps();
    const routes = serve(finding);
    let fail = true;
    routes.on("GET /activity", () =>
      fail ? apiError(503, "unavailable", "The server is busy.") : json({ items: EVENTS, next_cursor: null }),
    );
    const { section } = await open(routes, finding);
    expect(await section.findByRole("alert")).toHaveTextContent(
      "The steps it took on the ladder couldn't be loaded. The server is busy.",
    );
    expect(section.getAllByRole("listitem")).toHaveLength(2);
    fail = false;
    await userEvent.setup().click(section.getByRole("button", { name: "Try again" }));
    expect(await section.findByText(/It moved the finding up to/)).toBeVisible();
  });

  it("asks for the moves once more after a passing failure, and not after a refusal", async () => {
    const finding = withFollowUps();
    const routes = serve(finding);
    routes.on("GET /activity", () => apiError(503, "unavailable", "The server is busy."));
    const { section } = await open(routes, finding);
    await waitFor(() => expect(routes.callsTo("GET /activity")).toHaveLength(2), { timeout: 3000 });
    expect(await section.findByRole("alert")).toHaveTextContent("The server is busy.");
    await new Promise((resolve) => setTimeout(resolve, 1500));
    expect(routes.callsTo("GET /activity")).toHaveLength(2);
  });

  it("doesn't ask for the moves again when the server refuses them", async () => {
    const finding = withFollowUps();
    const routes = serve(finding);
    routes.on("GET /activity", () => apiError(422, "invalid", "That isn't a finding."));
    const { section } = await open(routes, finding);
    expect(await section.findByRole("alert")).toHaveTextContent("That isn't a finding.");
    await new Promise((resolve) => setTimeout(resolve, 1500));
    expect(routes.callsTo("GET /activity")).toHaveLength(1);
  });

  it("adds an entry through the evidence form, which reminds people of the rules before a visit", async () => {
    const user = userEvent.setup();
    const finding = withFollowUps();
    const { panel, section } = await open(serve(finding), finding);
    await user.click(section.getByRole("button", { name: "Add to the timeline" }));
    // Only the kinds that are follow-ups, each explained beside it.
    const chooser = within(section.getByRole("heading", { name: "What happened?" }).parentElement as HTMLElement);
    expect(chooser.queryByRole("button", { name: "Old map" })).toBeNull();
    const visit = chooser.getByRole("button", { name: "Site visit" });
    expect(visit).toHaveAccessibleDescription(/Notes from someone who has been to look/);
    await user.click(visit);
    const form = within(await panel.findByRole("form", { name: "Add site visit" }));
    expect(form.getByRole("note")).toHaveTextContent(/landowner's permission/);
    expect(section.queryByRole("heading", { name: "What happened?" })).toBeNull();
    // Focus follows to the form that opened, in the evidence section.
    await waitFor(() => expect(panel.getByRole("heading", { name: "Add site visit" })).toHaveFocus());
  });

  it("keeps the person's place: focus goes into the chooser, and back to the button on Cancel or Escape", async () => {
    const user = userEvent.setup();
    const finding = withFollowUps();
    const { section } = await open(serve(finding), finding);
    await user.click(section.getByRole("button", { name: "Add to the timeline" }));
    expect(section.getByRole("heading", { name: "What happened?" })).toHaveFocus();
    await user.click(section.getByRole("button", { name: "Cancel" }));
    expect(section.getByRole("button", { name: "Add to the timeline" })).toHaveFocus();

    await user.keyboard("{Enter}");
    expect(section.getByRole("heading", { name: "What happened?" })).toHaveFocus();
    await user.tab();
    await user.keyboard("{Escape}");
    expect(section.queryByRole("heading", { name: "What happened?" })).toBeNull();
    expect(section.getByRole("button", { name: "Add to the timeline" })).toHaveFocus();
  });

  it("isn't offered to add to for someone who sees only the square", async () => {
    const finding = squareFixture({ evidence: withFollowUps().evidence });
    const { section } = await open(serve(finding, null), finding);
    await waitFor(() => expect(section.getAllByRole("listitem")).toHaveLength(4));
    await waitFor(() => expect(section.queryByRole("button", { name: "Add to the timeline" })).toBeNull());
  });
});
