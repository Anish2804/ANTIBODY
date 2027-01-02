import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const VIEWS = ["overview", "live", "language", "models", "history", "use", "status", "incident", "cause", "repair", "release", "method", "console"];

for (const view of VIEWS) {
  test(`${view} is accessible, complete and fits every width`, async ({ page }) => {
    const problems: string[] = [];
    page.on("pageerror", (error) => problems.push(error.message));
    await page.goto(`./#/${view}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: /Loading|Checking/ })).toHaveCount(0);
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
      expect(scan.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
    }
    // Text spacing from WCAG 1.4.12 also stands in for machines whose system font is wider.
    for (const spacing of [null, "* { letter-spacing: 0.12em !important; word-spacing: 0.16em !important; }"]) {
      if (spacing) await page.addStyleTag({ content: spacing });
      for (const width of [320, 375, 768, 1024, 1440]) {
        await page.setViewportSize({ width, height: 800 });
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        expect(overflow, `horizontal overflow at ${width}${spacing ? " with wide text" : ""}`).toBeLessThanOrEqual(0);
      }
    }
    expect(problems).toEqual([]);
  });
}

test("changing an arm recomputes in the worker and Reset restores it", async ({ page }) => {
  await page.goto("./#/repair");
  await expect(page.getByText("Computed in the Web Worker")).toBeVisible();
  const headline = page.getByRole("heading", { name: /right before/ });
  const original = await headline.textContent();
  await page.getByLabel("After").selectOption("faulty");
  await expect(page.getByText("+0.0 pts").or(page.getByText("0.0 pts")).first()).toBeVisible();
  await page.getByRole("button", { name: "Reset" }).click();
  await expect(headline).toHaveText(original!);
});

test("policy controls work from the keyboard and change only the calculation", async ({ page }) => {
  await page.goto("./#/release");
  const slider = page.getByRole("slider", { name: /Cases required/ });
  await slider.focus();
  await page.keyboard.press("End");
  await expect(page.getByText("Too few independent cases")).toBeVisible();
  await page.getByRole("button", { name: "Restore release policy" }).click();
  await expect(slider).toHaveValue("299");
});

test("works without Web Workers", async ({ page }) => {
  await page.addInitScript(() => Reflect.deleteProperty(window, "Worker"));
  await page.goto("./#/repair");
  await expect(page.getByText("Computed in the main thread")).toBeVisible();
});

test("a failed download explains itself and can be retried", async ({ page }) => {
  let blocked = true;
  await page.route("**/evidence.json", (route) => (blocked ? route.abort() : route.continue()));
  await page.goto("./#/incident");
  await expect(page.getByRole("alert")).toContainText("could not be loaded");
  blocked = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("heading", { name: "What it answered" })).toBeVisible();
});

test("console without a service offers sign-in and reports failure", async ({ page }) => {
  await page.goto("./#/console");
  await page.getByLabel("Tenant").fill("demo");
  await page.getByLabel("Account").fill("x");
  await page.getByLabel("Password").fill("y");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
});

test("navigation moves focus to the new heading", async ({ page, browserName }) => {
  test.skip(browserName === "webkit", "Safari does not focus links by default; covered elsewhere");
  await page.goto("./#/incident");
  await page.getByRole("link", { name: /Cause/ }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Which training records taught it that" })).toBeFocused();
});

test("late results do not move the page", async ({ page, browserName }) => {
  test.skip(browserName !== "chromium", "only Chromium reports layout shifts");
  await page.addInitScript(() => {
    Object.assign(window, { shift: 0 });
    new PerformanceObserver((list) => list.getEntries().forEach((e) => ((window as unknown as { shift: number }).shift += (e as unknown as { value: number }).value))).observe({ type: "layout-shift", buffered: true });
  });
  for (const view of ["incident", "cause", "repair", "release"]) {
    await page.goto(`/#/${view}`);
    await page.reload();
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
    await page.waitForLoadState("networkidle");
    expect(await page.evaluate(() => (window as unknown as { shift: number }).shift), view).toBeLessThan(0.05);
  }
});
