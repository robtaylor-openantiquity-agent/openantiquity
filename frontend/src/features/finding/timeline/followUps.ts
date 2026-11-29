/**
 * The follow-up timeline: what happened on the ground and on record, drawn
 * from the evidence the finding's page already has, and the steps the
 * finding took on the ladder, from its `tier_changed` events. It is a second
 * view of that evidence and those events, not a store of its own.
 *
 * Which kinds are follow-ups is `/meta`'s to say: an evidence kind's
 * `follow_up` is `field` or `official` for the kinds the backend logs as
 * `followup_logged`.
 */

import type { EvidenceKind, Meta } from "../../../api/meta.js";
import type { components } from "../../../api/schema.js";
import type { Evidence } from "../types.js";

export type ActivityEvent = components["schemas"]["ActivityOut"];
export type ActivityPage = components["schemas"]["Page_ActivityOut_"];

/** The kinds of evidence that are follow-ups, in the vocabulary's order. A value this build doesn't know isn't one. */
export function followUpKinds(meta: Meta): EvidenceKind[] {
  return meta.vocab.evidence_kinds.filter((kind) => kind.follow_up === "field" || kind.follow_up === "official");
}

/** The day a follow-up happened: when it says it did, or else the day it was added. */
export function entryDay(item: Pick<Evidence, "occurred_on" | "created_at">): string {
  return item.occurred_on ?? item.created_at.slice(0, 10);
}

/** The follow-ups among the evidence, in date order, oldest first. Ties keep the order they were added in. */
export function timelineEntries(meta: Meta, evidence: readonly Evidence[]): Evidence[] {
  const kinds = new Set(followUpKinds(meta).map((kind) => kind.id));
  return evidence
    .filter((item) => kinds.has(item.kind))
    .sort((a, b) => entryDay(a).localeCompare(entryDay(b)) || a.created_at.localeCompare(b.created_at) || a.id - b.id);
}

/** One step the finding took on the ladder. */
export interface LadderStep {
  /** The event's id. */
  id: number;
  at: string;
  /** The tier it went to. */
  to: string;
  /** Up or down the ladder, or `to` when this build can't place a tier on it. */
  direction: "up" | "down" | "to";
  /**
   * The evidence item whose adding, removal or verification caused it, or
   * null for a step caused by a second look, a vote, a change of class or of
   * shape, moderation, creation or withdrawal. The item may since have gone.
   */
  evidenceId: number | null;
}

/**
 * Which way a step on the ladder went: up or down, or `to` when this build
 * can't place one of the two tiers on the ladder, as with a tier a later
 * server added, or when the step names no tier it came from.
 */
export function stepDirection(meta: Meta, from: string | null | undefined, to: string): LadderStep["direction"] {
  const order = meta.vocab.tiers.map((tier) => tier.id);
  const [before, after] = [from ? order.indexOf(from) : -1, order.indexOf(to)];
  if (before === -1 || after === -1) return "to";
  return after > before ? "up" : "down";
}

/** The finding's steps on the ladder, oldest first, from its `tier_changed` events. */
export function ladderSteps(meta: Meta, events: readonly ActivityEvent[]): LadderStep[] {
  const steps: LadderStep[] = [];
  for (const event of [...events].sort((a, b) => a.id - b.id)) {
    const { tier_from: from, tier_to: to, evidence_id: evidenceId } = event.details;
    if (event.kind !== "tier_changed" || !from || !to) continue;
    const direction = stepDirection(meta, from, to);
    steps.push({ id: event.id, at: event.created_at, to, direction, evidenceId: evidenceId ?? null });
  }
  return steps;
}

/**
 * Which steps go on the timeline's entries, by the item each names, and
 * which stand on their own: those that name no item, or one that isn't an
 * entry, because it is desk evidence or has been hidden or deleted.
 */
export function placeSteps(
  steps: readonly LadderStep[],
  entryIds: ReadonlySet<number>,
): { onEntries: Map<number, LadderStep[]>; alone: LadderStep[] } {
  const onEntries = new Map<number, LadderStep[]>();
  const alone: LadderStep[] = [];
  for (const step of steps) {
    if (step.evidenceId !== null && entryIds.has(step.evidenceId)) {
      onEntries.set(step.evidenceId, [...(onEntries.get(step.evidenceId) ?? []), step]);
    } else {
      alone.push(step);
    }
  }
  return { onEntries, alone };
}
