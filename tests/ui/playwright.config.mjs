// Browser tests for Reat's Video Studio. Run from this folder:  npm run ui   (see README.md)
// Every worker starts its own throwaway studio (lib/studio.mjs): the language and the layout are stored by the studio,
// so two tests switching languages on one shared studio would disturb each other.
import { defineConfig } from "@playwright/test";

// Edge is on every Windows PC; elsewhere Playwright's own Chromium (npx playwright install chromium)
const browser = process.env.UI_BROWSER === "chromium" || process.platform !== "win32" ? {} : { channel: "msedge" };
const at = (width, height) => ({ viewport: { width, height } });
// UI_LIB=real: a copy of the real library lists (800+ entries, no media files). The flows expect the fixed test media,
// so only the smoke checks run in that mode.
const real = process.env.UI_LIB === "real";

export default defineConfig({
  testDir: "./specs",
  globalSetup: "./global-setup.mjs",
  globalTeardown: "./global-teardown.mjs",
  timeout: 45_000,
  expect: { timeout: 8_000 },
  fullyParallel: false,
  workers: process.env.UI_WORKERS ? +process.env.UI_WORKERS : 4,
  retries: 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    ...browser,
    headless: true,
    launchOptions: { args: ["--mute-audio"] },               // second line of defence next to the page's mute guard
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    actionTimeout: 8_000,
  },
  projects: [
    { name: "smoke-1024", testMatch: /smoke\.spec\.mjs/, use: at(1024, 768) },
    { name: "smoke-1280", testMatch: /smoke\.spec\.mjs/, use: at(1280, 720) },
    { name: "smoke-1440", testMatch: /smoke\.spec\.mjs/, use: at(1440, 900) },
    ...(real ? [] : [{ name: "flows", testIgnore: /smoke\.spec\.mjs/, use: at(1440, 900) }]),
  ],
});
