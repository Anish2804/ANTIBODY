import { chromium } from "@playwright/test";

/** Keeps the operator console open for bench/console_cost.py and bench/console_delay.py, until its input ends.
 *  Usage: node tests/console.open.ts ADDRESS TENANT shown|silent, with the password in the first line of the input.
 *  "silent" keeps the page but refuses its event stream, so nothing is redrawn. */
const [base = "", tenant = "", mode = "shown"] = process.argv.slice(2);
const input = process.stdin[Symbol.asyncIterator]() as AsyncIterator<Buffer>;
const password = String((await input.next()).value).trim();
const browser = await chromium.launch();
const page = await browser.newPage();
// Notes when an event arrives and when the list of reported answers is painted with a new first row.
await page.addInitScript(() => {
  const paints: [number, number][] = [];
  let arrived: number | undefined;
  let first: string | null | undefined;
  const now = () => performance.timeOrigin + performance.now();
  window.EventSource = class extends EventSource {
    constructor(address: string | URL) {
      super(address);
      this.addEventListener("message", () => { arrived ??= now(); });
    }
  };
  new MutationObserver(() => {
    const row = document.querySelector(".queue a")?.getAttribute("href");
    if (!row || row === first) return;
    first = row;
    const since = arrived;
    arrived = undefined;
    if (since !== undefined) requestAnimationFrame(() => setTimeout(() => paints.push([since, now()])));
  }).observe(document, { childList: true, subtree: true, attributes: true });
  Object.assign(window, { paints });
});
if (mode === "silent") await page.route("**/v1/events", (r) => r.abort());
let reloads = 0;
page.on("response", (r) => { if (new URL(r.url()).pathname === "/v1/incidents") reloads++; });
await page.goto(`${base}/#/console`);
await page.getByLabel("Tenant").fill(tenant);
await page.getByLabel("Account").fill(`auditor@${tenant}`);
await page.getByLabel("Password").fill(password);
await page.getByRole("button", { name: "Sign in" }).click();
await page.getByRole("navigation", { name: "Console" }).waitFor();
await page.waitForTimeout(1000);
reloads = 0;
console.log("ready");
await input.next();
const paints = await page.evaluate(() => (window as unknown as { paints: [number, number][] }).paints);
console.log(JSON.stringify({ reloads, paints }));
await browser.close();
process.exit(0);
