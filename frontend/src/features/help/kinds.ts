/**
 * The kinds of help on offer, so people can pick the sort of work they like
 * (docs/DESIGN.md, "Five minutes at a time"): second looks, one kind for
 * each strand of desk evidence (old maps, aerial photos, heritage records
 * and so on), going to look on the ground, and finding it on record.
 *
 * The strands, their evidence kinds, which steps a second look meets and
 * the words for each step code come from `/meta` (`vocab.next_steps`, read
 * through `finding/describe.ts`, whose `isAnswerStep` decides which steps
 * are blind). The server sends the steps grouped by code, counts the
 * evidence step's findings by each strand they lack, and lists one strand's
 * findings (`GET /review/tasks`). `/meta` names the step codes for the work
 * they ask, but not the strands, nor the kinds of people who do each kind
 * of work, such as "Map detectives". Those are written here, a known gap,
 * and a step code with no entry here is shown in `/meta`'s words.
 */

import {
  BookOpen,
  Eye,
  Footprints,
  HandHelping,
  Layers,
  Link2,
  type LucideIcon,
  Map as MapIcon,
  Plane,
  ScrollText,
} from "lucide-react";
import type { Meta } from "../../api/meta.js";
import { isAnswerStep, stepRule } from "../finding/describe.js";
import { findingStepPath } from "../finding/stepLink.js";
import type { TaskGroup, TaskItem } from "./api.js";

export interface HelpKind {
  /** Its address under `/help/`. */
  id: string;
  /** What the people who do it are called, such as "Map detectives". */
  name: string;
  /** What the work is, in a sentence. */
  line: string;
  /** The server's step code. Second looks have several, and use the queue instead. */
  code: string;
  /** The evidence strand, for a kind of desk evidence. */
  strand: string | null;
  /** Done blind, through the second-look queue, never from a list that names the finding. */
  blind: boolean;
  icon: LucideIcon;
}

export const SECOND_LOOK_KIND = "second-look";

const EVIDENCE_STEP = "need_strand";

interface Words {
  name: string;
  line: string;
  icon: LucideIcon;
}

const STRAND_WORDS: Record<string, Words> = {
  lidar: {
    name: "Layer lookers",
    line: "Layer lookers check a finding in another LIDAR view, or with the light from another side.",
    icon: Layers,
  },
  aerial: { name: "Sky checkers", line: "Sky checkers look for cropmarks and shadows in aerial photos.", icon: Plane },
  historic_map: {
    name: "Map detectives",
    line: "Map detectives check old maps for a feature drawn or named there.",
    icon: MapIcon,
  },
  records: {
    name: "Record matchers",
    line: "Record matchers link findings to the heritage records that already describe them.",
    icon: Link2,
  },
  literature: { name: "Readers", line: "Readers look for a mention in books, articles and reports.", icon: BookOpen },
};

const CODE_WORDS: Record<string, Words> = {
  need_ground: {
    name: "Field walkers",
    line: "Field walkers go and look, with the landowner's permission, and say what they found on the ground.",
    icon: Footprints,
  },
  need_official: {
    name: "Record keepers",
    line: "Record keepers find it in a Historic Environment Record (the local list of known sites), a designation or a publication.",
    icon: ScrollText,
  },
};

const SECOND_LOOK: HelpKind = {
  id: SECOND_LOOK_KIND,
  name: "Second looks",
  line: "Look at a finding in the view its finder used, and say whether you can see it. You're shown what they thought afterwards, so your eye stays your own.",
  code: "need_observers",
  strand: null,
  blind: true,
  icon: Eye,
};

/** "need_photo" becomes "Need photo", for a step code even `/meta` has no words for. */
function codeName(code: string): string {
  const words = code.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Every kind of help, in the order offered, including kinds that have nothing waiting just now. */
export function helpKinds(meta: Meta, groups: readonly TaskGroup[]): HelpKind[] {
  const kinds: HelpKind[] = [SECOND_LOOK];
  // The strands of the evidence step, in the vocabulary's order.
  const wanted = stepRule(meta, EVIDENCE_STEP)?.evidence_kinds ?? [];
  const strands: string[] = [];
  for (const kind of meta.vocab.evidence_kinds) {
    if (wanted.includes(kind.id) && !strands.includes(kind.strand)) strands.push(kind.strand);
  }
  for (const strand of strands) {
    const first = meta.vocab.evidence_kinds.find((kind) => kind.strand === strand);
    const words = STRAND_WORDS[strand] ?? {
      name: first?.label ?? codeName(strand),
      line: first?.hint ?? "",
      icon: HandHelping,
    };
    kinds.push({ id: strand, ...words, code: EVIDENCE_STEP, strand, blind: false });
  }
  for (const [code, words] of Object.entries(CODE_WORDS))
    kinds.push({ id: code, ...words, code, strand: null, blind: false });
  // A step this build has no entry for still gets listed, in /meta's words.
  for (const group of groups) {
    if (isAnswerStep(meta, group.code) || kinds.some((kind) => kind.code === group.code)) continue;
    kinds.push(codeKind(meta, group.code, group.items.find((item) => item.step)?.step?.prompt));
  }
  return kinds;
}

/** Step codes as the server writes them, such as `need_ground`. */
const STEP_CODE = /^need_[a-z_]+$/;

/**
 * A kind for a step code this build has no entry for, in `/meta`'s words for
 * it. A page left open across a deploy can meet a code its `/meta` doesn't
 * name either, which is named from the code, with the task's own prompt.
 */
export function codeKind(meta: Meta, code: string, prompt?: string): HelpKind {
  const rule = stepRule(meta, code);
  const name = rule?.label ?? codeName(code);
  const line = rule?.description ?? prompt ?? "Findings that need this next.";
  return { id: code, name, line, code, strand: null, blind: false, icon: HandHelping };
}

/**
 * The kind an address names: one of ours, or a step code this build has no
 * entry for, which `/meta` lists or which looks like one.
 */
export function kindFromAddress(meta: Meta, id: string): HelpKind | null {
  const known = findKind(helpKinds(meta, []), id);
  if (known) return known;
  const code = stepRule(meta, id) !== undefined || STEP_CODE.test(id);
  return code && !isAnswerStep(meta, id) ? codeKind(meta, id) : null;
}

export function findKind(kinds: readonly HelpKind[], id: string): HelpKind | undefined {
  return kinds.find((kind) => kind.id === id);
}

/**
 * The tasks of this kind among those loaded: for a strand, the pages the
 * server sent for that strand alone. Second looks are never listed by their
 * finding.
 */
export function kindTasks(kind: HelpKind, groups: readonly TaskGroup[]): TaskItem[] {
  if (kind.blind) return [];
  const items = groups.filter((group) => group.code === kind.code).flatMap((group) => group.items);
  // Only a step that names its finding is listed, however the server groups it.
  return items.filter((item) => item.finding !== null && item.step !== null);
}

/**
 * How many findings want this kind of help, as the server counts them: a
 * whole group's total, or for a strand the evidence group's count of the
 * findings lacking it. Second looks count the busiest of their groups,
 * because one finding can want several of them at once.
 */
export function kindCount(meta: Meta, kind: HelpKind, groups: readonly TaskGroup[]): number {
  if (kind.blind) {
    return Math.max(0, ...groups.filter((group) => isAnswerStep(meta, group.code)).map((group) => group.total));
  }
  const group = groups.find((each) => each.code === kind.code);
  if (!group) return 0;
  if (kind.strand === null) return group.total;
  return group.strands.find((each) => each.strand === kind.strand)?.total ?? 0;
}

export function countWords(count: number): string {
  if (count === 0) return "Nothing waiting";
  return `${count} ${count === 1 ? "finding" : "findings"}`;
}

/** A task's finding, opened with the form for this kind of work ready. */
export function taskPath(kind: HelpKind, item: TaskItem): string {
  return findingStepPath(item.public_id, item.code, kind.strand);
}
