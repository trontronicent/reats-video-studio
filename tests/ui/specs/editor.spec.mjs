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

test("the grid editor keeps an analysis with its song and the waveform on reopening", async ({ app, page, studio }) => {
  const clip = await page.evaluate(id => Editor.api.proj().clips.find(c => c.asset.id === id).id, studio.ids.song);
  const grid = await page.evaluate(() => EdGrid.legacy(77, 0));
  let release, asked;
  const held = new Promise(r => { release = r; }), called = new Promise(r => { asked = r; });
  let first = true;
  await page.route("**/api/grid/analyze", async route => {
    if (first) { first = false; asked(); await held; }
    await route.fulfill({ json: { grid } });
  });
  await page.evaluate(id => EdGridView.open(id), clip);
  if (first) await page.locator("#gv_all").click();       // a song without a grid is analysed on opening
  await called;
  await page.locator("#gv_src").selectOption("free");
  const free = await page.locator("#gv_bpm").inputValue();
  expect(free).not.toMatch(/^77/);
  release();
  await expect.poll(() => page.evaluate(id => (AudioLib.getLib().find(x => x.id === id).grid || {}).beats?.length || 0, studio.ids.song)
    .then(n => n === (grid.beats || []).length)).toBe(true);
  await app.settle();
  expect(await page.locator("#gv_bpm").inputValue()).toBe(free);

  // same song closed and opened again: the picture (with waveform and onsets) is the same as before
  const shot = () => page.evaluate(() => document.getElementById("gv_canvas").toDataURL());
  const load = Promise.all(["/api/grid/onset", "/api/audio/peaks"].map(u => page.waitForResponse(r => r.url().includes(u))));
  await page.locator("#gv_src").selectOption(clip);
  await load;
  await app.settle();
  const one = await shot();
  await page.evaluate(id => { EdGridView.close(); EdGridView.open(id); }, clip);
  await app.settle();
  expect(await shot()).toBe(one);
});

test("a locked track cannot be removed", async ({ page }) => {
  const r = await page.evaluate(async () => {
    const p = Editor.api.proj(), id = p.tracks.find(t => t.kind === "audio").id, n = p.clips.length;
    Editor.api.commit(q => !!EdModel.addTrack(q, "audio"));
    Editor.api.commit(q => { EdModel.trackOf(q, id).lock = true; return true; });
    await Editor.api.removeTrack(id);
    const kept = !!EdModel.trackOf(Editor.api.proj(), id) && Editor.api.proj().clips.length === n;
    document.getElementById("ed_undo").click(); document.getElementById("ed_undo").click();
    return kept;
  });
  expect(r).toBe(true);
});

const mark = (page, label) => page.evaluate(l => Editor.api.commit(p => { p.markers = [{ t: 5, label: l }]; return true; }), label);
const stored = async (page, id) => (await (await page.request.get("/api/editor/project?id=" + id)).json()).markers.map(m => m.label).join();

test("a failed save is tried again by itself", async ({ page, studio }) => {
  page.allowConsole(/project\/save/);
  let down = true;
  await page.route("**/api/editor/project/save", r => (down ? r.fulfill({ status: 500, json: { error: "disk full" } }) : r.continue()));
  await mark(page, "retry");
  await expect(page.locator("#ed_saved")).toHaveText("not saved");
  down = false;
  await expect(page.locator("#ed_saved")).toHaveText("saved", { timeout: 12_000 });
  expect(await stored(page, studio.ids.project)).toBe("retry");
});

/** counts export requests without rendering anything */
async function countExports(page) {
  const calls = [];
  await page.route("**/api/editor/export", r => { calls.push(r.request().postDataJSON()); return r.fulfill({ json: { id: "none" } }); });
  return calls;
}
const NOT_DONE = "the studio does not have the version you edited here";

test("no export of an older version when saving fails, and it works again afterwards", async ({ page, studio }) => {
  page.allowConsole(/project\/save/);
  const calls = await countExports(page), before = (await (await page.request.get("/api/editor/projects")).json()).items.length;
  let down = true;
  await page.route("**/api/editor/project/save", r => (down ? r.fulfill({ status: 500, json: { error: "disk full" } }) : r.continue()));
  await mark(page, "unsaved");
  await page.locator("#ed_export").click();
  await expect(page.locator(".toast.err", { hasText: NOT_DONE })).toBeVisible();
  await page.locator("#ed_export").click();                                             // a second click says so too
  await expect(page.locator(".toast.err", { hasText: NOT_DONE })).toHaveCount(2);
  await page.evaluate(() => Editor.api.duplicateProject());                                                // a copy would be the older version as well
  await expect(page.locator(".toast.err", { hasText: NOT_DONE })).toHaveCount(3);
  expect((await (await page.request.get("/api/editor/projects")).json()).items.length).toBe(before);
  expect(calls.length).toBe(0);
  down = false;
  await page.locator("#ed_export").click();
  await expect.poll(() => calls.length).toBe(1);
  expect(await stored(page, studio.ids.project)).toBe("unsaved");
});

test("no export when another window changed the project meanwhile", async ({ page, studio }) => {
  const calls = await countExports(page), id = studio.ids.project;
  await mark(page, "mine first");
  await expect.poll(() => stored(page, id)).toBe("mine first");
  await expect(page.locator("#ed_saved")).toHaveText("saved");
  const p = await (await page.request.get("/api/editor/project?id=" + id)).json();
  p.markers = [{ t: 5, label: "other window" }];
  await page.request.post("/api/editor/project/save", { data: { project: p, base_rev: p.rev } });
  await mark(page, "mine second");
  await page.locator("#ed_export").click();
  await expect(page.locator(".toast.err", { hasText: NOT_DONE })).toBeVisible();
  expect(calls.length).toBe(0);
  await page.locator("#ed_export").click();                                             // the loaded version was seen: now it goes
  await expect.poll(() => calls.length).toBe(1);
});

test("an edit made while the export saves is part of it", async ({ page, studio }) => {
  const calls = await countExports(page);
  let first = true;
  await page.route("**/api/editor/project/save", async r => {
    if (first) { first = false; await page.evaluate(() => { Editor.api.commit(p => { p.markers = [{ t: 5, label: "late" }]; return true; }); }); }
    await r.continue();
  });
  await mark(page, "early");
  await page.locator("#ed_export").click();
  await expect.poll(() => calls.length).toBe(1);
  expect(await stored(page, studio.ids.project)).toBe("late");
});

test("closing the page keeps the last change, also when it is too big for a beacon", async ({ app, page, studio }) => {
  const id = studio.ids.project;
  await mark(page, "small");                                  // reloaded before the autosave's 600 ms
  await page.reload();
  await expect.poll(() => stored(page, id)).toBe("small");
  await app.open("editor");
  await page.waitForFunction(p => Editor.api.proj() && Editor.api.proj().id === p, id);
  await page.evaluate(() => Editor.api.commit(p => { p.markers = Array.from({ length: 450 }, (_, i) => ({ t: i, label: "big " + "ä".repeat(35) })); p.big = "x".repeat(70000); return true; }));
  await page.reload();
  await app.open("editor");
  await page.waitForFunction(p => Editor.api.proj() && Editor.api.proj().id === p, id);
  expect((await stored(page, id)).split(",").length).toBe(450);
  expect(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith("rescue_")))).toEqual([]);
  await mark(page, "end");
  await expect.poll(() => stored(page, id)).toBe("end");
});

test("a locked track stays untouched, a change of fps still reaches it", async ({ page }) => {
  const r = await page.evaluate(() => {
    const api = Editor.api, song = () => api.proj().clips.find(c => c.asset.type === "audio"), id = song().id, tid = song().track;
    const flip = () => api.commit(q => { const tr = EdModel.trackOf(q, tid); tr.lock = !tr.lock; return true; });
    const fade = () => api.commit(q => { EdModel.clipOf(q, id).fade_in = 7; return true; });
    const before = JSON.stringify(song());
    flip();
    const undo = document.getElementById("ed_undo"), out = {};
    out.refused = !fade() && JSON.stringify(song()) === before;
    api.setSel([id]);
    const fps = api.proj().settings.fps, end = EdModel.end(song());
    api.setFps(fps * 2);
    out.fps = EdModel.end(song()) === end * 2;
    undo.click();
    flip();
    out.allowed = !!fade() && song().fade_in === 7;
    undo.click(); undo.click(); undo.click();
    out.back = JSON.stringify(song()) === before;
    return out;
  });
  expect(r).toEqual({ refused: true, fps: true, allowed: true, back: true });
});
