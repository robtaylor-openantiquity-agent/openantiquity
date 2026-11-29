/**
 * The confidence ladder's rules in plain words, for the guide, with every
 * number taken from `/meta`'s `ladder` (the engine's thresholds) and every
 * step and state named by `/meta`'s labels. Nothing here holds a threshold,
 * so the guide says what the server decides by. A step or state this build
 * has no words for is passed over, and one `/meta` doesn't list isn't shown.
 */

import type { Meta } from "../../api/meta.js";
import { labelOf } from "../finding/describe.js";

const NUMBER = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });

/** A weight or a count as a short number: "2", "1.5". */
export function numberWords(value: number): string {
  return NUMBER.format(value);
}

/**
 * A share between 0 and 1: "2 in 3" when it is that fraction exactly, and
 * a percentage otherwise, so 0.33 is never passed off as a third.
 */
export function shareWords(share: number): string {
  for (let whole = 2; whole <= 10; whole += 1) {
    const part = Math.round(share * whole);
    if (part > 0 && Math.abs(part / whole - share) < 1e-9) return `${part} in ${whole}`;
  }
  return `${NUMBER.format(share * 100)}%`;
}

/** "A member's answer counts for 1, a trusted member's for 1.5 and an archaeologist's for 3." */
export function weightWords(meta: Meta): string {
  const { member, trusted, expert } = meta.ladder.weights;
  return `A member's answer counts for ${numberWords(member)}, a trusted member's for ${numberWords(trusted)} and an archaeologist's for ${numberWords(expert)}.`;
}

/** "A, B and C". */
function andList(items: readonly string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

export interface RuleWords {
  id: string;
  label: string;
  /** What it takes, with the server's numbers. */
  words: string;
}

type Words = (meta: Meta, label: (id: string) => string) => string;

/** What each step above the first needs, by tier id. */
const TIER_WORDS: Record<string, Words> = {
  seen: ({ ladder: { seen } }) =>
    `Yes answers from other people add up to ${numberWords(seen.weight)} or more, from at least ${numberWords(seen.observers)} people, and are at least ${shareWords(seen.ratio)} of the weight of every answer.`,
  corroborated: ({ ladder: { corroborated: rule, evidence } }, label) =>
    `${label("seen")}, and at least ${numberWords(rule.strands)} kinds of evidence at the desk support it, each added by someone other than the finder or endorsed by someone whose answer counts for at least ${numberWords(evidence.endorsement_weight)}. Answers naming what it is add up to ${numberWords(rule.class_support)} or more, and at least ${shareWords(rule.class_agreement)} of that weight, from at least ${numberWords(rule.class_people)} people, names the same thing.`,
  probable: (meta, label) => {
    const { probable } = meta.ladder;
    const checks = andList(meta.vocab.checks.map((check) => `“${check.question}”`));
    return `${label("corroborated")}, and each check is cleared${checks ? `: ${checks}` : ""}. A check is cleared when the people who can see it and say no to it add up to ${numberWords(probable.check_weight)} or more, and to more than ${numberWords(probable.check_margin)} times those who give that explanation. It also needs a yes from a trusted member or an archaeologist, or yes answers adding up to ${numberWords(probable.seen_without_reviewer)}.`;
  },
  ground_checked: ({ ladder: { evidence } }) =>
    `A visit or survey that supports it, endorsed by someone else whose answer counts for at least ${numberWords(evidence.endorsement_weight)}, or added by a trusted member or an archaeologist. It needn't have climbed the steps below.`,
};

/** What puts a finding in each state other than open and withdrawn, by state id. */
const STATE_WORDS: Record<string, Words> = {
  known: ({ ladder: { evidence } }) =>
    `The link to the record adds up to ${numberWords(evidence.known_weight)} or more, counting whoever linked it and everyone who endorsed the link.`,
  disputed: ({ ladder: { disputed } }) =>
    `Yes and no answers each add up to ${numberWords(disputed.weight)} or more, and yes is more than ${shareWords(disputed.ratio_low)} and less than ${shareWords(disputed.ratio_high)} of the weight. Evidence pointing both ways disputes it too.`,
  ruled_out: ({ ladder: { ruled_out: rule } }) =>
    `No answers add up to ${numberWords(rule.unseen)} or more and yes is at most ${shareWords(rule.ratio)} of the weight, or one explanation adds up to ${numberWords(rule.explanation)} or more and to more than the yes answers.`,
};

function rulesOf(meta: Meta, list: ReadonlyArray<{ id: string; label: string }>, words: Record<string, Words>) {
  const label = (id: string) => labelOf(meta.vocab.tiers, id);
  return list.flatMap((entry): RuleWords[] => {
    const say = words[entry.id];
    return say ? [{ id: entry.id, label: entry.label, words: say(meta, label) }] : [];
  });
}

/** What each step `/meta` lists needs, in the ladder's order, for the steps this build has words for. */
export function ladderRules(meta: Meta): RuleWords[] {
  return rulesOf(meta, meta.vocab.tiers, TIER_WORDS);
}

/** What puts a finding in each state `/meta` lists that this build has words for. */
export function stateRules(meta: Meta): RuleWords[] {
  return rulesOf(meta, meta.vocab.states, STATE_WORDS);
}
