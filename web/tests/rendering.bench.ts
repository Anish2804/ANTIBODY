import { chromium } from "@playwright/test";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

/** Lab figures for the static site: five fresh browser contexts per page, no throttling.
 *  Usage: node tests/rendering.bench.ts <address of a running preview> */
const base = process.argv[2] ?? "http://localhost:5301/";
const pages = ["#/overview", "#/live", "#/language", "#/incident", "#/cause", "#/repair", "#/release"];
const median = (values: number[]) => values.toSorted((a, b) => a - b)[Math.floor(values.length / 2)]!;

const browser = await chromium.launch();
const results = [];
for (const path of pages) {
  const paints: number[] = [], shifts: number[] = [], clicks: number[] = [], heaps: number[] = [], tasks: number[] = [], requests: number[] = [];
  for (let visit = 0; visit < 5; visit++) {
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();
    await page.addInitScript(() => {
      const seen = { paint: 0, shift: 0, task: 0 };
      Object.assign(window, { seen });
      new PerformanceObserver((list) => list.getEntries().forEach((e) => (seen.paint = e.startTime))).observe({ type: "largest-contentful-paint", buffered: true });
      new PerformanceObserver((list) => list.getEntries().forEach((e) => (seen.shift += (e as unknown as { value: number }).value))).observe({ type: "layout-shift", buffered: true });
      new PerformanceObserver((list) => list.getEntries().forEach((e) => (seen.task = Math.max(seen.task, e.duration)))).observe({ type: "longtask", buffered: true });
    });
    let asked = 0;
    page.on("request", () => asked++);
    await page.goto(base + path);
    await page.locator("h1").waitFor();
    await page.waitForLoadState("networkidle");
    const seen = await page.evaluate(() => (window as unknown as { seen: { paint: number; shift: number; task: number } }).seen);
    paints.push(seen.paint);
    shifts.push(seen.shift);
    tasks.push(seen.task);
    requests.push(asked);
    const devtools = await context.newCDPSession(page);
    await devtools.send("HeapProfiler.collectGarbage");
    heaps.push((await devtools.send("Runtime.getHeapUsage")).usedSize / 2 ** 20);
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
  results.push({ page: path, largest_paint_ms: Math.round(median(paints)), layout_shift: +median(shifts).toFixed(4), next_page_ms: Math.round(median(clicks)),
    requests: median(requests), heap_mib: +median(heaps).toFixed(1), longest_task_ms: Math.round(Math.max(...tasks)) });
}

// Frames of the page while a worker trains and tests a model. A frame interval is 16.7 ms on this display rate.
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
await page.goto(`${base}#/live`);
await page.getByText("Word statistics", { exact: true }).click();
await page.evaluate(() => {
  const gaps: number[] = [];
  Object.assign(window, { gaps });
  let before = performance.now();
  const frame = (now: number) => { gaps.push(now - before); before = now; requestAnimationFrame(frame); };
  requestAnimationFrame(frame);
});
await page.getByRole("button", { name: "Train and test the model" }).click();
await page.getByText(/hidden questions answered correctly/).waitFor({ timeout: 150_000 });
const gaps = (await page.evaluate(() => (window as unknown as { gaps: number[] }).gaps)).slice(1).toSorted((a, b) => a - b);
const training = { frames: gaps.length, p50_ms: +median(gaps).toFixed(1), p95_ms: +gaps[Math.floor(gaps.length * 0.95)]!.toFixed(1), longest_ms: Math.round(gaps.at(-1)!) };
await browser.close();

const assets = new URL("../dist/assets/", import.meta.url);
const sizes = Object.fromEntries(readdirSync(assets).map((name) => [name.replace(/-[\w-]{8}\./, "."), gzipSync(readFileSync(new URL(name, assets))).length]));
const report = { visits_per_page: 5, network: "loopback, unthrottled", pages: results, frames_while_training: training, gzip_bytes: sizes };
writeFileSync(new URL("../../evidence/rendering.json", import.meta.url), JSON.stringify(report, null, 1) + "\n");
console.log(JSON.stringify(report, null, 1));
