import type { ReportTarget } from "../reports/api.js";
import { ReportButton } from "../reports/ReportButton.js";

/**
 * The report button's place on a finding's page. This file once held places
 * for parts of the page built later. The mentions and the follow-up timeline
 * that had places here are now in `features/mentions/` and `timeline/`.
 */

/**
 * The report button, for a finding, a comment, a piece of evidence, a photo
 * or anything else on the page (DESIGN.md, "Protecting sites"). Nobody is
 * offered it on their own work.
 */
export function ReportSlot({
  target,
  ownerHandle,
  label,
}: {
  target: ReportTarget;
  ownerHandle: string | null;
  label?: string;
}) {
  return <ReportButton target={target} ownerHandle={ownerHandle} label={label} />;
}
