import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

test("the public site stands alone, asks for no password and obeys its content policy", async ({ page }) => {
  const problems: string[] = [];
  const outside: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("request", (r) => {
    const { pathname, origin, protocol } = new URL(r.url());
    if (protocol !== "data:" && !(origin === "http://localhost:5302" && pathname.startsWith("/demo/"))) outside.push(r.url());
  });
  for (const view of ["overview", "live", "language", "models", "history", "use", "status", "incident", "cause", "repair", "release", "method", "console"]) {
    await page.goto(`./#/${view}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
    await expect(page.locator("input[type=password]")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Console" })).toHaveCount(0);
  }
  await page.goto("./#/repair");
  await expect(page.getByText("Computed in the Web Worker")).toBeVisible();
  expect(problems).toEqual([]);
  expect(outside).toEqual([]);
});

test("licence texts are published with the bundle", async ({ request }) => {
  const notices = await (await request.get("./THIRD-PARTY-LICENSES.txt")).text();
  for (const name of ["react\n", "react-dom\n", "scheduler\n", "onnxruntime-web\n", "BANKING77", "SMS Spam Collection", "all-MiniLM-L6-v2", "SmolLM2-135M-Instruct"]) expect(notices).toContain(name);
  expect(await (await request.get("./LICENSE.txt")).text()).toContain("Apache License");
});

const EXAMPLE = fileURLToPath(new URL("../../examples/questions.csv", import.meta.url));

async function train(page: Page) {
  await page.goto("./#/live");
  await page.getByText("Your own file").click();
  await page.getByLabel("File", { exact: true }).setInputFiles(EXAMPLE);
  await expect(page.getByText("600 rows")).toBeVisible();
  await page.getByRole("button", { name: "Train and test the model" }).click();
  await expect(page.getByText(/hidden questions answered correctly/)).toBeVisible();
}

test("a visitor's own file is trained, investigated, repaired, judged and kept, all in the browser", async ({ page }) => {
  test.setTimeout(90_000);
  const problems: string[] = [];
  const outside: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  page.on("request", (r) => {
    if (r.method() !== "GET" || !/^(http:\/\/localhost:5302\/demo\/|data:|blob:)/.test(r.url())) outside.push(`${r.method()} ${r.url()}`);
  });
  await train(page);
  await page.getByLabel("Your text").fill("My top up is gone");
  await page.getByRole("button", { name: "Ask the model" }).click();
  await expect(page.locator(".asked")).toContainText("confident");
  await page.locator(".failures input").first().check();
  await page.getByRole("button", { name: "Find the records" }).click();
  await expect(page.locator(".suspects").first()).toBeVisible({ timeout: 60_000 });
  await page.locator(".suspects select").first().selectOption({ index: 1 });
  await page.getByLabel(/Also add the correct/).check();
  await page.getByRole("button", { name: "Retrain and judge" }).click();
  await expect(page.locator(".verdict")).toContainText(/Accepted|Rejected|Not enough evidence/, { timeout: 60_000 });
  await page.getByLabel("Include the data").check();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download the report" }).click()]);
  const report = JSON.parse(readFileSync(await file.path(), "utf8")) as { format: string; records: unknown[]; candidates: { verdict: { outcome: string } }[] };
  expect(report.format).toBe("antibody.experiment/1");
  expect(report.records).toHaveLength(600);
  expect(["ELIGIBLE", "REJECT", "HOLD"]).toContain(report.candidates[0]!.verdict.outcome);
  const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  expect(scan.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  const decision = (await page.locator(".suspects select").first().boundingBox())!;
  expect(decision.x + decision.width, "the decision is visible without scrolling sideways").toBeLessThanOrEqual(320);
  await page.goto("./#/history");
  await expect(page.getByRole("region", { name: "Earlier experiments" })).toContainText("questions");
  expect(problems).toEqual([]);
  expect(outside).toEqual([]);
});

test("the language page says so when its model is missing or damaged", async ({ page }) => {
  const files = "**/lab/language/";
  await page.route(`${files}model-1.bin`, (r) => r.fulfill({ status: 200, body: Buffer.from("not the model") }));
  await page.goto("./#/language");
  await page.getByRole("button", { name: /Load the model, 142 MB/ }).click();
  await expect(page.getByRole("alert")).toContainText("arrived damaged");
  await expect(page.getByRole("button", { name: "Ask both versions" })).toBeDisabled();
  await page.route(`${files}model.json`, (r) => r.fulfill({ status: 404 }));
  await page.reload();
  await expect(page.getByRole("alert")).toContainText("not part of this copy");
});

test("the speed of a visit is measured, shown and sent only by the visitor", async ({ page, browserName }) => {
  const sent: string[] = [];
  page.on("request", (r) => { if (r.method() !== "GET" && r.method() !== "HEAD") sent.push(r.url()); });
  await page.goto("./#/overview");
  await page.getByRole("link", { name: "Status" }).click();
  const link = page.getByRole("link", { name: "Send them as a public GitHub issue" });
  const report = async () => JSON.parse(new URL((await link.getAttribute("href"))!).searchParams.get("body")!) as Record<string, unknown>;
  await expect(link).toBeVisible();
  expect(Object.keys(await report())).toEqual(["paint_ms", "interaction_ms", "shift", "browser"]);
  if (browserName === "chromium") await expect.poll(async () => (await report()).paint_ms).toBeGreaterThan(0);
  expect(sent).toEqual([]);
});

test("stopping really ends the computation and a new one can start", async ({ page }) => {
  await train(page);
  await page.locator(".failures input").first().check();
  await page.getByRole("button", { name: "Find the records" }).click();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("button", { name: "Train and test the model" })).toBeEnabled();
  await page.getByRole("button", { name: "Train and test the model" }).click();
  await expect(page.getByText(/hidden questions answered correctly/)).toBeVisible();
});

test("a file that cannot be used is refused with a reason", async ({ page }) => {
  await page.goto("./#/live");
  await page.getByText("Your own file").click();
  await page.getByLabel("File", { exact: true }).setInputFiles({ name: "x.json", mimeType: "application/json", buffer: Buffer.from("{broken") });
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.getByRole("button", { name: "Train and test the model" })).toBeDisabled();
});

test("the guided example leads from real data to a verdict", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("./#/overview");
  await page.getByRole("link", { name: "Follow a guided example" }).click();
  const guide = page.locator(".guide");
  const follow = async (step: number, action: string) => {
    await expect(guide).toHaveAccessibleName(`Guided example, step ${step} of 6`, { timeout: 60_000 });
    if (step > 1) await expect(guide).toBeFocused();
    const { violations } = await new AxeBuilder({ page }).include(".guide").analyze();
    expect(violations).toEqual([]);
    if (action) await guide.getByRole("button", { name: action }).click();
  };
  await follow(1, "Train on the bank questions");
  await follow(2, "Take the first one");
  await follow(3, "Find the records");
  await follow(4, "");
  await page.locator(".suspects select").first().selectOption({ index: 1 });
  await follow(5, "Retrain and judge");
  await follow(6, "");
  await expect(guide).toContainText(/hidden questions became right/);
  await page.setViewportSize({ width: 320, height: 700 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await guide.getByRole("button", { name: "Finish the guide" }).click();
  await expect(guide).toHaveCount(0);
  await expect(page.locator(".verdict")).toBeVisible();
});

test("two saved models are opened, asked and compared without leaving the browser", async ({ page }) => {
  const outside: string[] = [];
  page.on("request", (r) => { if (r.method() !== "GET") outside.push(r.url()); });
  await train(page);
  await page.locator(".failures input").first().check();
  await page.getByRole("button", { name: "Find the records" }).click();
  await expect(page.locator(".suspects").first()).toBeVisible({ timeout: 60_000 });
  await page.getByLabel(/Also add the correct/).check();
  await page.getByRole("button", { name: "Retrain and judge" }).click();
  await expect(page.locator(".verdict")).toBeVisible({ timeout: 60_000 });
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download the repaired model" }).click()]);
  const repaired = readFileSync(await file.path(), "utf8");
  const swapped = JSON.parse(repaired) as { weights: number[][] };
  swapped.weights = swapped.weights.map(([a, b, ...rest]) => [b!, a!, ...rest]); // two labels exchanged: clearly worse
  const upload = (name: string, text: string) => ({ name, mimeType: "application/json", buffer: Buffer.from(text) });

  await page.goto("./#/models");
  await page.getByLabel("Model in use").setInputFiles(upload("broken.json", "{}"));
  await expect(page.getByRole("alert")).toContainText("not a classifier exported by this project");
  await page.getByLabel("Model in use").setInputFiles(upload("first.json", repaired));
  await page.getByLabel("Model that may replace it").setInputFiles(upload("second.json", JSON.stringify(swapped)));
  await expect(page.getByText(/identity/)).toHaveCount(2);
  await page.getByLabel("Your text").fill("My top up is gone");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText(/% sure/)).toHaveCount(2);
  await page.getByText("Your own file").click();
  await page.getByLabel("File with labels").setInputFiles(EXAMPLE);
  await expect(page.getByText(/600 rows, text in/)).toBeVisible();
  await page.getByRole("button", { name: "Compare them" }).click();
  await expect(page.locator(".verdict")).toContainText("Rejected");
  await page.getByText(/questions with a different answer/).click();
  const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  expect(scan.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
  await page.setViewportSize({ width: 320, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  expect(outside).toEqual([]);
});
