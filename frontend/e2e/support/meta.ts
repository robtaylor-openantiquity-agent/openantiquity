import type { Page } from "@playwright/test";
import type { Meta } from "../../src/api/meta.js";

/**
 * Change what fixture mode's `/meta` says about the app, such as its contact
 * address, for one page. Fixture mode reads `/meta` from the fixture module,
 * so the module is changed as the dev server sends it, and the app is left
 * as it is.
 */
export async function withMetaApp(page: Page, app: Partial<Meta["app"]>): Promise<void> {
  await page.route(/\/src\/test\/fixtures\/meta\.ts(?:\?.*)?$/, async (route) => {
    const response = await route.fetch();
    const patch = `\n;Object.assign(metaFixture.app, ${JSON.stringify(app)});\n`;
    await route.fulfill({ response, body: `${await response.text()}${patch}` });
  });
}
