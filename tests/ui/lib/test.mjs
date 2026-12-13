// The shared test fixture: every test gets a page on its worker's throwaway studio, muted before any page script runs,
// with console errors turning into test failures, plus small helpers to open tabs and switch the language.
import { test as base, expect } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { launchStudio, REPO } from "./studio.mjs";
import { seed } from "./media.mjs";

const LIB = process.env.UI_LIB === "real" ? "real" : "fixtures";

// Runs before every page script. Nothing the studio plays may reach the speakers.
function muteGuard() {
  const P = HTMLMediaElement.prototype, play = P.play;
  P.play = function () { this.muted = true; this.volume = 0; return play.call(this); };
  document.addEventListener("play", e => { e.target.muted = true; e.target.volume = 0; }, true);
  for (const name of ["AudioContext", "webkitAudioContext"]) {
    const AC = window[name];
    if (!AC) continue;
    const Muted = function (...a) { const c = new AC(...a); c.suspend().catch(() => { }); c.resume = () => Promise.resolve(); return c; };
    Muted.prototype = AC.prototype;
    window[name] = Muted;
  }
  window.__muteGuard = true;
}

// Console errors that are expected and say nothing about the UI
const ALLOWED = [
  /ComfyUI/i,                                          // offline on purpose: the test studio never starts it
  ...(LIB === "real" ? [/Failed to load resource: the server responded with a status of (404|400)/] : []),
];

export const TABS = ["create", "images", "media", "editor", "tester", "settings"];
export const I18N = {
  en: JSON.parse(fs.readFileSync(path.join(REPO, "static", "i18n", "en.json"), "utf8")),
  de: JSON.parse(fs.readFileSync(path.join(REPO, "static", "i18n", "de.json"), "utf8")),
};

export const test = base.extend({
  // one studio per worker, filled once
  studio: [async ({ }, use, info) => {
    const s = await launchStudio({ lib: LIB, tag: "w" + info.workerIndex });
    try {
      s.ids = LIB === "fixtures" ? await seed(s) : {};
      await use(s);
    } finally {
      await s.stop();
    }
  }, { scope: "worker", timeout: 90_000 }],

  baseURL: async ({ studio }, use) => use(studio.url),

  context: async ({ context }, use) => {
    await context.addInitScript(muteGuard);
    await use(context);
  },

  page: async ({ page }, use, info) => {
    const errors = [], allowed = [...ALLOWED];
    page.allowConsole = re => allowed.push(re);     // a test that provokes an error on purpose names it
    // requests still open, without the status polls that never stop (used by App.settle)
    const open = new Set(), POLL = /\/api\/status|\/state(\?|$)/;
    page.on("request", r => { if (!POLL.test(r.url())) open.add(r); });
    for (const ev of ["requestfinished", "requestfailed"]) page.on(ev, r => open.delete(r));
    page.__open = open;
    page.on("console", m => { if (m.type() === "error" && !allowed.some(r => r.test(m.text() + " " + (m.location().url || "")))) errors.push(m.text() + " @ " + (m.location().url || "")); });
    page.on("pageerror", e => errors.push("page error: " + (e.stack || e.message)));
    await use(page);
    if (errors.length) await info.attach("console errors", { body: errors.join("\n"), contentType: "text/plain" });
    expect(errors, "console errors on the page").toEqual([]);
  },

  app: async ({ page, studio }, use) => {
    await use(new App(page, studio));
  },
});

export { expect };

class App {
  constructor(page, studio) { this.page = page; this.studio = studio; }

  /** open the studio and wait until it has booted (language loaded, a tab shown) */
  async open(tab) {
    await this.page.goto("/");
    // boot() ends by wiring the navigation; ".navi.on" alone is already in the static HTML
    await this.page.waitForFunction(() => typeof App !== "undefined" && typeof I18N !== "undefined"
      && document.querySelector(".navi").onclick && document.getElementById("lang").options.length > 0 && window.__muteGuard === true);
    if (tab) await this.tab(tab);
  }

  async tab(name) {
    await this.page.locator(`.navi[data-tab="${name}"]`).click();
    await expect(this.page.locator(`#tab-${name}`)).toBeVisible();
    await expect(this.page.locator(".navi.on")).toHaveAttribute("data-tab", name);
  }

  /** switch the language through the real menu and wait until the page is translated */
  async lang(code) {
    const now = await this.page.evaluate(() => I18N.lang());
    if (now !== code) await this.page.locator("#lang").selectOption(code);
    await this.page.waitForFunction(c => I18N.lang() === c && document.documentElement.lang === c, code);
  }

  /** run one of lib/scan.mjs inside the page */
  scan(fn, arg) { return this.page.evaluate(fn, arg); }

  /** wait until no request (other than the status polls) has been open for 500 ms, then for two frames to paint */
  async settle(max = 10_000) {
    const t0 = Date.now();
    let quietSince = Date.now();
    while (Date.now() - t0 < max) {
      if (this.page.__open.size) quietSince = Date.now();
      else if (Date.now() - quietSince >= 500) break;
      await this.page.waitForTimeout(100);
    }
    await this.page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  }
}
