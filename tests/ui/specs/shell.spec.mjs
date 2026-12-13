// Things that work on every tab: manual, shortcuts, tab keys, language switch.
import { test, expect, I18N } from "../lib/test.mjs";

test.beforeEach(async ({ app }) => {
  await app.open("create");
  await app.lang("en");
});

test("F1 opens the manual at the current tab, Esc closes it", async ({ app, page }) => {
  await app.tab("settings");
  await page.keyboard.press("F1");
  const m = page.locator("#m_manual");
  await expect(m).toBeVisible();
  await expect(m).toContainText("Settings & Diagnostics");
  await expect(m).toContainText("1 to 365");
  await page.keyboard.press("Escape");
  await expect(m).toBeHidden();
});

test("? opens the shortcuts, Esc closes them", async ({ page }) => {
  await page.locator("body").click({ position: { x: 600, y: 400 } });
  await page.keyboard.press("?");
  await expect(page.locator("#m_keys")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#m_keys")).toBeHidden();
});

test("Alt+1 to Alt+6 switch the tabs", async ({ page }) => {
  const tabs = ["create", "images", "media", "editor", "tester", "settings"];
  for (const [i, name] of tabs.entries()) {
    await page.keyboard.press(`Alt+${i + 1}`);
    await expect(page.locator(".navi.on")).toHaveAttribute("data-tab", name);
    await expect(page.locator(`#tab-${name}`)).toBeVisible();
  }
});

test("the language switch also renews tooltips made by scripts", async ({ app, page }) => {
  await app.tab("editor");
  const grip = page.locator(".ed-grip.rot");
  await expect(grip).toHaveAttribute("title", I18N.en["ed.rot_grip_tip"]);
  await app.lang("de");
  await expect(grip).toHaveAttribute("title", I18N.de["ed.rot_grip_tip"]);
  await expect(page.locator('.navi[data-tab="settings"]')).toContainText(I18N.de["nav.settings"]);
  await app.lang("en");
});
