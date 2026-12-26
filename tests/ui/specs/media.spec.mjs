// Media Library: filters, search and menus on the seeded media (3 videos, 2 pictures, 1 song).
import { test, expect } from "../lib/test.mjs";

test.beforeEach(async ({ app }) => {
  await app.open();
  await app.lang("en");
  await app.tab("media");
  await app.settle();
});

test("type filters narrow the list", async ({ page }) => {
  const count = page.locator("#ml_count"), chip = t => page.locator(`#ml_type_chips .chip[data-t="${t}"]`);
  await expect(count).toHaveText("6");
  await chip("video").click();
  await expect(count).toHaveText("3 / 6");
  await expect(page.locator('#tab-media .imgcard[data-kind="video"]')).toHaveCount(3);
  await chip("image").click();
  await expect(count).toHaveText("2 / 6");
  await chip("audio").click();
  await expect(count).toHaveText("1 / 6");
  await chip("all").click();
  await expect(count).toHaveText("6");
});

test("a search without hits says so, clearing it brings everything back", async ({ page }) => {
  await page.locator("#ml_q").fill("zzzz-nothing-like-this");
  await expect(page.locator("#ml_count")).toHaveText("0 / 6");
  await expect(page.locator("#ml_center")).toContainText("Nothing found.");
  await page.locator("#ml_q").fill("");
  await expect(page.locator("#ml_count")).toHaveText("6");
});

test("search finds a video by its name", async ({ page }) => {
  await page.locator("#ml_q").fill("portrait");
  await expect(page.locator("#ml_count")).toHaveText("1 / 6");
  await expect(page.locator("#tab-media .imgcard")).toHaveCount(1);
});

test("the import menu and a card menu open and close with Esc", async ({ page }) => {
  const menu = page.locator(".ctx[role=menu]");
  await page.locator("#ml_import").click();
  await expect(menu).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await page.locator('#tab-media .imgcard[data-kind="video"] .ml_more').first().click();
  await expect(menu).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
});

test("deleting warns about every editor project that uses the item", async ({ page, studio }) => {
  const get = async id => (await (await page.request.get("/api/editor/project?id=" + id)).json());
  const src = await get(studio.ids.project), clip = src.clips.find(c => c.asset.type === "video");
  const other = await (await page.request.post("/api/editor/project/create", { data: { name: "Other project" } })).json();
  const kind = p => p.tracks.find(x => x.kind === "video").id;
  await page.request.post("/api/editor/project/save", { data: { project: { ...other, clips: [{ ...clip, id: "c_other", track: kind(other), link: null }] }, base_rev: other.rev } });
  expect((await get(other.id)).clips.length).toBe(1);
  const msg = page.locator("#m_conf_msg"), no = page.locator("#m_conf_no");
  try {
    await page.evaluate(id => MediaLib.openVideoDetail(id), clip.asset.id);              // the detail view
    await page.locator("#vmd_del").click();
    await expect(msg).toContainText("“Other project”");
    await expect(msg).toContainText(`“${src.name}”`);
    await no.click();
    await page.keyboard.press("Escape");
    await page.locator("#ml_bulk_toggle").click();                                      // several at once
    await page.locator("#ml_bulk_all").click();
    await page.locator("#ml_bulk_del").click();
    await expect(msg).toContainText("“Other project”");
    await no.click();
  } finally { await page.request.post("/api/editor/project/delete", { data: { id: other.id } }); }
  await page.locator("#ml_bulk_del").click();
  await expect(msg).toContainText(`“${src.name}”`);
  await expect(msg).not.toContainText("Other project");
  await no.click();
});
