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
