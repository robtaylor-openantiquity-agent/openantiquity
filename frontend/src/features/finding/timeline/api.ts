import { apiFetch } from "../../../api/client.js";
import type { ActivityPage } from "./followUps.js";

/** How many events the timeline reads: far more steps than any one finding has taken. */
const LADDER_EVENTS = 100;

/** A finding's steps on the ladder, newest first, from the public feed, each naming the item that caused it. */
export function fetchLadderEvents(publicId: string, signal?: AbortSignal): Promise<ActivityPage> {
  return apiFetch<ActivityPage>("/activity", {
    query: { finding: publicId, kind: "tier_changed", limit: LADDER_EVENTS },
    signal,
  });
}
