import { expect, test } from "@playwright/test";

const PAGES = ["menu", "overview", "live", "language", "models", "history", "use", "status", "incident", "cause", "repair", "release", "method"];

for (const name of PAGES) {
  for (const [size, width] of [["phone", 375], ["desktop", 1440]] as const) {
    for (const colorScheme of ["light", "dark"] as const) {
      test(`${name}, ${size}, ${colorScheme}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.emulateMedia({ colorScheme });
        await page.goto(`./#/${name === "menu" ? "overview" : name}`);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(page.getByRole("status").filter({ hasText: /Loading|Checking/ })).toHaveCount(0);
        await page.evaluate(() => document.fonts.ready);
        // The menu is on every page. Compared once and hidden elsewhere, a new entry does not mark or move the rest.
        if (name !== "menu") await page.addStyleTag({ content: "header { display: none !important }" });
        const part = name === "menu" ? page.locator("header").first() : page.locator("main");
        await expect(part).toHaveScreenshot(`${name}-${size}-${colorScheme}.png`, { maxDiffPixels: 50 });
      });
    }
  }
}
