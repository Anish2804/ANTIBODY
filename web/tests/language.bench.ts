import { chromium } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import os from "node:os";

/** Asks the language page 120 hidden questions in Chromium and compares with the recorded 32-bit answers.
 *  Usage: node tests/language.bench.ts <address of a running preview of the public site>
 *  Needs the recorded experiment in .antibody. Writes the key "page" of evidence/browser-model.json. */
const base = process.argv[2] ?? "http://localhost:5302/demo/";
const home = new URL("../../.antibody/", import.meta.url);
const out = new URL("../../evidence/browser-model.json", import.meta.url);
const CASES = 120;
const SIDES = { faulty: "Before the repair", repaired: "After the repair" } as const;

interface Case { example_id: string; prompt: string; answer: string }
const all = readFileSync(new URL("private/lockbox.jsonl", home), "utf8").trim().split("\n").map((l) => JSON.parse(l) as Case);
const cases = all.filter((_, i) => i % Math.floor(all.length / CASES) === 0).slice(0, CASES);
const about = JSON.parse(readFileSync(new URL("../public/lab/language/model.json", import.meta.url), "utf8")) as {
  sha256: string; files: Record<string, { bytes: number }>; adapters: Record<string, { trained_as: string }>;
};
const recorded = Object.fromEntries(Object.entries(about.adapters).map(([name, a]) => [name,
  (JSON.parse(readFileSync(new URL(`experiment/seed-0/${a.trained_as}/lockbox.json`, home), "utf8")) as { cases: Record<string, { raw: string; correct: boolean }> }).cases]));

const right = (text: string, answer: string) => {
  try {
    const given = JSON.parse(text) as Record<string, unknown>;
    const wanted = JSON.parse(answer) as Record<string, unknown>;
    return Object.keys(given).length === Object.keys(wanted).length && Object.keys(wanted).every((k) => given[k] === wanted[k]);
  } catch {
    return false;
  }
};
const load = os.loadavg()[0]!;
const browser = await chromium.launch();
const page = await browser.newPage();
page.setDefaultTimeout(180_000);
await page.goto(`${base}#/language`);
const clicked = performance.now();
await page.getByRole("button", { name: /Load the model/ }).click();
const ask = page.getByRole("button", { name: "Ask both versions" });
await ask.and(page.locator(":enabled")).waitFor();
const ready = (performance.now() - clicked) / 1000;
const found = Object.fromEntries(Object.keys(SIDES).map((n) => [n, { right: 0, right_in_32_bit: 0, same_text_as_32_bit: 0, seconds: [] as number[] }]));
for (const row of cases) {
  const lines = row.prompt.split("\n");
  const policy = lines[0]!.endsWith("policy");
  await page.getByLabel("Start from an example").selectOption(policy ? "policy/other" : "extract/en/plain");
  if (policy) await page.getByLabel("Policy text").fill(lines.filter((l) => l.startsWith("[")).join("\n"));
  await page.getByLabel(policy ? "Customer question" : "Customer message").fill(lines.find((l) => l.startsWith("User: "))!.slice(6));
  await ask.click();
  const details = page.locator("details", { hasText: "Exact text and time" });
  await details.getByText(SIDES.repaired).waitFor({ state: "attached" });
  const asked = await details.locator("pre").first().textContent();
  if (asked !== row.prompt) throw new Error("the page asked something else");
  for (const [i, [name, title]] of Object.entries(SIDES).entries()) {
    const text = (await details.locator("pre").nth(i + 1).textContent())!;
    const time = (await details.getByText(title).textContent())!;
    const before = recorded[name]![row.example_id]!;
    const sum = found[name]!;
    sum.right += Number(right(text, row.answer));
    sum.right_in_32_bit += Number(before.correct);
    sum.same_text_as_32_bit += Number(text === before.raw);
    sum.seconds.push(Number(/([\d.]+) s for/.exec(time)![1]));
  }
}
// The largest resident memory of the process that held the page and its worker, as Linux counted it.
const { processInfo } = await (await browser.newBrowserCDPSession()).send("SystemInfo.getProcessInfo");
const peaks = processInfo.filter((p) => p.type === "renderer")
  .map((p) => Number(/VmHWM:\s+(\d+)/.exec(readFileSync(`/proc/${p.id}/status`, "utf8"))![1]) / 1024);
const at = (values: number[], share: number) => values.toSorted((a, b) => a - b)[Math.floor(share * (values.length - 1))];
const result = {
  browser: `Chromium ${browser.version()}`, processor: os.cpus()[0]!.model, load_average_before: +load.toFixed(2), threads: 1,
  model_sha256: about.sha256, download_mb: +(Object.values(about.files).reduce((s, f) => s + f.bytes, 0) / 1e6).toFixed(1),
  ready_seconds: +ready.toFixed(1), peak_memory_mib: Math.round(Math.max(...peaks)), served_from: "loopback, so the download itself costs almost nothing", cases: cases.length,
  ...Object.fromEntries(Object.entries(found).map(([name, { seconds, ...counts }]) => [name, { ...counts, median_seconds: at(seconds, 0.5), p95_seconds: at(seconds, 0.95) }])),
};
await browser.close();
const kept = JSON.parse(readFileSync(out, "utf8")) as Record<string, unknown>;
writeFileSync(out, `${JSON.stringify({ ...kept, page: result }, null, 1)}\n`);
console.log(JSON.stringify(result, null, 1));
