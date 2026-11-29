import { ApiError, apiFetch } from "../../../api/client.js";
import type { components, operations } from "../../../api/schema.js";
import { MAX_WAIT_MS } from "../../../map/patientTiles.js";
import { type LngLat, lineLengthM, sampleCount } from "./line.js";

/** `POST /terrain/profile`, as the generated schema has it. */
export type ProfileOut = operations["terrain_profile"]["responses"][200]["content"]["application/json"];
export type ProfileSample = components["schemas"]["ProfileSample"];
type ProfileRequest = components["schemas"]["ProfileRequest"];

export function fetchProfile(points: readonly LngLat[], signal?: AbortSignal): Promise<ProfileOut> {
  if (points.length < 2) throw new Error("A profile needs at least two points");
  const body: ProfileRequest = {
    line: { type: "LineString", coordinates: points.map(([lng, lat]): [number, number] => [lng, lat]) },
    samples: sampleCount(lineLengthM(points)),
  };
  return apiFetch<ProfileOut>("/terrain/profile", { method: "POST", body, signal });
}

/**
 * What a refusal that names a wait means, by its code: the server limits how
 * many profiles one person asks for, can't read the elevation just now, or
 * in development is still adding it. A profile refused so is asked for once
 * more after the wait (`profileWait`).
 */
const PUT_OFF: Readonly<Record<string, { status: number; words: string }>> = {
  rate_limited: { status: 429, words: "Too many height profiles have been asked for just now." },
  elevation_unavailable: { status: 503, words: "The heights along this line can't be read just now." },
  elevation_preparing: { status: 503, words: "The heights along this line are being added now." },
};

/** Why the server put a profile off, in a sentence, and the wait it named, or null for any other failure. */
export function profileRefusal(error: unknown): { words: string; wait: number | null } | null {
  if (!(error instanceof ApiError) || !Object.hasOwn(PUT_OFF, error.code)) return null;
  const known = PUT_OFF[error.code];
  return known?.status === error.status ? { words: known.words, wait: error.retryAfterMs } : null;
}

/**
 * How long to wait before asking for a refused profile again, or null when
 * it isn't asked for again on its own: asking again won't help, or the
 * server named a wait longer than a terrain tile is waited for in all. The
 * panel then says why at once and offers Try again. While the page is
 * hidden, TanStack Query holds the retry until it is seen again.
 */
export function profileWait(error: unknown): number | null {
  const wait = profileRefusal(error)?.wait ?? null;
  return wait !== null && wait <= MAX_WAIT_MS ? wait : null;
}
