import { afterEach, describe, expect, it, vi } from "vitest";
import { metaFixture } from "../test/fixtures/meta.js";
import { json } from "../test/http.js";
import { MetaError } from "./meta.js";
import { fetchMeta } from "./useMeta.js";

/** `/meta` as a server older than this build sends it, without the ladder. */
function withoutLadder(): unknown {
  const { ladder: _ladder, ...rest } = structuredClone(metaFixture);
  return rest;
}

/** Answer each `fetch` with the next of `answers`, noting what it was asked with. */
function stubFetch(...answers: Array<Response | Error>) {
  const mock = vi.fn(async (_url: string, _init?: RequestInit) => {
    const next = answers.shift();
    if (next === undefined) throw new Error("asked more often than the test allowed for");
    if (next instanceof Error) throw next;
    return next;
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a copy of /meta the interface can't read", () => {
  it("is asked for once more past the browser's cache, and the fresh answer is read", async () => {
    const mock = stubFetch(json(withoutLadder()), json(metaFixture));

    await expect(fetchMeta()).resolves.toEqual(metaFixture);

    expect(mock).toHaveBeenCalledTimes(2);
    expect(mock.mock.calls[0]?.[1]?.cache).toBeUndefined();
    expect(mock.mock.calls[1]?.[1]?.cache).toBe("reload");
  });

  it("fails as before when the fresh answer can't be read either", async () => {
    const mock = stubFetch(json(withoutLadder()), json(withoutLadder()));

    await expect(fetchMeta()).rejects.toBeInstanceOf(MetaError);
    expect(mock).toHaveBeenCalledTimes(2);
  });

  it("isn't asked for again when the request itself fails", async () => {
    const mock = stubFetch(new TypeError("Failed to fetch"));

    await expect(fetchMeta()).rejects.toMatchObject({ code: "network_error" });
    expect(mock).toHaveBeenCalledTimes(1);
  });

  it("asks once when the first answer can be read", async () => {
    const mock = stubFetch(json(metaFixture));

    await expect(fetchMeta()).resolves.toEqual(metaFixture);
    expect(mock).toHaveBeenCalledTimes(1);
  });
});
