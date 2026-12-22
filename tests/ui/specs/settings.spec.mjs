// Settings: the cleanup rules check their values, save and come back after a reload.
// Only longer periods are saved here: a shorter one would ask before deleting files (not wanted in a test run).
import { test, expect } from "../lib/test.mjs";

test.beforeEach(async ({ app }) => {
  await app.open();
  await app.lang("en");
  await app.tab("settings");
  await app.settle();
});

const RULE = "uploads_days";                                // "Delete unused uploads after"
const row = page => page.locator(`#set_fields .set-row[data-k="${RULE}"]`), field = page => page.locator(`#set_${RULE}`);

test("an invalid value is marked and not saved", async ({ page }) => {
  page.allowConsole(/\/api\/settings\/save/);              // the studio answers 400 with the field errors
  const inp = field(page);
  const before = await inp.inputValue();
  await inp.fill("-5");
  await page.locator("#set_save").click();
  await expect(inp).toHaveClass(/\bbad\b/);
  await expect(row(page).locator(".err")).toContainText(/1.*365/);
  await page.reload();
  await page.waitForFunction(() => typeof App !== "undefined" && document.querySelector(".navi").onclick);
  await page.locator('.navi[data-tab="settings"]').click();
  await expect(field(page)).toHaveValue(before);
});

test("a longer period is saved and survives a reload, Defaults brings the default back", async ({ app, page }) => {
  const inp = () => field(page);
  const def = await inp().inputValue();
  const longer = String(+def + 6);
  await inp().fill(longer);
  await page.locator("#set_save").click();
  await expect(page.locator(".toast").last()).toContainText("Settings saved");
  await app.open("settings");
  await expect(inp()).toHaveValue(longer);
  await page.locator("#set_reset").click();
  await expect(inp()).toHaveValue(def);
  await page.locator("#set_save").click();
  await app.open("settings");
  await expect(inp()).toHaveValue(def);
});

test("the defaults button also takes back never", async ({ app, page }) => {
  await app.open("settings");
  const never = page.locator("#set_uploads_days_never"), days = page.locator("#set_uploads_days");
  await expect(days).toBeVisible();
  await never.check();
  await expect(days).toBeDisabled();
  await page.locator("#set_reset").click();
  await expect(never).not.toBeChecked();
  await expect(days).toBeEnabled();
  await expect(days).toHaveValue("14");
});
