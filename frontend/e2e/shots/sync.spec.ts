import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { type Page, test } from "@playwright/test";
import {
  bannedPersonFixture,
  deletedPersonFixture,
  modPersonFixture,
  OUT_OF_REACH_ACTIONS,
} from "../../src/test/fixtures/people.js";
import { fakeSession, meWith } from "../support/account.js";
import { isPhone, openMap } from "../support/app.js";
import { withMetaApp } from "../support/meta.js";
import { fakeModeration } from "../support/moderation.js";
import { stubNetwork } from "../support/network.js";
import { answerCompositeTiles, drawCompositeHere } from "../support/terrain.js";

/**
 * Screenshots, at desktop and phone width, of what the interface reads from
 * the API for moderation and the about pages: the member lookup for a
 * member, a banned person, a deleted account, a moderator out of reach and
 * each refusal; the about page and a notice with a contact address and
 * without one; the guide's ladder with its numbers; and the map when the
 * server can't fetch the terrain in view, before and after a move. They
 * assert nothing.
 */

const OUT = process.env.FIELDCLUB_SHOTS_DIR ?? "test-results/shots";
mkdirSync(OUT, { recursive: true });

const MORAG = meWith({ handle: "ModMorag", display_name: "Morag Kerr", role: "moderator" });

async function shoot(page: Page, name: string): Promise<void> {
  await page.waitForTimeout(400);
  const size = page.viewportSize();
  await page.screenshot({ path: join(OUT, `sync-${name}-${size?.width}x${size?.height}.png`) });
}

/** On a phone, raise the sheet to its full stop. */
async function fullSheet(page: Page): Promise<void> {
  if (!isPhone(page)) return;
  await page.getByRole("button", { name: /Panel is .* Press to resize\./ }).click();
}

test.beforeEach(async ({ page }) => {
  await stubNetwork(page);
});

test("the member lookup", async ({ page }) => {
  await fakeSession(page, MORAG);
  const member = modPersonFixture();
  const banned = bannedPersonFixture();
  const deleted = deletedPersonFixture();
  const max = modPersonFixture({
    handle: "ModMax",
    display_name: "Max Moss",
    role: "moderator",
    actions: OUT_OF_REACH_ACTIONS,
  });
  await fakeModeration(page, {
    persons: { [member.handle]: member, [banned.handle]: banned, [deleted.handle]: deleted, [max.handle]: max },
  });
  for (const [name, handle] of [
    ["member", member.handle],
    ["banned", banned.handle],
    ["deleted", deleted.handle],
    ["moderator", max.handle],
    ["nobody", "Nobody"],
  ] as const) {
    await openMap(page, `/mod/members?handle=${handle}`);
    const lookup = page.getByRole("region", { name: "Find a member" });
    await lookup.getByRole("heading", { name: "Find a member" }).waitFor();
    await page.waitForTimeout(300);
    await fullSheet(page);
    await lookup.scrollIntoViewIfNeeded();
    await shoot(page, `lookup-${name}`);
  }
  await openMap(page, `/mod/members?handle=${member.handle}`);
  await page.getByRole("button", { name: "Change role" }).click();
  await shoot(page, "lookup-role-dialog");
});

for (const [name, refusal] of [
  ["moderators-only", { status: 403, code: "moderators_only", message: "Only moderators can do that." }],
  ["banned-self", { status: 403, code: "banned", message: "This account has been suspended." }],
  ["failed", { status: 500, code: "server_error", message: "Something went wrong on our side." }],
] as const) {
  test(`the member lookup refused: ${name}`, async ({ page }) => {
    await fakeSession(page, MORAG);
    await fakeModeration(page, { personRefusal: refusal });
    await openMap(page, "/mod/members?handle=KeenLynchet7");
    const lookup = page.getByRole("region", { name: "Find a member" });
    await lookup.getByRole("heading", { level: 3 }).nth(1).waitFor();
    await fullSheet(page);
    await lookup.scrollIntoViewIfNeeded();
    await shoot(page, `lookup-refused-${name}`);
  });
}

test("the about page and a notice, without a contact address", async ({ page }) => {
  await openMap(page, "/about");
  const about = page.getByRole("complementary", { name: "About OpenAntiquity" });
  await about.getByRole("region", { name: "Who runs it" }).waitFor();
  await shoot(page, "about-no-contact");
  await fullSheet(page);
  await about.getByRole("region", { name: "Where the data comes from" }).scrollIntoViewIfNeeded();
  await shoot(page, "about-licence");
  await openMap(page, "/about/takedown");
  await page.getByRole("complementary", { name: "Taking something down" }).waitFor();
  await fullSheet(page);
  await page.getByRole("heading", { name: "Asking us to take something down" }).scrollIntoViewIfNeeded();
  await shoot(page, "notice-no-contact");
});

test("the about page and a notice, with a contact address", async ({ page }) => {
  await withMetaApp(page, { contact: "hello@openantiquity.example" });
  await openMap(page, "/about");
  await page.getByRole("region", { name: "Who runs it" }).waitFor();
  await shoot(page, "about-contact");
  await openMap(page, "/about/takedown");
  await fullSheet(page);
  await page.getByRole("heading", { name: "Asking us to take something down" }).scrollIntoViewIfNeeded();
  await shoot(page, "notice-contact");
});

test("the guide's ladder", async ({ page }) => {
  await openMap(page, "/guide");
  const guide = page.getByRole("complementary", { name: "Guide" });
  await fullSheet(page);
  await guide.getByRole("heading", { name: "How a finding climbs" }).scrollIntoViewIfNeeded();
  await shoot(page, "ladder-top");
  await guide.getByRole("list", { name: "The steps" }).getByRole("listitem").nth(3).scrollIntoViewIfNeeded();
  await shoot(page, "ladder-steps");
  await guide.getByRole("list", { name: "Off the ladder" }).scrollIntoViewIfNeeded();
  await shoot(page, "ladder-states");
});

test("terrain the server can't fetch", async ({ page }) => {
  await drawCompositeHere(page);
  await answerCompositeTiles(page, () => ({ status: 503, code: "elevation_credentials_missing", retryAfter: 20 }));
  await openMap(page, "/?panel=none#m=16/51.4286/-1.851/0/0&v=composite");
  await page.getByTestId("coverage-notice").waitFor();
  // Past the map's own second attempt at a failing layer, which these tiles no longer get.
  await page.waitForTimeout(6000);
  await shoot(page, "terrain-unfetchable");
  await page.locator(".fc-map__pane--main canvas").focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await page.waitForTimeout(3000);
  await shoot(page, "terrain-unfetchable-moved");
});
