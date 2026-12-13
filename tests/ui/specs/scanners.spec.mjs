// The smoke checks are only worth something if the scans really find problems: plant one of each and expect a finding.
import { test, expect, I18N } from "../lib/test.mjs";
import { rawKeys, overflow, unlabeled, englishLeaks } from "../lib/scan.mjs";

test("every scan finds a planted problem", async ({ app, page }) => {
  await app.open("create");
  await app.lang("de");
  await page.evaluate(en => {
    const box = document.createElement("div");
    box.id = "planted";
    box.innerHTML = `<span>detail.recent</span><input placeholder="c.prompt_ph"><button></button><span>${en["detail.recent"]}</span>`;
    document.getElementById("tab-create").appendChild(box);
    const wide = document.createElement("button");
    wide.id = "planted_wide"; wide.textContent = "x";
    wide.style.cssText = "position:absolute;left:0;top:0;width:3000px";
    document.body.appendChild(wide);
  }, I18N.en);
  expect(await app.scan(rawKeys, "#planted")).toEqual(expect.arrayContaining(["detail.recent", 'placeholder="c.prompt_ph"']));
  expect(await app.scan(unlabeled, "#planted")).toHaveLength(1);
  expect((await app.scan(overflow)).join("\n")).toMatch(/planted_wide|scrolls sideways/);
  expect(await app.scan(englishLeaks, ["#planted", I18N.en, I18N.de])).toEqual([`detail.recent: ${I18N.en["detail.recent"]}`]);
  await page.evaluate(() => { document.getElementById("planted").remove(); document.getElementById("planted_wide").remove(); });
});
