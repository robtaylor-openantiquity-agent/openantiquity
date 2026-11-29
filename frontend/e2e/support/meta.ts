import type { Page } from "@playwright/test";
import type { Meta } from "../../src/api/meta.js";

/** The fixture module fixture mode reads `/meta` from, as the dev server sends it. */
const META_FIXTURE_MODULE = /\/src\/test\/fixtures\/meta\.ts(?:\?.*)?$/;

/** The edits each page's fixture module is given, in the order they were asked for. */
const editsByPage = new WeakMap<Page, Array<(body: string) => string>>();

/**
 * Change fixture mode's `/meta` for one page by editing the source of the
 * fixture module as the dev server sends it, so the app is left as it is.
 * `edit` is given the module's text and returns the new text. Every edit
 * asked for on a page is applied, in order, on one route, so two helpers
 * that each change `/meta` can be used in one test.
 */
export async function patchMetaFixture(page: Page, edit: (body: string) => string): Promise<void> {
  const edits = editsByPage.get(page);
  if (edits !== undefined) {
    edits.push(edit);
    return;
  }
  const fresh = [edit];
  editsByPage.set(page, fresh);
  await page.route(META_FIXTURE_MODULE, async (route) => {
    const response = await route.fetch();
    let body = await response.text();
    for (const change of fresh) body = change(body);
    await route.fulfill({ response, body });
  });
}

/**
 * Change what fixture mode's `/meta` says about the app, such as its contact
 * address, for one page.
 */
export async function withMetaApp(page: Page, app: Partial<Meta["app"]>): Promise<void> {
  await patchMetaFixture(page, (body) => `${body}\n;Object.assign(metaFixture.app, ${JSON.stringify(app)});\n`);
}
