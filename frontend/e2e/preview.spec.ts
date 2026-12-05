import type { Locator, Page } from "@playwright/test";
import { SOURCE_URL } from "../src/features/problem/repository.js";
import { openMap, panelTitled, sheetTo } from "./support/app.js";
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

for (const preview of [true, false]) {
  test(`on a phone, a full sheet leaves the search field in sight ${preview ? "on a preview" : "on the live site"}`, async ({
    page,
  }) => {
    test.skip((page.viewportSize()?.width ?? 0) >= 720, "phone layout only");
    if (preview) await withMetaApp(page, { preview_pull_request: 12 });
    await openMap(page, "/about");
    await expect(panelTitled(page, "About OpenAntiquity")).toBeVisible();
    await sheetTo(page, "full");
    await expect(page.locator(".fc-shell")).toHaveAttribute("data-sheet", "full");
    // Let the sheet finish moving.
    let before = Number.NaN;
    await expect
      .poll(async () => {
        const now = (await box(page.locator(".fc-sheet"))).top;
        const still = now === before;
        before = now;
        return still;
      })
      .toBe(true);
    const sheet = await box(page.locator(".fc-sheet"));
    const search = await box(page.getByRole("combobox", { name: /Search for a place/ }));
    expect(search.bottom).toBeLessThanOrEqual(sheet.top);
    // The sheet reaches down to the tab bar, with no gap and no overlap.
    const tabs = await box(page.getByRole("navigation", { name: "Modes" }));
    expect(Math.round(sheet.bottom)).toBe(Math.round(tabs.top));
  });
}

test("on a preview, a full sheet stops the same gap below the strip after the window narrows into the phone layout", async ({
  page,
}) => {
  test.skip((page.viewportSize()?.width ?? 0) >= 720, "run once, from the phone project");
  await page.setViewportSize({ width: 900, height: 844 });
  await withMetaApp(page, { preview_pull_request: 12 });
  await openMap(page, "/about");
  await expect(page.locator(".fc-shell")).toHaveAttribute("data-layout", "desktop");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".fc-shell")).toHaveAttribute("data-layout", "phone");
  await sheetTo(page, "full");
  await expect(page.locator(".fc-shell")).toHaveAttribute("data-sheet", "full");
  let before = Number.NaN;
  await expect
    .poll(async () => {
      const now = (await box(page.locator(".fc-sheet"))).top;
      const still = now === before;
      before = now;
      return still;
    })
    .toBe(true);
  const strip = await box(banner(page));
  const sheet = await box(page.locator(".fc-sheet"));
  // SHEET_TOP_GAP in Shell.tsx: the room a full sheet leaves above it, here below the strip.
  expect(sheet.top - strip.bottom).toBe(68);
});

/** A phone with a notch 44 px deep, as Chromium can be told to have one. */
async function withNotch(page: Page): Promise<void> {
  const session = await page.context().newCDPSession(page);
  await session.send("Emulation.setSafeAreaInsetsOverride", { insets: { top: NOTCH } });
}

const NOTCH = 44;

for (const preview of [true, false]) {
  test(`on a phone with a notch, the search field clears it once ${preview ? "on a preview" : "on the live site"}`, async ({
    page,
  }) => {
    test.skip((page.viewportSize()?.width ?? 0) >= 720, "phone layout only");
    await withNotch(page);
    if (preview) await withMetaApp(page, { preview_pull_request: 12 });
    await openMap(page);
    const search = await box(page.getByRole("combobox", { name: /Search for a place/ }));
    if (preview) {
      // The strip takes the notch and sits below it. The shell below the strip has no notch to clear.
      const strip = await box(banner(page));
      expect(strip.bottom).toBe(NOTCH + 40);
      expect(search.top).toBe(strip.bottom + 12);
    } else {
      expect(search.top).toBe(NOTCH + 12);
    }
  });
}

test("the live site has no banner", async ({ page }) => {
  await openMap(page);
  await expect(page.getByRole("combobox", { name: /Search for a place/ })).toBeVisible();
  await expect(banner(page)).toHaveCount(0);
});
