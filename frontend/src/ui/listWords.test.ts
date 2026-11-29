import { describe, expect, it } from "vitest";
import { listWords } from "./listWords.js";

describe("listWords", () => {
  it("joins the last two with the word given, and the rest with commas", () => {
    expect(listWords(["Google", "Apple", "OpenStreetMap"], "or")).toBe("Google, Apple or OpenStreetMap");
    expect(listWords(["one", "two"], "and")).toBe("one and two");
  });

  it("gives one item as it is, and nothing for none", () => {
    expect(listWords(["Google"], "or")).toBe("Google");
    expect(listWords([], "and")).toBe("");
  });
});
