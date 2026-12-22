// Video Studio (Create): the autosaved draft, the mode switch and opening a library video.
import fs from "node:fs";
import path from "node:path";
import { test, expect } from "../lib/test.mjs";

test("without a draft the status is empty, after typing it is saved", async ({ app, page, studio }) => {
  fs.rmSync(path.join(studio.app, "drafts", "current.json"), { force: true });   // like a fresh install
  await app.open();
  await app.lang("en");
  await app.tab("create");
  const st = page.locator("#c_dstat");
  await expect(st).toHaveClass(/\bnone\b/);
  await expect(st).toHaveText("");
  await page.locator("#c_prompt").fill("a lighthouse at dusk");
  await expect(st).toHaveClass(/\bsaved\b/);
  await expect(st).toHaveText("saved");
  // survives a reload: the draft comes back from the studio
  await page.reload();
  await app.open();
  await app.tab("create");
  await expect(page.locator("#c_prompt")).toHaveValue("a lighthouse at dusk");
  await page.locator("#c_prompt").fill("");
  await expect(st).toHaveClass(/\bsaved\b/);
});

test("each mode shows its own inputs", async ({ app, page }) => {
  await app.open("create");
  const mode = m => page.locator(`#c_mode button[data-mode="${m}"]`);
  await mode("i2v").click();
  await expect(page.locator("#c_blk_start")).toBeVisible();
  await expect(page.locator("#c_blk_audio")).toBeHidden();
  await mode("a2v").click();
  await expect(page.locator("#c_blk_audio")).toBeVisible();
  await expect(page.locator("#c_blk_end")).toBeVisible();
  await mode("cont").click();
  await expect(page.locator("#c_blk_cont")).toBeVisible();
  await expect(page.locator("#c_blk_start")).toBeHidden();
  await mode("t2v").click();
  await expect(page.locator("#c_blk_start")).toBeHidden();
  await expect(page.locator("#c_blk_audio")).toBeHidden();
});

test("a click in the library opens the video in the center", async ({ app, page }) => {
  await app.open("create");
  await app.lang("en");
  await page.locator("#lib .li").filter({ hasText: "clip_landscape" }).first().click();
  await expect(page.locator("#d_title")).toHaveText("clip_landscape");
  await expect(page.locator("#detail video.active")).toHaveAttribute("src", /\/out\//);
});

test("the recent videos are shown when nothing is selected", async ({ app, page }) => {
  await app.open("create");
  await app.lang("de");
  await expect(page.locator("#detail .pick-it")).toHaveCount(3);
  await expect(page.locator("#detail .pick-empty .lbl")).toHaveText(/Zuletzt erstellt/i);
});

test("an outdated window does not overwrite the newer draft when it closes", async ({ app, page, context }) => {
  await app.open("create");
  await app.lang("en");
  const st = page.locator("#c_dstat"), current = async () => (await (await page.request.get("/api/draft")).json()).data.prompt;
  await page.locator("#c_prompt").fill("first");
  await expect(st).toHaveText("saved");
  const other = await context.newPage();
  await other.goto("/");
  await expect(other.locator("#c_prompt")).toHaveValue("first");
  await other.locator("#c_prompt").fill("newer from the other window");
  await expect.poll(current).toBe("newer from the other window");
  await page.locator("#c_prompt").fill("old window");
  await expect(st).toHaveText("conflict");
  await page.reload();
  await expect(page.locator("#c_prompt")).toHaveValue("newer from the other window");
  expect(await current()).toBe("newer from the other window");
  const h = (await (await page.request.get("/api/draft/history")).json()).items;
  expect(h.some(x => x.label === "closed" && x.title === "old window")).toBe(true);
  await other.close();
  // a draft too big for a beacon survives as well
  await app.open("create");
  const big = "long prompt ".repeat(7000).trim();
  await page.locator("#c_prompt").fill(big);
  await page.reload();
  await expect.poll(async () => (await current()).length).toBe(big.length);
  await app.open("create");
  await expect(page.locator("#c_prompt")).toHaveValue(big);
  await page.locator("#c_prompt").fill("");
  await expect(st).toHaveText("saved");
});

test("the image studio sends 0 as 0", async ({ app, page }) => {
  await app.open("images");
  let sent = null;
  await page.route("**/api/images/submit", r => { sent = r.request().postDataJSON(); return r.fulfill({ json: { id: "x" } }); });
  await page.evaluate(() => {
    const set = (id, v) => { document.getElementById(id).value = v; };
    set("img_prompt", "a fox"); set("img_seed", "0"); set("img_guidance", "0"); set("img_lora1_str", "0"); set("img_lora2_str", "");
    document.getElementById("img_seed_random").checked = false;
    const b = document.getElementById("img_go"); b.disabled = false; b.click();
  });
  await expect.poll(() => sent).not.toBeNull();
  expect([sent.seed, sent.guidance, sent.lora1_strength, sent.lora2_strength]).toEqual([0, 0, 0, 1]);
});
