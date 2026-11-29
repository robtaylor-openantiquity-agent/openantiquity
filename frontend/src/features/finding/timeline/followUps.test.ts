import { describe, expect, it } from "vitest";
import { evidenceFixture, OTHER } from "../../../test/fixtures/findingPage.js";
import { metaFixture } from "../../../test/fixtures/meta.js";
import { type ActivityEvent, followUpKinds, ladderSteps, placeSteps, timelineEntries } from "./followUps.js";

function step(
  id: number,
  from: string,
  to: string,
  evidenceId: number | null = null,
  at = "2026-11-05T10:00:00Z",
): ActivityEvent {
  return {
    id,
    kind: "tier_changed",
    created_at: at,
    actor: OTHER,
    finding: null,
    investigation: null,
    details: {
      tier_from: from as ActivityEvent["details"]["tier_from"],
      tier_to: to as ActivityEvent["details"]["tier_to"],
      ...(evidenceId === null ? {} : { evidence_id: evidenceId }),
    },
  };
}

describe("which evidence is a follow-up", () => {
  it("is every kind /meta says is a field or official follow-up, in its order", () => {
    expect(followUpKinds(metaFixture).map((kind) => kind.id)).toEqual([
      "photo",
      "field_visit",
      "geophysics",
      "excavation",
      "her_record",
      "designation",
      "publication",
    ]);
  });

  it("puts them in date order, by when they happened, and leaves out the desk evidence", () => {
    const evidence = [
      evidenceFixture({ id: 1, kind: "historic_map" }),
      evidenceFixture({ id: 2, kind: "excavation", occurred_on: "2026-09-01", created_at: "2026-11-01T00:00:00Z" }),
      evidenceFixture({ id: 3, kind: "field_visit", occurred_on: "2026-06-12", created_at: "2026-11-03T00:00:00Z" }),
      // No date of its own: the day it was added counts.
      evidenceFixture({ id: 4, kind: "her_record", created_at: "2026-10-20T12:00:00Z" }),
      evidenceFixture({ id: 5, kind: "geophysics", occurred_on: "2026-06-12", created_at: "2026-11-04T00:00:00Z" }),
    ];
    expect(timelineEntries(metaFixture, evidence).map((item) => item.id)).toEqual([3, 5, 2, 4]);
  });

  it("takes /meta's word for it, whatever group a kind is in, and passes over a value it doesn't know", () => {
    const [visit, dig] = metaFixture.vocab.evidence_kinds.filter((kind) => kind.follow_up === "field");
    if (!visit || !dig) throw new Error("the fixture has field kinds");
    const later = {
      ...metaFixture,
      vocab: {
        ...metaFixture.vocab,
        evidence_kinds: [
          { ...visit, group: "desk" },
          { ...dig, follow_up: "ritual" as "none" },
        ],
      },
    };
    expect(followUpKinds(later).map((kind) => kind.id)).toEqual([visit.id]);
  });
});

describe("the steps the finding took", () => {
  it("are its tier changes, oldest first, each naming the item that caused it or none", () => {
    const events = [step(12, "probable", "ground_checked", 7), step(3, "spotted", "seen"), step(4, "seen", "spotted")];
    expect(ladderSteps(metaFixture, events)).toEqual([
      { id: 3, at: "2026-11-05T10:00:00Z", to: "seen", direction: "up", evidenceId: null },
      { id: 4, at: "2026-11-05T10:00:00Z", to: "spotted", direction: "down", evidenceId: null },
      { id: 12, at: "2026-11-05T10:00:00Z", to: "ground_checked", direction: "up", evidenceId: 7 },
    ]);
  });

  it("leaves out other kinds of event, and a step whose tier isn't given", () => {
    const logged: ActivityEvent = { ...step(1, "seen", "probable", 7), kind: "followup_logged" };
    const blank: ActivityEvent = { ...step(2, "seen", "probable"), details: {} };
    expect(ladderSteps(metaFixture, [logged, blank])).toEqual([]);
  });

  it("says a step to or from a tier this build has no entry for moved, neither up nor down", () => {
    expect(ladderSteps(metaFixture, [step(1, "seen", "celebrated")])[0]).toMatchObject({
      to: "celebrated",
      direction: "to",
    });
  });

  it("puts a step on the entry it names, and lists any other on its own, a missing item as no item", () => {
    const steps = ladderSteps(metaFixture, [
      step(1, "spotted", "seen"),
      step(2, "probable", "ground_checked", 7),
      step(3, "ground_checked", "probable", 99),
      step(4, "ground_checked", "confirmed", 7, "2026-11-09T10:00:00Z"),
    ]);
    const { onEntries, alone } = placeSteps(steps, new Set([7, 8]));
    expect(onEntries.get(7)?.map((each) => each.id)).toEqual([2, 4]);
    expect(onEntries.has(8)).toBe(false);
    expect(alone.map((each) => each.id)).toEqual([1, 3]);
  });
});
