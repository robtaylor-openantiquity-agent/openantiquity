import type { Locator, Page } from "@playwright/test";
import type { FindingDetail } from "../src/features/finding/types.js";
import { FINDER, finderView } from "../src/test/fixtures/findingPage.js";
import { fakeSession, meWith } from "./support/account.js";
import { boxOf, openMap } from "./support/app.js";
import { fakeFindingPage } from "./support/findingPage.js";
import { fakeFindings } from "./support/findings.js";
import { expect, test } from "./support/fixtures.js";
import { apiRoute } from "./support/network.js";

/**
 * Titles, in fixture mode, at desktop and phone width. A finding saved with
 * no title typed is sent with none, and the server names it from its own
 * anchor: what it looks like and its one-kilometre square. The server
 * renames that default title when the finding moves, and the page shows the
 * title each answer gives. The interface's own guess is only the title
 * field's placeholder.
 */

const VIEW = "#m=16/51.4286/-1.8542/0/0&v=composite";
const THE_FINDER = meWith({ handle: FINDER.handle, display_name: FINDER.display_name });

function isPhone(page: Page): boolean {
  return (page.viewportSize()?.width ?? 0) < 720;
}

function panelOf(page: Page, name: string | RegExp): Locator {
  return page.getByRole("complementary", { name });
}

/** A tap on a phone, a click on a desktop. */
async function tapMap(page: Page, x: number, y: number): Promise<void> {
  if (isPhone(page)) await page.touchscreen.tap(x, y);
  else await page.mouse.click(x, y);
}

test("a spot its finder moves takes the title the server renamed it to", async ({ page }) => {
  await fakeSession(page, THE_FINDER);
  const finding = finderView({ title: "Round barrow or mound in SU 10 69" });
  const fake = await fakeFindingPage(page, finding, { me: THE_FINDER });
  const sent: unknown[] = [];
  // The title was the server's default, so the server renames it for the square the spot moved into.
  const moved: FindingDetail = { ...finding, title: "Round barrow or mound in SU 11 69" };
  await page.route(apiRoute(`/findings/${finding.public_id}`), (route) => {
    if (route.request().method() !== "PATCH") return route.fallback();
    sent.push(route.request().postDataJSON());
    fake.set(moved);
    return route.fulfill({ contentType: "application/json", body: JSON.stringify(moved) });
  });
  await openMap(page, `/f/${finding.public_id}${VIEW}`);
  await panelOf(page, finding.title).getByRole("button", { name: "Change the shape" }).click();
  const tool = panelOf(page, "Change the shape");
  await expect(tool).toBeVisible();
  const handle = page.getByRole("button", { name: /^Point 1 of 1,/ });
  await handle.focus();
  for (let step = 0; step < 3; step++) await page.keyboard.press("Shift+ArrowRight");
  if (isPhone(page)) await page.getByRole("button", { name: "Done" }).click();
  await tool.getByRole("button", { name: "Save the shape" }).click();

  await expect(panelOf(page, moved.title)).toBeVisible();
  await expect(panelOf(page, moved.title).getByRole("heading", { name: moved.title })).toBeVisible();
  expect(sent).toHaveLength(1);
  expect(sent[0]).not.toHaveProperty("title");
});

test("a line saved with no title typed is sent with none, and named by the server", async ({ page }) => {
  await fakeSession(page, meWith());
  const findings = await fakeFindings(page);
  await openMap(page, `/mark${VIEW}`);
  const stage = await boxOf(page.locator(".fc-stage"));
  const middle = { x: stage.x + stage.width / 2, y: stage.y + stage.height / 2 };
  await tapMap(page, middle.x - 60, middle.y - 30);
  await tapMap(page, middle.x + 40, middle.y - 10);
  await page.getByRole("button", { name: "Finish" }).click();
  const form = panelOf(page, "Mark a finding");
  await form.getByRole("radio", { name: "Linear bank or ditch" }).click();
  // The client's guess at the name is a placeholder only, never a value.
  const title = form.getByLabel("Title");
  await expect(title).toHaveValue("");
  await expect(title).toHaveAttribute("placeholder", /^Linear bank or ditch in SU \d{2} \d{2}$/);
  await form.getByRole("button", { name: "Save finding" }).click();

  await expect(page).toHaveURL(/\/f\/new-1#/);
  const [body] = findings.created;
  expect(body?.path?.points).toHaveLength(2);
  expect(body).not.toHaveProperty("title");
  await expect(panelOf(page, /^Linear bank or ditch in SU \d{2} \d{2}$/)).toBeVisible();
});
