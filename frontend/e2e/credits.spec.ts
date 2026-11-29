import type { Locator, Page } from "@playwright/test";
import { metaFixture } from "../src/test/fixtures/meta.js";
import { BARE_MAP, openMap } from "./support/app.js";
import { expect, test } from "./support/fixtures.js";
import { serveRecordTiles } from "./support/markerTiles.js";

/**
 * Credits on the map: the short credit line of each record source drawn, in
 * the status bar, and the layers other publishers serve, each in its group,
 * drawn, and credited while it is on. Fixture mode, with every outside tile
 * service answered by a stand-in (`support/network.ts`).
 */

const AVEBURY = "#m=16/51.4286/-1.851/0/0&v=composite&o=osm:80:h,records:100:h,findings:100:h";
/** The same place with the heritage records on and the rest off. */
const AVEBURY_RECORDS = "#m=16/51.4286/-1.851/0/0&v=composite&o=osm:80:h,records:100,findings:100:h";

/** The panel, or on a phone the sheet, with this title. */
function panel(page: Page, title: string): Locator {
  return page.locator(".fc-panel").filter({ has: page.getByRole("heading", { name: title, level: 2 }) });
}

const NHLE = metaFixture.sources.find((source) => source.key === "nhle-scheduled");

test("credits a record source drawn on the map by its short credit line, not its terms in full", async ({ page }) => {
  if (!NHLE) throw new Error("the fixture has the scheduled monuments");
  // One scheduled monument, in the middle of the map.
  await serveRecordTiles(page, [
    { lon: -1.851, lat: 51.4286, properties: { id: 1, category: "designation", source: NHLE.key } },
  ]);
  await openMap(page, `${BARE_MAP}${AVEBURY_RECORDS}`);
  const credits = page.locator(".fc-status__credits-button");
  await expect(credits).toContainText(NHLE.credit);
  await expect(credits).not.toContainText("Contains Ordnance Survey data");
  await credits.click();
  const list = page.locator(".fc-status__credits-list");
  await expect(list.getByText(NHLE.credit, { exact: true })).toBeVisible();
  await expect(list.getByText(NHLE.attribution)).toHaveCount(0);
});

/** The layers other publishers serve, the group each sits in, and the stand-in that answers its tiles. */
const PUBLISHER_LAYERS = [
  { id: "ea_hillshade", group: "Terrain from LIDAR", served: "lidar" },
  { id: "nls_hillshade", group: "Terrain from LIDAR", served: "nls" },
  { id: "eox_sentinel_2016", group: "Aerial imagery", served: "satellite" },
  { id: "bgs_bedrock_625k", group: "Geology", served: "geology" },
  { id: "bgs_superficial_50k", group: "Geology", served: "geology" },
] as const;

for (const { id, group, served } of PUBLISHER_LAYERS) {
  const view = metaFixture.layers.views.find((candidate) => candidate.id === id);

  test(`draws ${id} from its group, and credits it while it is on`, async ({ page, network }) => {
    if (!view) throw new Error(`the fixture has ${id}`);
    await openMap(page, `/?panel=layers${AVEBURY}`);
    const layers = panel(page, "Layers");
    const radio = layers.getByRole("group", { name: group }).getByRole("radio", { name: view.title });
    const before = network.served[served] ?? 0;
    await radio.check();
    await expect(page.locator(".fc-map__pane--main")).toHaveAttribute("data-view", id);
    await expect.poll(() => network.served[served] ?? 0, { message: `${id} tiles asked for` }).toBeGreaterThan(before);

    // Its credit and licence under it while it is on, and in the status bar's credits.
    const credit = layers.locator(".fc-layer-credit");
    await expect(credit).toHaveCount(1);
    await expect(credit).toContainText(view.attribution);
    if (view.licence) await expect(credit.getByRole("link", { name: view.licence })).toBeVisible();
    await expect(page.locator(".fc-status__credits-button")).toContainText(view.attribution);
  });
}
