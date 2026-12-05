import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { metaFixture } from "../../test/fixtures/meta.js";
import { mapReady, metaResponse, renderShell, setUpShellTests, usePhoneLayout } from "../../test/shellHarness.js";
import { SOURCE_URL } from "../problem/repository.js";

vi.mock("maplibre-gl", async () => {
  const fake = await import("../../test/fakeMapLibre.js");
  return { Map: fake.FakeMap };
});

const harness = setUpShellTests();

function servePreview(pullRequest: number): void {
  harness.answer("/meta", () =>
    metaResponse({ ...metaFixture, app: { ...metaFixture.app, preview_pull_request: pullRequest } }),
  );
}

/** The banner's words, as docs/UI.md fixes them. The link adds "(opens in a new tab)" for a screen reader. */
const WORDS =
  /^This is a test copy of pull request 12 \(opens in a new tab\)\. Anything you make here is thrown away\.$/;

describe("the banner on a preview of a pull request", () => {
  it("says on the map that the site is a test copy, and links to the pull request", async () => {
    servePreview(12);
    renderShell();
    await mapReady();
    const banner = screen.getByRole("region", { name: "Test copy" });
    expect(banner).toHaveTextContent(WORDS);
    const link = within(banner).getByRole("link", { name: /^pull request 12 ?\(opens in a new tab\)$/ });
    expect(link).toHaveAttribute("href", `${SOURCE_URL}/pull/12`);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")?.split(" ")).toEqual(expect.arrayContaining(["noopener", "noreferrer"]));
  });

  it("stays over every page", async () => {
    servePreview(12);
    renderShell("/about");
    await mapReady();
    expect(await screen.findByRole("complementary", { name: "About OpenAntiquity" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Test copy" })).toHaveTextContent(WORDS);
  });

  it("is there on a phone too", async () => {
    usePhoneLayout();
    servePreview(12);
    renderShell();
    await mapReady();
    expect(screen.getByRole("region", { name: "Test copy" })).toHaveTextContent(WORDS);
  });

  it("isn't on the live site", async () => {
    renderShell();
    await mapReady();
    expect(screen.queryByRole("region", { name: "Test copy" })).toBeNull();
    expect(screen.queryByText(/test copy/i)).toBeNull();
  });
});
