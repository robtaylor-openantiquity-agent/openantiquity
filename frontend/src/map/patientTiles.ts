/**
 * Terrain tiles that wait their turn.
 *
 * The server draws a few terrain tiles at a time and lets a few more wait.
 * Past that it answers a tile at once with 503 and a `Retry-After`, so that
 * work for a map that has moved on isn't queued. A screen jumping to ground
 * nobody has looked at asks for more tiles than that at once. MapLibre takes
 * a 503 as a failed tile and never asks again, so those tiles stayed blank
 * and the layer was reported as not loading.
 *
 * This site's own terrain tiles are therefore fetched through a protocol of
 * their own, which asks again after the wait the server named, a little
 * longer each time, until the tile is drawn, the map cancels it, or the
 * limits here run out. Then, and for any other failure, the tile fails as it
 * would have.
 *
 * The refusal's code says what is wrong, and is read from its error
 * envelope. A 503 or a 429 that names a `Retry-After` is asked for again:
 * `tiles_busy`, `rate_limited`, `elevation_unavailable` while the server
 * remembers a failed read, and in development `elevation_preparing`. Two
 * codes never are, whatever they name, because asking again won't help
 * until someone puts the elevation supply right. A tile refused with one of
 * them is remembered for `REFUSAL_MEMORY_MS`, and while it is, the map's
 * asks for it, after a reload or a visit back, fail at once without a fetch.
 * A tile is never asked for sooner than the server said, nor while the page
 * is hidden. Each refusal is told to `onTileRefused` listeners, so the map
 * can say what is happening (Decision 0016 is why the server answers at
 * once rather than waiting).
 *
 * The protocol is registered once, where the app starts (`tileProtocol.ts`).
 * Until it is, addresses are left as they are and MapLibre fetches them
 * itself, so a map made without it still draws.
 */

import { retryAfterMs } from "../api/client.js";
import { isRecord } from "../api/guards.js";

/** Put before a tile address's own scheme, so `patient+https` is the protocol MapLibre looks up. */
const PREFIX = "patient+";
/** The schemes a tile address can have, each registered as `patient+<scheme>`. */
const SCHEMES = ["https", "http"] as const;

/** How often a tile is asked for before it is given up as failed. */
export const MAX_TRIES = 8;
/** The longest a tile is waited for in all, however long the server says. */
export const MAX_WAIT_MS = 30_000;
/** The shortest wait between two tries. */
const MIN_WAIT_MS = 1000;
/** How much longer each wait is than the one before it, as a share of the server's wait. */
const BACK_OFF = 0.5;
/** The most that is added to a wait at random, so a screenful of tiles doesn't come back all at once. */
const JITTER_MS = 400;

/** Refusals that are asked again when they name a wait: the server is busy, limiting, or still working. */
const RETRIED_STATUSES: ReadonlySet<number> = new Set([429, 503]);
/** Refusals that asking again won't mend, which are never asked again whatever wait they name. */
const NEVER_RETRIED: ReadonlySet<string> = new Set(["elevation_supply_refused", "elevation_credentials_missing"]);

/**
 * How long a tile refused as one asking again won't mend is failed at once,
 * without a fetch. The supply is put right by restarting the server with its
 * settings, so nothing changes sooner on its own.
 */
export const REFUSAL_MEMORY_MS = 10 * 60_000;
/** The most refused tiles remembered at once. The oldest is forgotten first. */
const MAX_REMEMBERED = 1000;

/** When each tile asking again won't mend was refused, and its code, oldest first, by address. */
const unmendable = new Map<string, { code: string; status: number; at: number }>();

/** Forget every refused tile, so each is fetched again the next time the map asks. */
export function forgetRefusedTiles(): void {
  unmendable.clear();
}

/**
 * True for a tile failure asking again won't mend: a refusal whose code
 * says the elevation supply isn't set up. The map's notice says why those
 * parts are blank, so the map's own tile tracker leaves such failures out.
 */
export function isUnmendableRefusal(error: unknown): boolean {
  return isRecord(error) && typeof error.code === "string" && NEVER_RETRIED.has(error.code);
}

/** The tiles the server draws on its tile workers, which are the ones it may put off (`api/tiles.py`). */
const DRAWN_PATHS = ["/tiles/lidar/", "/tiles/dem/"] as const;

let registered = false;

/** The address MapLibre is given for one of this site's own terrain tiles. Any other address is returned as it is. */
export function patientUrl(url: string, origin: string): string {
  if (!registered) return url;
  const base = origin.replace(/\/$/, "");
  if (!DRAWN_PATHS.some((path) => url.startsWith(`${base}${path}`))) return url;
  if (!SCHEMES.some((scheme) => url.startsWith(`${scheme}://`))) return url;
  return `${PREFIX}${url}`;
}

/** The address a patient tile is really fetched from. */
export function plainUrl(url: string): string {
  return url.startsWith(PREFIX) ? url.slice(PREFIX.length) : url;
}

export interface PatientOptions {
  fetch?: typeof fetch;
  /** Wait `ms`, or reject as the signal does if it is aborted first. */
  wait?: (ms: number, signal: AbortSignal) => Promise<void>;
  /** Resolve once the page can be seen, or reject as the signal does if it is aborted first. */
  visible?: (signal: AbortSignal) => Promise<void>;
  /** A number from 0 up to 1, for the jitter. */
  random?: () => number;
  /** The time now, in milliseconds, for how long a refusal is remembered. */
  now?: () => number;
}

export interface LoadedTile {
  data: ArrayBuffer;
  cacheControl?: string | null;
  expires?: string | null;
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    function onAbort(): void {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/** Resolve at once while the page shows, and otherwise once it is shown again. */
function whenVisible(signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  if (typeof document === "undefined" || document.visibilityState !== "hidden") return Promise.resolve();
  return new Promise((resolve, reject) => {
    function stop(): void {
      document.removeEventListener("visibilitychange", onChange);
      signal.removeEventListener("abort", onAbort);
    }
    function onChange(): void {
      if (document.visibilityState === "hidden") return;
      stop();
      resolve();
    }
    function onAbort(): void {
      stop();
      reject(signal.reason);
    }
    document.addEventListener("visibilitychange", onChange);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/** Note a tile refused as one asking again won't mend, forgetting the oldest past the limit. */
function remember(url: string, code: string, status: number, at: number): void {
  unmendable.delete(url);
  unmendable.set(url, { code, status, at });
  if (unmendable.size > MAX_REMEMBERED) {
    const oldest = unmendable.keys().next().value;
    if (oldest !== undefined) unmendable.delete(oldest);
  }
}

/** The code in a refusal's error envelope, such as `tiles_busy`, or null when it has none. The body is read. */
async function refusalCode(response: Response): Promise<string | null> {
  try {
    const payload: unknown = await response.json();
    const error = isRecord(payload) && isRecord(payload.error) ? payload.error : undefined;
    return typeof error?.code === "string" && error.code !== "" ? error.code : null;
  } catch {
    return null;
  }
}

/** A tile the server refused, with the fields MapLibre's own request error has and its listeners read. */
export class TileRefusedError extends Error {
  constructor(
    readonly status: number,
    readonly statusText: string,
    readonly url: string,
    /** The code from the refusal's error envelope, or null when it had none. */
    readonly code: string | null = null,
  ) {
    super(`Tile refused (${status}${code ? ` ${code}` : ""}): ${url}`);
    this.name = "TileRefusedError";
  }
}

/** One refusal of one tile: what the server said, and whether the tile is being asked for again. */
export interface TileRefusal {
  url: string;
  status: number;
  code: string | null;
  /** True while the tile waits to be asked for again, false once it is given up. */
  retrying: boolean;
}

type RefusalListener = (refusal: TileRefusal) => void;
const refusalListeners = new Set<RefusalListener>();

/** Call `listener` with every refusal of a patient tile. Returns a function that stops listening. */
export function onTileRefused(listener: RefusalListener): () => void {
  refusalListeners.add(listener);
  return () => {
    refusalListeners.delete(listener);
  };
}

function tell(refusal: TileRefusal): void {
  for (const listener of [...refusalListeners]) listener(refusal);
}

/** Fetch one tile, asking again while the server says it is busy. The shape MapLibre's `addProtocol` wants. */
export async function loadPatiently(
  request: { url: string },
  controller: AbortController,
  options: PatientOptions = {},
): Promise<LoadedTile> {
  const ask = options.fetch ?? fetch;
  const wait = options.wait ?? sleep;
  const visible = options.visible ?? whenVisible;
  const random = options.random ?? Math.random;
  const now = options.now ?? Date.now;
  const url = plainUrl(request.url);
  const { signal } = controller;
  const known = unmendable.get(url);
  if (known !== undefined && now() - known.at < REFUSAL_MEMORY_MS) {
    tell({ url, status: known.status, code: known.code, retrying: false });
    throw new TileRefusedError(known.status, "", url, known.code);
  }
  let waited = 0;
  for (let attempt = 1; ; attempt++) {
    const response = await ask(url, { signal });
    if (response.ok) {
      return {
        data: await response.arrayBuffer(),
        cacheControl: response.headers.get("Cache-Control"),
        expires: response.headers.get("Expires"),
      };
    }
    const { status } = response;
    const code = await refusalCode(response);
    if (code !== null && NEVER_RETRIED.has(code)) remember(url, code, status, now());
    const named =
      RETRIED_STATUSES.has(status) && !(code !== null && NEVER_RETRIED.has(code))
        ? retryAfterMs(response.headers.get("Retry-After"))
        : null;
    const longer = named === null ? null : Math.max(named, MIN_WAIT_MS) * (1 + BACK_OFF * (attempt - 1));
    const left = MAX_WAIT_MS - waited;
    // Never asked for sooner than the server said: a wait past what is left gives the tile up now.
    if (longer === null || attempt >= MAX_TRIES || longer > left) {
      tell({ url, status, code, retrying: false });
      throw new TileRefusedError(status, response.statusText, url, code);
    }
    const pause = Math.min(longer + random() * JITTER_MS, left);
    tell({ url, status, code, retrying: true });
    await wait(pause, signal);
    waited += pause;
    // A hidden page asks for nothing: the tile waits until the page is seen again.
    await visible(signal);
  }
}

/** Have MapLibre fetch patient tile addresses through `loadPatiently`, and from now on hand such addresses out. */
export function registerPatientTiles(
  addProtocol: (
    name: string,
    load: (request: { url: string }, controller: AbortController) => Promise<LoadedTile>,
  ) => void,
): void {
  for (const scheme of SCHEMES)
    addProtocol(`${PREFIX}${scheme}`, (request, controller) => loadPatiently(request, controller));
  registered = true;
}
