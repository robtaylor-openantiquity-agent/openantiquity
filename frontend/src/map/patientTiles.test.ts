import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import {
  forgetRefusedTiles,
  isUnmendableRefusal,
  loadPatiently,
  MAX_TRIES,
  MAX_WAIT_MS,
  onTileRefused,
  patientUrl,
  plainUrl,
  REFUSAL_MEMORY_MS,
  registerPatientTiles,
  type TileRefusal,
  TileRefusedError,
} from "./patientTiles.js";

const ORIGIN = "https://openantiquity.org";
const TILE = `${ORIGIN}/tiles/lidar/composite/15/16198/10594.png?v=abc`;

function answer(status: number, headers: Record<string, string> = {}, body = "png", code = "tiles_busy"): Response {
  const envelope = JSON.stringify({ error: { code, message: "Not now." } });
  return new Response(status === 200 ? body : envelope, { status, headers });
}

/** Every refusal the loader reports while `run` runs. */
async function refusalsDuring(run: () => Promise<unknown>): Promise<TileRefusal[]> {
  const heard: TileRefusal[] = [];
  const stop = onTileRefused((refusal) => heard.push(refusal));
  try {
    await run().catch(() => undefined);
  } finally {
    stop();
  }
  return heard;
}

beforeEach(() => forgetRefusedTiles());

/** A loader whose waits are noted and take no time, and whose fetch gives each answer in turn. */
function harness(answers: Array<Response | Error>, now: () => number = Date.now) {
  const waits: number[] = [];
  const asked: string[] = [];
  const fetch = vi.fn(async (url: RequestInfo | URL) => {
    asked.push(String(url));
    const next = answers.shift();
    if (next === undefined) throw new Error("asked more often than the test allowed for");
    if (next instanceof Error) throw next;
    return next;
  });
  const wait = vi.fn(async (ms: number) => {
    waits.push(ms);
  });
  const load = (controller = new AbortController()) =>
    loadPatiently({ url: patientUrl(TILE, ORIGIN) }, controller, { fetch, wait, random: () => 0, now });
  return { load, waits, asked, fetch };
}

describe("before the protocol is registered", () => {
  it("leaves every address alone, so MapLibre fetches it itself", async () => {
    vi.resetModules();
    const fresh = await import("./patientTiles.js");
    expect(fresh.patientUrl(TILE, ORIGIN)).toBe(TILE);
  });
});

const protocols = new Map<string, unknown>();
beforeAll(() => {
  registerPatientTiles((name, load) => protocols.set(name, load));
});

describe("which tiles are asked for patiently", () => {
  it("registers a protocol for each scheme a tile address can have", () => {
    expect([...protocols.keys()].sort()).toEqual(["patient+http", "patient+https"]);
  });

  it("wraps this site's own tiles and gives the address back unchanged", () => {
    const wrapped = patientUrl(TILE, ORIGIN);
    expect(wrapped).toBe(`patient+${TILE}`);
    expect(plainUrl(wrapped)).toBe(TILE);
  });

  it("keeps the template's braces", () => {
    const template = `${ORIGIN}/tiles/lidar/composite/{z}/{x}/{y}.png?v=abc`;
    expect(plainUrl(patientUrl(template, ORIGIN))).toBe(template);
  });

  it("wraps the height tiles too", () => {
    const dem = `${ORIGIN}/tiles/dem/{z}/{x}/{y}.png?v=abc`;
    expect(patientUrl(dem, ORIGIN)).toBe(`patient+${dem}`);
  });

  it("leaves other people's tiles, and tiles of ours the server never puts off, alone", () => {
    const theirs = "https://tiles.example.org/tiles/lidar/{z}/{x}/{y}.png";
    expect(patientUrl(theirs, ORIGIN)).toBe(theirs);
    const records = `${ORIGIN}/tiles/records/{z}/{x}/{y}.mvt?v=abc`;
    expect(patientUrl(records, ORIGIN)).toBe(records);
  });
});

describe("a tile the server is too busy to draw", () => {
  it("is asked for again after the wait the server named, and then drawn", async () => {
    const { load, waits, asked } = harness([answer(503, { "Retry-After": "1" }), answer(200)]);

    const loaded = await load();

    expect(new TextDecoder().decode(loaded.data)).toBe("png");
    expect(asked).toEqual([TILE, TILE]);
    expect(waits).toEqual([1000]);
  });

  it("waits a little longer each time it is put off", async () => {
    const busy = () => answer(503, { "Retry-After": "1" });
    const { load, waits } = harness([busy(), busy(), busy(), answer(200)]);

    await load();

    expect(waits).toHaveLength(3);
    expect(waits[1]).toBeGreaterThan(waits[0] ?? 0);
    expect(waits[2]).toBeGreaterThan(waits[1] ?? 0);
  });

  it("is given up as failed once it has been put off too often, with the status the server gave", async () => {
    const { load, fetch, waits } = harness(
      Array.from({ length: MAX_TRIES }, () => answer(503, { "Retry-After": "1" })),
    );

    await expect(load()).rejects.toMatchObject({ status: 503, url: TILE });
    expect(fetch).toHaveBeenCalledTimes(MAX_TRIES);
    expect(waits.reduce((sum, ms) => sum + ms, 0)).toBeLessThanOrEqual(MAX_WAIT_MS);
  });

  it("isn't asked for again sooner than the server says, so a wait past the limit fails it at once", async () => {
    const { load, waits, fetch } = harness([answer(503, { "Retry-After": "600" })]);

    await expect(load()).rejects.toMatchObject({ status: 503 });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(waits).toEqual([]);
  });

  it("is asked for again once its wait has run out the limit, and no more", async () => {
    const unavailable = () => answer(503, { "Retry-After": "20" }, "", "elevation_unavailable");
    const { load, waits, fetch } = harness([unavailable(), unavailable()]);

    await expect(load()).rejects.toMatchObject({ status: 503, code: "elevation_unavailable" });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(waits).toEqual([20_000]);
    expect(waits.reduce((sum, ms) => sum + ms, 0)).toBeLessThanOrEqual(MAX_WAIT_MS);
  });

  it("stops waiting when the map no longer wants the tile", async () => {
    const controller = new AbortController();
    const fetch = vi.fn(async () => answer(503, { "Retry-After": "1" }));
    const wait = vi.fn(async (_ms: number, signal: AbortSignal) => {
      controller.abort();
      signal.throwIfAborted();
    });

    const loading = loadPatiently({ url: patientUrl(TILE, ORIGIN) }, controller, { fetch, wait, random: () => 0 });

    await expect(loading).rejects.toMatchObject({ name: "AbortError" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("a tile the server is limiting", () => {
  it("is asked for again after the wait a rate limit names, as a busy one is", async () => {
    const { load, waits } = harness([answer(429, { "Retry-After": "2" }, "", "rate_limited"), answer(200)]);

    const loaded = await load();

    expect(new TextDecoder().decode(loaded.data)).toBe("png");
    expect(waits).toEqual([2000]);
  });

  it("fails at once when a rate limit names no wait", async () => {
    const { load, fetch } = harness([answer(429, {}, "", "rate_limited")]);

    await expect(load()).rejects.toMatchObject({ status: 429, code: "rate_limited" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("a tile asking again won't help", () => {
  it.each(["elevation_supply_refused", "elevation_credentials_missing"])(
    "is never asked for again when it is refused as %s, whatever wait it names",
    async (code) => {
      const { load, fetch, waits } = harness([answer(503, { "Retry-After": "1" }, "", code)]);

      await expect(load()).rejects.toMatchObject({ status: 503, code });
      expect(fetch).toHaveBeenCalledTimes(1);
      expect(waits).toEqual([]);
    },
  );
});

describe("a tile refused as one asking again won't mend", () => {
  it("fails at once without a fetch when the map asks for it again, and still says why", async () => {
    const { load, fetch } = harness([answer(503, { "Retry-After": "20" }, "", "elevation_credentials_missing")]);
    await expect(load()).rejects.toMatchObject({ code: "elevation_credentials_missing" });

    const heard = await refusalsDuring(async () => {
      await expect(load()).rejects.toMatchObject({ status: 503, code: "elevation_credentials_missing", url: TILE });
      await expect(load()).rejects.toBeInstanceOf(TileRefusedError);
    });

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(heard).toEqual([
      { url: TILE, status: 503, code: "elevation_credentials_missing", retrying: false },
      { url: TILE, status: 503, code: "elevation_credentials_missing", retrying: false },
    ]);
  });

  it("is fetched again once it has been remembered for long enough", async () => {
    let clock = 1_000_000;
    const refused = () => answer(503, {}, "", "elevation_supply_refused");
    const { load, fetch } = harness([refused(), refused()], () => clock);
    await expect(load()).rejects.toMatchObject({ code: "elevation_supply_refused" });
    clock += REFUSAL_MEMORY_MS - 1;
    await expect(load()).rejects.toMatchObject({ code: "elevation_supply_refused" });
    expect(fetch).toHaveBeenCalledTimes(1);
    clock += 1;
    await expect(load()).rejects.toMatchObject({ code: "elevation_supply_refused" });
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("isn't remembered for a refusal asking again may mend", async () => {
    const { load, fetch } = harness([answer(404, {}, "", "not_found"), answer(200)]);
    await expect(load()).rejects.toMatchObject({ status: 404 });
    await expect(load()).resolves.toBeDefined();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("is told apart from other failures, so the map's tile tracker can leave it out", () => {
    expect(isUnmendableRefusal(new TileRefusedError(503, "", TILE, "elevation_credentials_missing"))).toBe(true);
    expect(isUnmendableRefusal(new TileRefusedError(503, "", TILE, "elevation_supply_refused"))).toBe(true);
    expect(isUnmendableRefusal(new TileRefusedError(503, "", TILE, "tiles_busy"))).toBe(false);
    expect(isUnmendableRefusal(new TileRefusedError(502, "", TILE))).toBe(false);
    expect(isUnmendableRefusal(new Error("Failed to fetch"))).toBe(false);
    expect(isUnmendableRefusal(undefined)).toBe(false);
  });
});

describe("a tile waiting while the page is hidden", () => {
  let hidden = false;
  beforeEach(() => {
    hidden = true;
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => (hidden ? "hidden" : "visible"));
  });
  afterEach(() => {
    hidden = false;
  });

  it("isn't asked for again until the page is seen", async () => {
    const asked: string[] = [];
    const fetch = vi.fn(async (url: RequestInfo | URL) => {
      asked.push(String(url));
      return asked.length === 1 ? answer(503, { "Retry-After": "1" }) : answer(200);
    });
    const loading = loadPatiently({ url: patientUrl(TILE, ORIGIN) }, new AbortController(), {
      fetch,
      wait: async () => undefined,
      random: () => 0,
    });

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fetch).toHaveBeenCalledTimes(1);

    hidden = false;
    document.dispatchEvent(new Event("visibilitychange"));
    await expect(loading).resolves.toBeDefined();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("stops waiting when the map no longer wants the tile", async () => {
    const controller = new AbortController();
    const fetch = vi.fn(async () => answer(503, { "Retry-After": "1" }));
    const loading = loadPatiently({ url: patientUrl(TILE, ORIGIN) }, controller, {
      fetch,
      wait: async () => undefined,
      random: () => 0,
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    controller.abort();

    await expect(loading).rejects.toMatchObject({ name: "AbortError" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("what is said about a refusal", () => {
  it("names each refusal's code and whether it is being asked for again", async () => {
    const { load } = harness([
      answer(503, { "Retry-After": "20" }, "", "elevation_preparing"),
      answer(503, { "Retry-After": "1" }),
      answer(200),
    ]);

    const heard = await refusalsDuring(load);

    expect(heard).toEqual([
      { url: TILE, status: 503, code: "elevation_preparing", retrying: true },
      { url: TILE, status: 503, code: "tiles_busy", retrying: true },
    ]);
  });

  it("says when a refused tile is given up", async () => {
    const { load } = harness([answer(502, {}, "", "elevation_fetch_failed")]);

    const heard = await refusalsDuring(load);

    expect(heard).toEqual([{ url: TILE, status: 502, code: "elevation_fetch_failed", retrying: false }]);
  });

  it("has no code for a refusal that isn't the server's own envelope", async () => {
    const { load } = harness([new Response("<html>Bad gateway</html>", { status: 502 })]);

    const heard = await refusalsDuring(load);

    expect(heard).toEqual([{ url: TILE, status: 502, code: null, retrying: false }]);
  });

  it("stops telling a listener once it has stopped listening", async () => {
    const heard: TileRefusal[] = [];
    const stop = onTileRefused((refusal) => heard.push(refusal));
    stop();
    const { load } = harness([answer(404, {}, "", "not_found")]);

    await expect(load()).rejects.toMatchObject({ status: 404 });
    expect(heard).toEqual([]);
  });
});

describe("a tile that fails for another reason", () => {
  it("fails at once when the server is unavailable and names no wait", async () => {
    const { load, fetch, waits } = harness([answer(503)]);

    await expect(load()).rejects.toMatchObject({ status: 503 });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(waits).toEqual([]);
  });

  it("fails at once on any other refusal", async () => {
    const { load, fetch } = harness([answer(404, {}, "", "not_found")]);

    await expect(load()).rejects.toMatchObject({ status: 404, url: TILE, code: "not_found" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("passes on a failure to reach the server", async () => {
    const { load } = harness([new TypeError("Failed to fetch")]);

    await expect(load()).rejects.toThrow("Failed to fetch");
  });
});

describe("a tile that is drawn", () => {
  it("carries the server's word on how long it may be kept", async () => {
    const { load } = harness([answer(200, { "Cache-Control": "public, max-age=31536000, immutable" })]);

    const loaded = await load();

    expect(loaded.cacheControl).toBe("public, max-age=31536000, immutable");
  });

  it("is asked for with the signal the map can cancel it by", async () => {
    const controller = new AbortController();
    const fetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.signal).toBe(controller.signal);
      return answer(200);
    });

    await loadPatiently({ url: patientUrl(TILE, ORIGIN) }, controller, { fetch });

    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
