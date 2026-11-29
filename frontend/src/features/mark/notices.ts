/**
 * The two short notices the marking form carries. The facts and most of the
 * words come from `/meta`: which classes start protected and who then sees
 * the place, and each nation's reporting route for finds.
 */

import type { FindReporting, Meta } from "../../api/meta.js";
import { levelLabel, lowerFirst, sensitivityLevel } from "../finding/describe.js";

/**
 * Who will see exactly where a new finding of this class is, in `/meta`'s
 * words, or null for a class that starts at the lowest level, or one `/meta`
 * doesn't list. Sensitivity is explained, never asked (Decision 0005): the
 * finder can protect an open finding later from the finding's page.
 */
export function sensitivityNotice(meta: Meta, featureClass: string | null): string | null {
  const level = meta.vocab.feature_classes.find((candidate) => candidate.id === featureClass)?.sensitivity;
  const lowest = meta.vocab.sensitivity_levels[0]?.id;
  if (level === undefined || lowest === undefined || level === lowest) return null;
  const starts = `Findings like this start ${lowerFirst(levelLabel(meta, level))}.`;
  const words = sensitivityLevel(meta, level);
  return words ? `${starts} ${words.who_sees}` : starts;
}

/** The opening of the finds notice. The rest is the reporting route for where the mark is. */
export const FINDS_NOTICE =
  "This map is for earthworks, not objects. If you've found something in the ground, don't mark it here.";

/**
 * Where to report a find in this nation, from `/meta`, or null when the
 * nation isn't known.
 */
export function findsRoute(meta: Meta, nation: string | null): FindReporting | null {
  return nation === null ? null : (meta.notices.find_reporting[nation] ?? null);
}
