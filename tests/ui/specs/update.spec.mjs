// After an update the page and the running studio may not fit: the editor then keeps its work in the browser, never sends
// it to a studio that would drop fields, and hands it over later. The status answer is faked, everything else is real.
import fs from "node:fs";
import path from "node:path";
import { test, expect, I18N } from "../lib/test.mjs";

/** answer /api/status as a studio with these fields (undefined removes one) */
async function fake(page, fields) {
  await page.unroute("**/api/status").catch(() => { });
  await page.route("**/api/status", async route => {
    const r = await route.fetch(), body = { ...(await r.json()), ...fields };
    await route.fulfill({ response: r, body: JSON.stringify(body) }).catch(() => { });      // (unrouted meanwhile)
  });
}
const clips = page => page.evaluate(() => Editor.api.proj().clips.length);
const stored = async (page, id) => (await (await page.request.get("/api/editor/project?id=" + id)).json());
const projects = async page => (await (await page.request.get("/api/editor/projects")).json()).items;
async function openProject(app, page, id) {
  await app.open(); await app.lang("en"); await app.tab("editor");
  await page.evaluate(pid => Editor.openProject(pid), id);
  await page.waitForFunction(pid => Editor.api.proj() && Editor.api.proj().id === pid, id);
}
/** the page has been open for a while */
const later = page => page.evaluate(() => { const now = performance.now.bind(performance); performance.now = () => now() + 61_000; });
const addTitle = async page => { const n = await clips(page); await page.locator("#ed_title").click(); await expect.poll(() => clips(page)).toBe(n + 1); };

let id, saves;
test.beforeEach(async ({ page, studio }) => {
  id = (await (await page.request.post(studio.url + "/api/editor/project/create", { data: { name: "Update test" } })).json()).id;
  saves = 0;
  page.on("request", r => { if (r.url().endsWith("/api/editor/project/save")) saves++; });
});
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
  for (const p of await projects(page)) if (p.name.startsWith("Update test")) await page.request.post("/api/editor/project/delete", { data: { id: p.id } });
});

for (const [name, fields] of [["a page newer than the studio", { stale: true }], ["a studio from before 0.9.4", { build: undefined, stale: undefined }]]) {
  test(`${name}: work stays in the browser and arrives after the restart`, async ({ app, page }) => {
    await fake(page, fields);
    await openProject(app, page, id);
    await expect(page.locator("#build_text")).toHaveText(I18N.en["build.restart"]);
    await addTitle(page);
    await expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.paused"]);
    await page.locator("#ed_export").click();
    await expect(page.locator(".toast.err")).toContainText(I18N.en["build.blocked"]);
    // still held: opening it again shows the kept work, not the studio's older state
    await openProject(app, page, id);
    expect(await clips(page)).toBe(1);
    expect(saves).toBe(0);
    expect((await stored(page, id)).clips.length).toBe(0);
    // the studio was restarted and the page loaded again
    await page.unroute("**/api/status");
    await openProject(app, page, id);
    await expect(page.locator("#build_bar")).toBeHidden();
    expect(await clips(page)).toBe(1);
    expect((await stored(page, id)).clips.length).toBe(1);
  });
}

test("files change while the page is open: a note, saving goes on", async ({ app, page }) => {
  await openProject(app, page, id);
  await later(page);
  await fake(page, { stale: true });
  await expect(page.locator("#build_text")).toHaveText(I18N.en["build.update"]);
  await addTitle(page);
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);
});

test("the studio restarts under an open page: reload is offered, nothing is lost", async ({ app, page }) => {
  await openProject(app, page, id);
  await fake(page, { build: "0123456789abcdef" });
  await expect(page.locator("#build_reload")).toBeVisible();
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.paused"]);
  expect(saves).toBe(0);
  await page.unroute("**/api/status");
  await page.locator("#build_reload").click();
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);
});

test("kept work meets a project changed elsewhere: both survive", async ({ app, page }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.paused"]);
  await page.request.post("/api/editor/project/rename", { data: { id, name: "Update test 2" } });
  await page.unroute("**/api/status");
  await openProject(app, page, id);
  expect(await clips(page)).toBe(0);
  const copy = (await projects(page)).find(p => p.name === "Update test (rescued)");
  expect(copy && copy.clips).toBe(1);
  expect(await page.evaluate(() => LastSave.names())).toEqual([]);
});

test("a handover that fails at first: the kept work is shown and arrives with the next change", async ({ app, page }) => {
  page.allowConsole(/\/api\/editor\/project\/save/);
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.paused"]);
  await page.unroute("**/api/status");
  let failed = 0;
  await page.route("**/api/editor/project/save", r => (failed++ ? r.continue() : r.fulfill({ status: 500, json: { error: "locked" } })));
  await openProject(app, page, id);
  expect(failed).toBeGreaterThan(0);
  expect(await clips(page)).toBe(1);
  await addTitle(page);
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(2);
});

test("no answer while opening, and the project was changed elsewhere: both survive", async ({ app, page }) => {
  page.allowConsole(/\/api\/status/);
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.paused"]);
  await page.request.post("/api/editor/project/rename", { data: { id, name: "Update test 2" } });
  await page.unroute("**/api/status");
  await page.route("**/api/status", r => r.fulfill({ status: 500, json: { error: "busy" } }));
  await openProject(app, page, id);
  expect(await clips(page)).toBe(1);
  await page.unroute("**/api/status");
  await expect.poll(async () => (await projects(page)).filter(p => p.name === "Update test (rescued)" && p.clips === 1).length).toBe(1);
  // this window goes on in the copy: undo and the next change land there, the other one stays as it is
  await expect.poll(() => page.evaluate(() => Editor.api.proj().name)).toBe("Update test (rescued)");
  await addTitle(page);
  await page.locator("#ed_undo").click();
  await addTitle(page);
  const copy = (await projects(page)).find(p => p.name === "Update test (rescued)").id;
  await expect.poll(async () => (await stored(page, copy)).clips.length).toBe(2);
  expect((await stored(page, id)).clips.length).toBe(0);
  expect(await page.evaluate(() => LastSave.names())).toEqual([]);
});

const paused = page => expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.paused"]);
const rescued = async page => (await projects(page)).filter(p => p.name === "Update test (rescued)");

test("two windows work on the same project while saving is paused: both survive", async ({ app, page, context }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  const other = await context.newPage();
  await fake(other, { stale: true });
  await other.goto(page.url());
  await other.waitForFunction(pid => typeof Editor !== "undefined" && Editor.api.proj() && Editor.api.proj().id === pid, id);
  await other.locator('.navi[data-tab="editor"]').click();
  await addTitle(page); await paused(page);
  await addTitle(other); await addTitle(other); await paused(other);
  await other.close();
  await page.unroute("**/api/status");
  await openProject(app, page, id);
  await expect.poll(async () => (await rescued(page)).length).toBe(1);
  const n = [(await stored(page, id)).clips.length, (await rescued(page))[0].clips].sort();
  expect(n).toEqual([1, 2]);
  expect(await page.evaluate(() => LastSave.names())).toEqual([]);
});

test("a window keeps newer work while another one hands over the older: the newer one is not dropped", async ({ app, page, context }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page); await paused(page);
  const other = await context.newPage();
  let sent = 0;
  await other.route("**/api/editor/project/save", async r => {
    if (!sent++) {                                        // the older save is on its way: the first window goes on working
      await addTitle(page);
      await expect.poll(() => page.evaluate(() => LastSave.names().map(n => LastSave.peek(n).project.clips.length))).toEqual([2]);
    }
    await r.continue();
  });
  await other.goto(page.url());
  await other.waitForFunction(pid => typeof Editor !== "undefined" && Editor.api.proj(), id);
  const safe = async () => [...(await projects(page)).map(p => p.clips), ...await page.evaluate(() => LastSave.names().map(n => LastSave.peek(n).project.clips.length))];
  await app.settle();
  expect(sent).toBeGreaterThan(0);
  expect(await safe()).toContain(2);
  await other.close();
});

test("away and back while saving is paused: the next change stays kept as well", async ({ app, page }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  const second = (await (await page.request.post("/api/editor/project/create", { data: { name: "Update test B" } })).json()).id;
  await addTitle(page); await paused(page);
  await page.evaluate(pid => Editor.openProject(pid), second);
  await page.evaluate(pid => Editor.openProject(pid), id);
  await addTitle(page); await paused(page);
  expect(await page.evaluate(pid => LastSave.names(pid).map(n => LastSave.peek(n).project.clips.length), id)).toEqual([2]);
});

test("two windows open the project at the same moment: the kept work arrives once", async ({ app, page, context }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page); await paused(page);
  await page.unroute("**/api/status");
  const other = await context.newPage();
  await Promise.all([page.reload(), other.goto(page.url())]);
  for (const p of [page, other]) await p.waitForFunction(pid => typeof Editor !== "undefined" && Editor.api.proj() && Editor.api.proj().id === pid, id);
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);
  await app.settle();
  expect(await rescued(page)).toEqual([]);
});

test("the browser has no room: the page says so, and saves into a copy once the studio runs again", async ({ app, page }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await page.evaluate(() => { const set = Storage.prototype.setItem; Storage.prototype.setItem = function (k, v) { if (k.startsWith("rescue_")) throw new DOMException("full", "QuotaExceededError"); return set.call(this, k, v); }; });
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["build.unsaved"]);
  await expect(page.locator(".toast.err").last()).toHaveText(I18N.en["build.full"]);
  await fake(page, { build: "0123456789abcdef", stale: false });
  await expect.poll(async () => (await rescued(page)).map(p => p.clips)).toEqual([1]);
  await addTitle(page); await addTitle(page);
  await expect.poll(async () => (await rescued(page)).map(p => p.clips)).toEqual([3]);
  expect((await stored(page, id)).clips.length).toBe(0);
});

test("the project was deleted meanwhile: the kept work comes back as a copy", async ({ app, page }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page); await paused(page);
  await page.request.post("/api/editor/project/delete", { data: { id } });
  await page.unroute("**/api/status");
  await app.open();
  await expect.poll(async () => (await rescued(page)).map(p => p.clips)).toEqual([1]);
  expect(await page.evaluate(() => LastSave.names())).toEqual([]);
});

test("deleting a project also drops its kept work", async ({ app, page }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page); await paused(page);
  await page.evaluate(() => { document.getElementById("ed_more").click(); });
  await page.getByText(I18N.en["ed.delete"], { exact: false }).last().click();
  await page.locator("#m_conf_yes").click();
  await expect.poll(async () => (await projects(page)).some(p => p.id === id)).toBe(false);
  await page.unroute("**/api/status");
  await app.open(); await app.settle();
  expect(await rescued(page)).toEqual([]);
});

test("the studio is gone and the page is closed: the last change is there afterwards", async ({ app, page }) => {
  page.allowConsole(/project\/save|\/api\/draft|\/api\/status|ERR_/);
  await openProject(app, page, id);
  // a beacon reports success although nobody receives it
  await page.route(/project\/save|\/api\/draft$/, r => (r.request().method() === "POST" ? r.abort() : r.continue()));
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["draft.error"]);
  await app.tab("create");
  await page.locator("#c_prompt").fill("kept draft");
  await expect(page.locator("#c_dstat")).toHaveText(I18N.en["draft.error"]);
  await page.reload();
  await page.unroute(/project\/save|\/api\/draft$/);
  await openProject(app, page, id);
  expect((await stored(page, id)).clips.length).toBe(1);
  await expect(page.locator("#c_prompt")).toHaveValue("kept draft");
  expect(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith("rescue_")))).toEqual([]);
});

/** the studio dies in this moment: nothing arrives, and the page has not noticed yet */
const lost = page => page.evaluate(() => { navigator.sendBeacon = () => true; });
/** change the project (and the draft) and close before the autosave has started */
const editAndClose = page => page.evaluate(() => {
  Editor.api.commit(p => { p.markers = [{ t: 7, label: "last" }]; return true; });
  const c = document.getElementById("c_prompt"); c.value = "last words"; c.dispatchEvent(new Event("input", { bubbles: true }));
  location.reload();
});
const kept = page => page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith("rescue_")));

test("the studio dies and the page is closed in the same moment: nothing is lost", async ({ app, page }) => {
  await openProject(app, page, id);
  await lost(page);
  await Promise.all([page.waitForNavigation(), editAndClose(page)]);
  await openProject(app, page, id);
  await expect.poll(async () => (await stored(page, id)).markers.map(m => m.label)).toEqual(["last"]);
  await expect.poll(async () => (await page.request.get("/api/draft").then(r => r.json())).data.prompt).toBe("last words");
  await expect.poll(() => kept(page)).toEqual([]);
  expect(await rescued(page)).toEqual([]);
});

test("the last save arrived and another window went on: it is not put back, and no copy appears", async ({ app, page }) => {
  await openProject(app, page, id);
  // what the closed window left: sent and kept, the same save
  const p = await stored(page, id), body = { project: { ...p, markers: [{ t: 7, label: "last" }] }, base_rev: p.rev, by: ["closedwin", 3] };
  await page.request.post("/api/editor/project/save", { data: body });
  const q = await stored(page, id);
  await page.request.post("/api/editor/project/save", { data: { project: { ...q, markers: [{ t: 9, label: "newer" }] }, base_rev: q.rev, by: ["other", 1] } });
  await page.evaluate(([n, b]) => localStorage.setItem("rescue_" + n + "~closedwin", JSON.stringify({ ...b, t: 1 })), [id, body]);
  await openProject(app, page, id);
  await expect.poll(() => kept(page)).toEqual([]);
  expect((await stored(page, id)).markers.map(m => m.label)).toEqual(["newer"]);
  expect(await rescued(page)).toEqual([]);
});

test("closed while a save is still on its way: saved once, no copy", async ({ app, page }) => {
  await openProject(app, page, id);
  await page.route("**/api/editor/project/save", async r => { const x = await r.fetch(); await new Promise(f => setTimeout(f, 1500)); await r.fulfill({ response: x }).catch(() => { }); });
  await addTitle(page);
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);      // written, the page does not know yet
  await page.reload();
  await page.unroute("**/api/editor/project/save");
  await openProject(app, page, id);
  await app.settle();
  expect((await stored(page, id)).clips.length).toBe(1);
  expect(await rescued(page)).toEqual([]);
});

for (const how of ["fails", "is on its way"]) test("a window closes while its draft save " + how + ", another one saves: nothing is lost", async ({ app, page, context }) => {
  page.allowConsole(/\/api\/draft|ERR_/);
  await app.open();
  const a = await context.newPage();
  await a.goto(page.url());
  await a.waitForFunction(() => document.querySelector(".navi").onclick);
  await a.locator('.navi[data-tab="create"]').click();
  let hit = false;
  await a.route(/\/api\/draft$/, async r => {
    if (r.request().method() !== "POST") return r.continue();
    hit = true;
    if (how === "fails") return r.abort();
    await new Promise(f => setTimeout(f, 20000)); await r.abort().catch(() => { });
  });
  await a.locator("#c_prompt").fill("work of window A");
  await expect.poll(() => hit).toBe(true);
  if (how === "fails") await expect(a.locator("#c_dstat")).toHaveText(I18N.en["draft.error"]);
  await a.close({ runBeforeUnload: true });
  await expect.poll(() => a.isClosed()).toBe(true);
  await app.tab("create");
  await page.locator("#c_prompt").fill("work of window B");
  // saved, or the studio asks because the save of A arrived after all (closing a window can let a held request through)
  await expect.poll(async () => await page.locator("#c_stale").isVisible() || (await page.request.get("/api/draft").then(r => r.json())).data.prompt === "work of window B").toBe(true);
  await app.settle();
  await page.reload();
  await expect.poll(async () => {
    const cur = await page.request.get("/api/draft").then(r => r.text()), hist = await page.request.get("/api/draft/history").then(r => r.text());
    return (cur + hist).includes("work of window A") && (cur + hist).includes("work of window B");
  }).toBe(true);
  await expect.poll(() => page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith("rescue_")))).toEqual([]);
});

test("deleting a project fails: its unsaved work is not given up", async ({ app, page }) => {
  page.allowConsole(/project\/(save|delete)|ERR_/);
  await openProject(app, page, id);
  await page.route(/project\/(save|delete)$/, r => r.abort());
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText(I18N.en["draft.error"]);
  await page.evaluate(() => { document.getElementById("ed_more").click(); });
  await page.getByText(I18N.en["ed.delete"], { exact: false }).last().click();
  await expect(page.locator(".toast.err")).toHaveCount(0, { timeout: 15_000 });
  await page.locator("#m_conf_yes").click();
  await expect(page.locator(".toast.err").last()).toBeVisible();
  await page.reload();
  await page.unroute(/project\/(save|delete)$/);
  await openProject(app, page, id);
  expect((await stored(page, id)).clips.length).toBe(1);
});

test("two windows open at the same moment after the project was deleted: one copy", async ({ app, page, context }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await addTitle(page); await paused(page);
  await page.request.post("/api/editor/project/delete", { data: { id } });
  await page.unroute("**/api/status");
  const other = await context.newPage();
  await Promise.all([page.reload(), other.goto(page.url())]);
  await expect.poll(async () => (await rescued(page)).length).toBe(1);
  await other.waitForTimeout(2500);
  expect((await rescued(page)).length).toBe(1);
});

test("damaged or foreign entries in the browser do not stop the editor", async ({ app, page }) => {
  await app.open();
  await page.evaluate(pid => { localStorage.setItem("rescue_" + pid, "{broken"); localStorage.setItem("rescue_" + pid + "~abc", "null"); localStorage.setItem("rescue_" + pid + "~abd", '{"project":7}'); }, id);
  await openProject(app, page, id);
  await addTitle(page);
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);
});

test("work kept by 0.9.3 (one entry per project) is handed over too", async ({ app, page }) => {
  const p = await stored(page, id);
  await app.open();
  await page.evaluate(([pid, body]) => localStorage.setItem("rescue_" + pid, JSON.stringify(body)), [id, { project: { ...p, markers: [{ t: 5, label: "old" }] }, base_rev: p.rev, by: ["w", 1] }]);
  await openProject(app, page, id);
  expect((await stored(page, id)).markers.length).toBe(1);
  expect(await page.evaluate(() => LastSave.names())).toEqual([]);
});

test("loaded in the middle of an update: saving pauses, and resumes after a reload when the files are back", async ({ app, page }) => {
  await openProject(app, page, id);
  await fake(page, { stale: true });
  await expect(page.locator("#build_text")).toHaveText(I18N.en["build.restart"]);
  await addTitle(page); await paused(page);
  await page.unroute("**/api/status");
  await expect(page.locator("#build_reload")).toBeVisible();
  await page.locator("#build_reload").click();
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);
});

test("a finished video waits for its place while saving is paused", async ({ app, page, studio }) => {
  const vid = await page.request.get("/api/library").then(r => r.json()).then(r => r.items[0].id);
  await fake(page, { stale: true });
  await app.open();
  const slot = { pid: id, from: 0, to: null, F: 24, mode: "t2v", ids: [vid], t: Date.now() };
  await page.evaluate(s => localStorage.setItem("vs_a2v_pending", JSON.stringify([s])), slot);
  await page.waitForTimeout(6000);                                      // three tries used to be enough to give up
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("vs_a2v_pending")).length)).toBe(1);
  await page.unroute("**/api/status");
  await app.open();
  await expect.poll(async () => (await stored(page, id)).clips.length, { timeout: 15_000 }).toBeGreaterThan(0);
});

test("a damaged project is named in the list and heals from the page that has it open", async ({ app, page, context, studio }) => {
  const file = path.join(studio.app, "editor_projects", id + ".json"), whole = fs.readFileSync(file, "utf8");
  await openProject(app, page, id);                                     // it is the last project opened
  fs.writeFileSync(file, whole.slice(0, whole.length / 2));
  const other = await context.newPage();                                // a second window starts now
  await other.goto(studio.url);
  await other.waitForFunction(pid => Editor.api.proj() && Editor.api.proj().id !== pid, id);
  await expect(other.locator(".toast.err", { hasText: "you opened last" })).toBeVisible();
  await expect(other.locator(`#ed_proj option[value="${id}"]`)).toHaveText("Update test (not readable)");
  await other.close();
  await addTitle(page);
  await expect(page.locator("#ed_saved")).toHaveText("saved");
  expect((await stored(page, id)).clips.length).toBe(1);
  expect(fs.readdirSync(path.dirname(file)).filter(n => n.startsWith(id + ".json.damaged-")).length).toBe(1);
});

test("a project of a newer version is named, not opened, and stays untouched", async ({ app, page, studio }) => {
  const file = path.join(studio.app, "editor_projects", id + ".json");
  const raw = JSON.stringify({ ...JSON.parse(fs.readFileSync(file, "utf8")), schema: 99, future: { x: 1 } });
  await openProject(app, page, id);                                     // it is the last project opened
  fs.writeFileSync(file, raw);
  page.allowConsole(/\/api\/editor\/project/);
  await app.open("editor");
  await page.waitForFunction(pid => Editor.api.proj() && Editor.api.proj().id !== pid, id);
  const now = await page.evaluate(() => Editor.api.proj().id);
  await page.locator("#ed_proj").selectOption(id);
  await expect(page.locator(".toast.err").last()).toContainText(I18N.en["err.ed_project_newer"]);
  await expect(page.locator("#ed_proj")).toHaveValue(now);
  await app.settle();
  expect(fs.readFileSync(file, "utf8")).toBe(raw);
});

test("a newer studio unpacked too deep is named; more urgent notes go first; hiding lasts until another one appears", async ({ app, page }) => {
  const text = (name, v) => I18N.en["build.nested"].replace("{v}", v).replace("{name}", name), bar = page.locator("#build_bar");
  await fake(page, { nested: { name: "<b>x</b>", version: "9.9.9" } });
  await openProject(app, page, id);
  await expect(page.locator("#build_text")).toHaveText(text("<b>x</b>", "9.9.9"));
  await addTitle(page);                                                 // only a note: saving goes on
  await expect.poll(async () => (await stored(page, id)).clips.length).toBe(1);
  await later(page);
  await fake(page, { stale: true, nested: { name: "<b>x</b>", version: "9.9.9" } });
  await expect(page.locator("#build_text")).toHaveText(I18N.en["build.update"]);
  await expect(page.locator("#build_hide")).toBeHidden();
  await fake(page, { nested: { name: "<b>x</b>", version: "9.9.9" } });
  await page.locator("#build_hide").click();
  await expect(bar).toBeHidden();
  await app.open();
  await app.settle();
  await expect(bar).toBeHidden();
  await fake(page, { nested: { name: "new", version: "9.9.10" } });
  await expect(page.locator("#build_text")).toHaveText(text("new", "9.9.10"));
  await fake(page, { nested: null });
  await expect(bar).toBeHidden();
});

test("the layout keeps the toolbar and the timeline in view under the bar", async ({ app, page }) => {
  await fake(page, { stale: true });
  await openProject(app, page, id);
  await expect(page.locator("#ed_export")).toBeInViewport();
  const over = await page.evaluate(() => document.querySelector(".shell").getBoundingClientRect().bottom - innerHeight);
  expect(over).toBeLessThanOrEqual(1);
});

test("a new version shows at the version number, its notes as plain text", async ({ app, page }) => {
  await fake(page, { update: "9.9.9" });
  await page.route("**/api/update", r => r.fulfill({ json: { version: "9.9.9", notes: "<img src=x onerror=alert(1)> new", git: true, enabled: true, allowed: true, ok: true, checked: 1 } }));
  await app.open(); await app.lang("en");
  await page.locator("#app_ver").click();
  await expect(page.locator("#upd_notes")).toHaveText("<img src=x onerror=alert(1)> new");
  await expect(page.locator("#upd_steps")).toContainText("git pull");
});
