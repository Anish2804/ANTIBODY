import { chromium } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import os from "node:os";

/** Seconds per stage of a live experiment in Chromium, taken from the report that it writes.
 *  Usage: node tests/lab.bench.ts <address of a running preview of the public site> */
const base = process.argv[2] ?? "http://localhost:5302/demo/";
const load = os.loadavg()[0]!;
const browser = await chromium.launch();
const results: Record<string, unknown> = {};
for (const model of ["Word statistics", "MiniLM language model"]) {
  const page = await browser.newPage();
  page.setDefaultTimeout(180_000);
  await page.goto(`${base}#/live`);
  await page.getByText(model, { exact: true }).click();
  const clicked = performance.now();
  await page.getByRole("button", { name: "Train and test the model" }).click();
  await page.getByText(/hidden questions answered correctly/).waitFor();
  const first = (performance.now() - clicked) / 1000;
  await page.locator(".failures input").first().check();
  await page.getByRole("button", { name: "Find the records" }).click();
  await page.locator(".suspects").first().waitFor();
  await page.locator(".suspects select").first().selectOption({ index: 1 });
  await page.getByRole("button", { name: "Retrain and judge" }).click();
  await page.locator(".verdict").waitFor();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download the report" }).click()]);
  const { seconds } = JSON.parse(readFileSync(await file.path(), "utf8")) as { seconds: Record<string, number> };
  results[model] = { click_to_result_seconds: +first.toFixed(1), total_seconds: +((performance.now() - clicked) / 1000).toFixed(1), stages: seconds };
  await page.close();
}
const report = { browser: `Chromium ${browser.version()}`, logical_cpus: os.cpus().length, load_average_before: load, served_from: "loopback, so downloads cost almost nothing", results };
await browser.close();
writeFileSync(new URL("../../evidence/lab-speed-browser.json", import.meta.url), `${JSON.stringify(report, null, 1)}\n`);
console.log(JSON.stringify(report, null, 1));
