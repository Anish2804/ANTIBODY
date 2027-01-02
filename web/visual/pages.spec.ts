import { expect, test } from "@playwright/test";

const PAGES = ["overview", "live", "language", "models", "history", "use", "status", "incident", "cause", "repair", "release", "method"];

for (const name of PAGES) {
  for (const [size, width] of [["phone", 375], ["desktop", 1440]] as const) {
    for (const colorScheme of ["light", "dark"] as const) {
      test(`${name}, ${size}, ${colorScheme}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.emulateMedia({ colorScheme });
        await page.goto(`./#/${name}`);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(page.getByRole("status").filter({ hasText: /Loading|Checking/ })).toHaveCount(0);
        await page.evaluate(() => document.fonts.ready);
        await expect(page).toHaveScreenshot(`${name}-${size}-${colorScheme}.png`, { fullPage: true, maxDiffPixels: 50 });
      });
    }
  }
}
