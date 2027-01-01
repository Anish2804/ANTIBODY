import { chromium } from "@playwright/test";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

/** Lab figures for the static site: five fresh browser contexts per page, no throttling.
 *  Usage: node tests/rendering.bench.ts <address of a running preview> */
const base = process.argv[2] ?? "http://localhost:5301/";
const pages = ["#/overview", "#/live", "#/incident", "#/cause", "#/repair", "#/release"];
const median = (values: number[]) => values.toSorted((a, b) => a - b)[Math.floor(values.length / 2)]!;

const browser = await chromium.launch();
const results = [];
for (const path of pages) {
  const paints: number[] = [], shifts: number[] = [], clicks: number[] = [];
  for (let visit = 0; visit < 5; visit++) {
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();
    await page.addInitScript(() => {
      const seen = { paint: 0, shift: 0 };
      Object.assign(window, { seen });
      new PerformanceObserver((list) => list.getEntries().forEach((e) => (seen.paint = e.startTime))).observe({ type: "largest-contentful-paint", buffered: true });
      new PerformanceObserver((list) => list.getEntries().forEach((e) => (seen.shift += (e as unknown as { value: number }).value))).observe({ type: "layout-shift", buffered: true });
    });
    await page.goto(base + path);
    await page.locator("h1").waitFor();
    await page.waitForLoadState("networkidle");
    const seen = await page.evaluate(() => (window as unknown as { seen: { paint: number; shift: number } }).seen);
    paints.push(seen.paint);
    shifts.push(seen.shift);
    // From a click to the frame that shows the next page.
    clicks.push(await page.evaluate(async () => {
      const link = document.querySelector<HTMLAnchorElement>("nav a:not([aria-current])")!;
      const started = performance.now();
      link.click();
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
      return performance.now() - started;
    }));
    await context.close();
  }
  results.push({ page: path, largest_paint_ms: Math.round(median(paints)), layout_shift: +median(shifts).toFixed(4), next_page_ms: Math.round(median(clicks)) });
}
await browser.close();

const assets = new URL("../dist/assets/", import.meta.url);
const sizes = Object.fromEntries(readdirSync(assets).map((name) => [name.replace(/-[\w-]{8}\./, "."), gzipSync(readFileSync(new URL(name, assets))).length]));
const report = { visits_per_page: 5, network: "loopback, unthrottled", pages: results, gzip_bytes: sizes };
writeFileSync(new URL("../../evidence/rendering.json", import.meta.url), JSON.stringify(report, null, 1) + "\n");
console.log(JSON.stringify(report, null, 1));
