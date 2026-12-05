import type { Locator, Page } from "@playwright/test";
import { SOURCE_URL } from "../src/features/problem/repository.js";
import { openMap, panelTitled } from "./support/app.js";
import { expect, test } from "./support/fixtures.js";
import { withMetaApp } from "./support/meta.js";

/**
 * The banner on a preview of a pull request (Decision 0045, point 8), in
 * fixture mode at desktop and phone width: its words, its place across the
 * top of the window with nothing of the app under it, and its absence on
 * the live site.
 */

async function box(locator: Locator): Promise<{ top: number; bottom: number }> {
  const found = await locator.boundingBox();
  expect(found, "on screen").not.toBeNull();
  return { top: found?.y ?? 0, bottom: (found?.y ?? 0) + (found?.height ?? 0) };
}

function banner(page: Page): Locator {
  return page.getByRole("region", { name: "Test copy" });
}

test("a preview says across the top of every page that it is a test copy", async ({ page }) => {
  await withMetaApp(page, { preview_pull_request: 12 });
  await openMap(page);
  const strip = banner(page);
  await expect(strip).toBeVisible();
  await expect(strip).toContainText("This is a test copy of pull request 12");
  await expect(strip).toContainText("Anything you make here is thrown away.");
  await expect(strip.getByRole("link", { name: /pull request 12/ })).toHaveAttribute("href", `${SOURCE_URL}/pull/12`);

  // Its words fit in it, on a phone too.
  const fits = await strip.evaluate((element) => element.scrollHeight <= element.clientHeight);
  expect(fits, "the banner's words fit inside it").toBe(true);

  // At the top of the window, and the search field below it, not under it.
  const stripBox = await box(strip);
  expect(stripBox.top).toBe(0);
  const search = await box(page.getByRole("combobox", { name: /Search for a place/ }));
  expect(search.top).toBeGreaterThanOrEqual(stripBox.bottom);

  // A panel opened from the map is below it too.
  await page.goto("/about");
  const about = panelTitled(page, "About OpenAntiquity");
  await expect(about).toBeVisible();
  await expect(banner(page)).toBeVisible();
  const heading = await box(about.getByRole("heading", { name: "About OpenAntiquity", level: 2 }));
  expect(heading.top).toBeGreaterThanOrEqual(stripBox.bottom);
});

test("the live site has no banner", async ({ page }) => {
  await openMap(page);
  await expect(page.getByRole("combobox", { name: /Search for a place/ })).toBeVisible();
  await expect(banner(page)).toHaveCount(0);
});
