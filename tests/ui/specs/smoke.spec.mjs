// Every tab, in English and German, at the width of the project (1024 / 1280 / 1440 px): it opens, shows no raw
// translation keys, does not scroll sideways, leaves no English text on the German page and labels its icon buttons.
import { test, expect, TABS, I18N } from "../lib/test.mjs";
import { rawKeys, overflow, unlabeled, englishLeaks } from "../lib/scan.mjs";

for (const lang of ["en", "de"]) {
  for (const tab of TABS) {
    test(`${tab} (${lang})`, async ({ app, page }) => {
      await app.open();
      await app.lang(lang);
      await app.tab(tab);
      // the tab's own data has arrived (libraries, project, settings) before the scans run
      await app.settle();
      const root = `#tab-${tab}`;
      expect(await app.scan(rawKeys, root), "raw translation keys in the tab").toEqual([]);
      expect(await app.scan(rawKeys, "header"), "raw translation keys in the header").toEqual([]);
      expect(await app.scan(rawKeys, "aside"), "raw translation keys in the sidebar").toEqual([]);
      expect(await app.scan(overflow), "content outside the window").toEqual([]);
      expect(await app.scan(unlabeled, root), "icon buttons without a tooltip").toEqual([]);
      if (lang === "de") expect(await app.scan(englishLeaks, [root, I18N.en, I18N.de]), "English text on the German page").toEqual([]);
    });
  }
}

test("the mute guard silences media before anything can play", async ({ app, page }) => {
  await app.open("create");
  const muted = await page.evaluate(async () => {
    // a short WAV made right here (a quiet tone), asked to play at full volume; independent of the library
    const rate = 8000, n = rate / 2, buf = new DataView(new ArrayBuffer(44 + n * 2));
    const str = (o, s) => [...s].forEach((c, i) => buf.setUint8(o + i, c.charCodeAt(0)));
    str(0, "RIFF"); buf.setUint32(4, 36 + n * 2, true); str(8, "WAVEfmt "); buf.setUint32(16, 16, true);
    buf.setUint16(20, 1, true); buf.setUint16(22, 1, true); buf.setUint32(24, rate, true); buf.setUint32(28, rate * 2, true);
    buf.setUint16(32, 2, true); buf.setUint16(34, 16, true); str(36, "data"); buf.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) buf.setInt16(44 + i * 2, Math.round(800 * Math.sin(i / 8)), true);
    const v = document.createElement("audio");
    v.src = URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
    v.volume = 1; v.muted = false;
    document.body.appendChild(v);
    await v.play();
    const r = { muted: v.muted, volume: v.volume };
    v.pause();
    v.remove();
    const ac = new AudioContext();
    r.ctx = ac.state;
    await ac.resume();
    r.ctxAfterResume = ac.state;
    return r;
  });
  expect(muted).toEqual({ muted: true, volume: 0, ctx: "suspended", ctxAfterResume: "suspended" });
});
