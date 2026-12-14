// Editor: the seeded project (video with sound, a picture, the song) loads, undo / redo work through the toolbar,
// the toolbars stay inside the window, and an export runs through with ffmpeg.
import fs from "node:fs";
import path from "node:path";
import { test, expect } from "../lib/test.mjs";

const clipCount = page => page.evaluate(() => Editor.api.proj().clips.length);

test.beforeEach(async ({ app, page, studio }) => {
  await app.open();
  await app.lang("en");
  await app.tab("editor");
  await page.locator("#ed_proj").selectOption(studio.ids.project);
  await page.waitForFunction(id => Editor.api.proj() && Editor.api.proj().id === id, studio.ids.project);
  await app.settle();
});

test("the project loads with its clips", async ({ page }) => {
  // video + its linked sound + picture + song
  expect(await clipCount(page)).toBe(4);
  await expect(page.locator("#ed_tc_total")).not.toHaveText("00:00:00:00");
});

test("a title can be added, undone and redone", async ({ page }) => {
  const n = await clipCount(page);
  await page.locator("#ed_title").click();
  await expect.poll(() => clipCount(page)).toBe(n + 1);
  await page.locator("#ed_undo").click();
  await expect.poll(() => clipCount(page)).toBe(n);
  await page.locator("#ed_redo").click();
  await expect.poll(() => clipCount(page)).toBe(n + 1);
  await page.locator("#ed_undo").click();
  await expect.poll(() => clipCount(page)).toBe(n);
});

for (const width of [1024, 1280]) {
  test(`at ${width} px the toolbars fit and Export stays reachable`, async ({ app, page }) => {
    await page.setViewportSize({ width, height: 768 });
    await app.settle();
    const bars = await page.evaluate(() => [...document.querySelectorAll("#tab-editor .ed-top, #tab-editor .ed-tlbar")]
      .map(b => ({ fits: b.scrollWidth <= b.clientWidth + 1, compact: b.classList.contains("compact") })));
    expect(bars.every(b => b.fits), JSON.stringify(bars)).toBe(true);
    await expect(page.locator("#ed_export")).toBeInViewport();
    await expect(page.locator("#ed_zin")).toBeInViewport();
  });
}

test("the export runs through and lands in the library", async ({ app, page }) => {
  test.setTimeout(90_000);
  const ids = () => page.evaluate(() => App.getLib().map(i => i.id));
  const known = new Set(await ids());
  const before = await page.evaluate(() => App.getLib().filter(i => i.mode === "edit").length);
  await page.locator("#ed_export").click();
  await expect(page.locator("#ed_exp .tag.ok")).toBeVisible({ timeout: 60_000 });
  await expect.poll(() => page.evaluate(() => App.getLib().filter(i => i.mode === "edit").length), { timeout: 10_000 }).toBe(before + 1);
  // the worker's studio is shared with other spec files: leave the library as seeded (the media tests count it)
  const added = (await ids()).filter(id => !known.has(id));
  const resp = await page.request.post("/api/library/delete", { data: { ids: added } });
  expect(resp.ok()).toBe(true);
});

test("an export with a missing song names the file", async ({ page, studio }) => {
  page.allowConsole(/\/api\/audio\/peaks/);                // the waveform of the moved song cannot load either
  const dir = path.join(studio.app, "audio_lib");
  const file = fs.readdirSync(dir).find(f => f.endsWith(".wav"));
  const away = path.join(dir, file + ".away");
  fs.renameSync(path.join(dir, file), away);
  try {
    await page.locator("#ed_export").click();
    await expect(page.locator("#ed_exp .ed-err")).toContainText(file, { timeout: 30_000 });
  } finally {
    fs.renameSync(away, path.join(dir, file));
    const x = page.locator("#ed_exp_dismiss");
    if (await x.count()) await x.click();
  }
});
