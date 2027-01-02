import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// A stand-in for the service: these tests cover what the console shows and sends, not the API.
const AT = "2026-12-31T10:00:00Z";
const DIGEST = "a".repeat(64);
const trace = {
  retrieved: ["KB-117@2"], prompt: "p", raw: '{"value":5}', parsed: { doc: "KB-117@2", value: 5, unit: "calendar_days", exception: "none" },
  deadline: "2027-01-05", grounded: true, answer: "You have 5 calendar days, until 2027-01-05 [KB-117@2].", error: null, milliseconds: {},
};
const question = "Until when can I cancel the mattress I bought?";
const job = { job_status: "SUCCEEDED", job_error: null, attempts: 1, created_at: AT, finished_at: AT, progress: {} };
const incident = (id: string, answer: string, status: string) => ({
  incident_id: id, run_id: `run_${id}`, status, severity: "high", created_at: AT, task: "policy", final_answer: answer, reports: 1, bundle_digest: DIGEST, evidence: ["correct answer"],
});
const file = (attributed: boolean) => ({
  incident: { incident_id: "inc_1", run_id: "run_inc_1", status: "DIAGNOSED", task: "policy", bundle_digest: DIGEST, input: { text: question }, trace, canonical_id: null, text_removed_at: null, reference: { parsed: { ...trace.parsed, unit: "business_days" }, deadline: "2027-01-07" } },
  reviews: [{ verdict: "CONFIRMED", evidence_ref: "KB-117@2", rationale: "The policy says business days.", created_at: AT }],
  diagnoses: [{ ...job, diagnosis_id: "dia_1", causes: [], verdict: "LEARNED", reason: "No component explains it.", plan: { trusted: {} } }],
  attributions: attributed ? [{ ...job, attribution_id: "att_1", incidents: ["inc_1", "inc_2"] }] : [],
  patches: [], training: [], candidates: [], corpora: ["2026-08"], control_choices: [],
  poolable: [{ diagnosis_id: "dia_2", incident_id: "inc_2", question: "How long do I have to return my lamp?" }],
});
const REPLIES: Record<string, unknown> = {
  "/v1/me": { tenant: "demo", roles: ["ml_operator", "release_maintainer", "reporter", "auditor"] },
  "/v1/incidents": { items: [incident("inc_1", trace.answer, "DIAGNOSED"), incident("inc_2", "I will cancel 2 mugs.", "RECEIVED")],
    next_cursor: null, counts: { status: { DIAGNOSED: 1, RECEIVED: 1 }, severity: { high: 2 }, task: { policy: 2 } } },
  "/v1/incidents/inc_1": file(false),
  "/v1/runs/run_inc_1": { run_id: "run_inc_1", input: { text: question }, trace },
  "/v1/diagnoses/dia_1": { reproduction: { failures: 2, attempts: 2, passage: "KB-117@2", passage_rank: { recorded: 3, trusted: 1 } }, comparisons: [{ intervention: "source", target_recovered: false, reverted_failure: null, controls_passed: 1, controls_total: 1, detail: { divergence: null } }] },
  "/v1/attributions/att_1": {
    dataset_revision: "ds_1",
    candidates: [{ example_id: "ex_000000000001", harm_rank: 1, lexical_rank: 9, dense_rank: 4, suspected_harm: 0.0039, per_checkpoint: [0.002, 0.0019], copies: [{ example_id: "ex_000000000009", harm_rank: 4, record_sha256: DIGEST }], prompt: "Task: policy\n[KB-1@1] Return it within 5 business days.", answer: '{"unit":"calendar_days"}', record_sha256: DIGEST }],
  },
  "/v1/deployment": {
    generation: 4, stable_digest: DIGEST, candidate_id: "can_1", share: 0, shadow: true, available: true, window: { events: 40, errors: 0, invalid: 0, critical: 0 }, assignment: [],
    history: [{ generation: 4, candidate_id: "can_1", stage: "SHADOW", reason: "ADVANCED", occurred_at: AT }], recoveries: [],
  },
  "/v1/deployment/shadow": { control: false, compared: 40, different: 1, cases: [{ run_id: "r", question, served: trace.answer, candidate: null, candidate_error: "UNGROUNDED_ANSWER" }] },
  "/v1/conduct": { checked_at: AT, compared: { decisions: 78, reports: 31, questions: 640 }, findings: [
    { person: "usr_1", sign: "FAVOURS_AUTHOR", value: 0.9, others: 0.4, p_value: 0.00002, cases: 30, author: "usr_2" },
    { person: "usr_1", sign: "HURRIED", value: 0.8, others: null, p_value: null, cases: 30, author: null },
  ] },
  "/v1/my-reports": { items: [{ feedback_id: "fb_1", question, final_answer: trace.answer, status: "DIAGNOSED", created_at: AT }] },
  "/v1/regressions": { items: [{ case_id: "reg_1", task_version: 1, question, status: "REQUIRED", origin: "SYNTHETIC", incident_status: "DIAGNOSED", reference: { parsed: trace.parsed, deadline: "2027-01-07" }, created_at: AT }] },
  "/v1/training-runs": {
    items: [
      { train_run_id: "t1", method: "continue", incidents: 24, status: "SUCCEEDED", created_at: AT, steps: 45, final_loss: 0.05, tokens_per_second: 310.4, worker_peak_mib: 2010, outcome: "REJECT", reasons: ["RETENTION_REGRESSION"], benefit_lower: 0.07, breakage_upper: 0.02, critical: 0 },
      { train_run_id: "t2", method: "retrain", incidents: 1, status: "RUNNING", created_at: AT, steps: null, final_loss: null, tokens_per_second: null, worker_peak_mib: null, outcome: null, reasons: null, benefit_lower: null, breakage_upper: null, critical: null },
    ],
  },
  "/v1/lab/datasets": { items: [{ dataset_id: "ds_1", name: "questions", summary: { records: 600, licence: "CC BY 4.0" }, created_at: AT }] },
  "/v1/lab/experiments": { items: [{ experiment_id: "lab_1", dataset: "questions", settings: { features: "words", l2: 0.1 }, planted: 0.1, outcome: "REJECT", created_at: AT }] },
  "/v1/health": { waiting: { jobs: 0, oldest_seconds: 0 }, running: [], failed: [], traffic: null,
    reports: { days: 30, answers: 40, reported: 3, confirmed: 1, not_an_error: 1, disputed: 0, waiting: 1, median_seconds_to_verdict: 5400 },
    model: { bundle: "ab12cd34ef56ab12cd34", seconds: 0.4, at: AT } },
};

async function open(page: Page, attributed = false) {
  const sent: { path: string; body: unknown }[] = [];
  await page.route("**/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST") {
      sent.push({ path, body: route.request().postDataJSON() as unknown });
      return route.fulfill({ status: 202, json: {} });
    }
    if (path === "/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": open\n\n" });
    const reply = path === "/v1/incidents/inc_1" ? file(attributed) : REPLIES[path];
    return reply ? route.fulfill({ json: reply }) : route.fulfill({ status: 404, json: { code: "NOT_FOUND" } });
  });
  await page.goto("./#/console");
  await page.getByRole("link", { name: /5 calendar days/ }).click();
  await expect(page.getByRole("heading", { name: `Case: ${question}` })).toBeVisible();
  return sent;
}

for (const attributed of [false, true]) {
  test(`an open case ${attributed ? "with ranked records" : "before ranking"} is accessible and fits every width`, async ({ page }) => {
    await open(page, attributed);
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
      expect(scan.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
    }
    for (const width of [320, 375, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `at ${width}`).toBeLessThanOrEqual(0);
    }
  });
}

test("the list of reported answers is filtered and continued on request", async ({ page }) => {
  await open(page);
  const asked: string[] = [];
  await page.route("**/v1/incidents?*", (route) => {
    const query = new URL(route.request().url()).searchParams;
    asked.push(query.toString());
    const old = { ...incident("inc_3", "I will return 3 mugs.", "RECEIVED"), created_at: "2026-01-01T00:00:00Z" };
    return route.fulfill({ json: query.get("cursor")
      ? { items: [old], next_cursor: null }
      : { items: [incident("inc_2", "I will cancel 2 mugs.", "RECEIVED")], next_cursor: "next", counts: { status: { DIAGNOSED: 1, RECEIVED: 2 }, severity: { high: 3 }, task: { policy: 3 } } } });
  });
  await page.getByLabel("Status").selectOption({ label: "received (1)" });
  await expect(page.getByRole("link", { name: /5 calendar days/ })).toHaveCount(0);
  await page.getByRole("button", { name: "Show older" }).click();
  await expect(page.getByRole("link", { name: /return 3 mugs/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /cancel 2 mugs/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Show older" })).toHaveCount(0);
  expect(asked.at(-1)).toBe("cursor=next&status=RECEIVED");
});

test("steady events reload the console now and then, and never while it is hidden", async ({ page }) => {
  await open(page);
  let reloads = 0;
  page.on("request", (r) => { if (new URL(r.url()).pathname === "/v1/me") reloads++; });
  // The stream ends after every message and the browser asks again at once: about five events a second.
  await page.route("**/v1/events", (r) => r.fulfill({ contentType: "text/event-stream", body: "retry: 200\ndata: {}\n\n" }));
  await expect.poll(() => reloads, { timeout: 15_000 }).toBeGreaterThan(0);
  reloads = 0;
  await page.waitForTimeout(6500);
  expect(reloads).toBeGreaterThanOrEqual(1);
  expect(reloads).toBeLessThanOrEqual(3);
  const hide = (hidden: boolean) => page.evaluate((value) => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => value });
    document.dispatchEvent(new Event("visibilitychange"));
  }, hidden);
  await hide(true);
  await page.waitForTimeout(500);
  reloads = 0;
  await page.waitForTimeout(4000);
  expect(reloads).toBe(0);
  await hide(false);
  await expect.poll(() => reloads, { timeout: 5000 }).toBeGreaterThan(0);
});

test("ranking covers the other learned errors unless they are cleared", async ({ page }) => {
  const sent = await open(page);
  await page.getByRole("button", { name: "Rank training records for 2 incidents" }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toEqual({ path: "/v1/attributions", body: { diagnosis_id: "dia_1", pooled_with: ["dia_2"], retrieval_budget: 500, top_k: 120 } });
  await page.getByRole("checkbox", { name: /return my lamp/ }).uncheck();
  await page.getByRole("button", { name: "Rank training records", exact: true }).click();
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1]!.body).toMatchObject({ pooled_with: [], top_k: 50 });
});

test("one patch is proposed for every ranked incident", async ({ page }) => {
  const sent = await open(page, true);
  await page.getByLabel("Label of record ranked 1").fill('{"unit":"business_days"}');
  await page.getByLabel("Reason for the changes").fill("The text says business days");
  await page.getByRole("button", { name: "Propose 1 corrected label" }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]!.body).toMatchObject({ incident_id: "inc_1", pooled_with: ["inc_2"], teach_answers: true, items: [
    { example_id: "ex_000000000001", new_answer: '{"unit":"business_days"}' },
    { example_id: "ex_000000000009", new_answer: '{"unit":"business_days"}' },
  ] });
});

test("an adjudicator closes a finished case and joins a duplicate", async ({ page }) => {
  const sent = await open(page);
  const show = async (state: object) => {
    await page.route("**/v1/me", (route) => route.fulfill({ json: { tenant: "demo", roles: ["adjudicator"] } }));
    await page.route("**/v1/incidents/inc_1", (route) => route.request().method() === "POST" ? route.fallback()
      : route.fulfill({ json: { ...file(false), incident: { ...file(false).incident, canonical_id: null, ...state } } }));
    await page.reload();
  };
  await show({ status: "VERIFIED_FIXED" });
  await page.getByLabel("Reason for closing").fill("Released to everyone");
  await page.getByRole("button", { name: "Close case" }).click();
  await expect.poll(() => sent.at(-1)).toEqual({ path: "/v1/incidents/inc_1/close", body: { rationale: "Released to everyone" } });

  await show({ status: "VALIDATING" });
  await page.getByLabel("Same error as case").fill("inc_00000000000000aa");
  await page.getByRole("button", { name: "Join as duplicate" }).click();
  await expect.poll(() => sent.at(-1)).toEqual({ path: "/v1/incidents/inc_1/duplicate", body: { canonical_id: "inc_00000000000000aa" } });

  await show({ status: "DUPLICATE", canonical_id: "inc_00000000000000aa" });
  await expect(page.getByText("Handled with case inc_00000000000000aa")).toBeVisible();
  await expect(page.getByRole("button", { name: "Record decision" })).toHaveCount(0);
});

test("the auditor sees who stands out and why", async ({ page }) => {
  await open(page);
  await page.getByRole("link", { name: "People" }).click();
  const table = page.getByRole("region", { name: "People who stand out" });
  await expect(table.getByRole("row").nth(1)).toContainText("approves this author");
  await expect(table.getByRole("row").nth(1)).toContainText("below 0.0001");
  await expect(table.getByRole("row").nth(2)).toContainText("not tested");
});

test("every part of the console has its own address, is accessible and fits", async ({ page }) => {
  await open(page);
  for (const [name, heading] of [
    ["ask", "Ask the assistant"], ["release", "Deployment"], ["repairs", "Repairs compared"], ["tests", "Permanent regression cases"], ["people", "People"], ["health", "Background work"],
  ] as const) {
    await page.goto(`./#/console/${name}`);
    await expect(page.getByRole("heading", { level: 2, name: new RegExp(heading) })).toBeVisible();
    const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    expect(scan.violations.map((v) => `${name}: ${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
    for (const width of [320, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${name} at ${width}`).toBeLessThanOrEqual(0);
    }
  }
  await page.goBack();
  await expect(page).toHaveURL(/console\/people/);
  await page.goto("./#/console/cases/inc_1");
  await expect(page.getByText("First difference. Should be")).toBeVisible();
  await page.setViewportSize({ width: 375, height: 800 });
  await expect(page.getByRole("heading", { name: "Reported answers" })).toBeHidden();
  await page.getByRole("link", { name: "All reported answers" }).click();
  await expect(page.getByRole("heading", { name: "Reported answers" })).toBeVisible();
});

test("a label change shows conflicts and cost, and its test can be saved", async ({ page }) => {
  await open(page);
  const answer = (unit: string) => JSON.stringify({ unit });
  await page.route("**/v1/incidents/inc_1", (route) => route.fulfill({ json: {
    ...file(true), patches: [{ patch_id: "pat_1", kind: "dataset", status: "APPLIED", digest: DIGEST, changes: [] }],
    candidates: [{ candidate_id: "cand_1", status: "REJECTED", evaluation_id: "eval_1", decision: { outcome: "REJECT", reasons: ["RETENTION_REGRESSION"] }, job_status: "SUCCEEDED", job_error: null }],
  } }));
  await page.route("**/v1/patches/pat_1/preview", (route) => route.fulfill({ json: {
    items: [{ example_id: "ex_1", operation: "REPLACE", prompt: "Return it within 5 business days.", old_answer: answer("calendar_days"), new_answer: answer("business_days") }],
    conflicts: [{ example_id: "ex_1", other: "ex_2", other_answer: answer("weeks") }], also_changed_by: [], records: 535, retraining: { seconds: 84, measured_runs: 3 },
  } }));
  await page.route("**/v1/reports/eval_1", (route) => route.fulfill({ json: {
    evaluation_id: "eval_1", policy_version: "p", decision: { outcome: "REJECT", reasons: ["RETENTION_REGRESSION"] },
    evidence: { benefit_lower: 0.07, benefit_support: 320, retention_regression_upper: 0.02, retention_support: 320, critical_failures: 0, subgroups: [{ name: "extract/hi", support: 40, delta: -0.1 }] },
    transitions: [{ suite: "retention", slice: "extract/hi", baseline_pass: true, candidate_pass: false, cases: 4 }, { suite: "lockbox", slice: "policy", baseline_pass: false, candidate_pass: true, cases: 31 }],
  } }));
  await page.reload();
  await expect(page.getByText("1 other record asks the same and would keep a different label: ex_2.")).toBeVisible();
  await expect(page.getByText("1 of 535 records. About 84 s to retrain, from 3 earlier runs.")).toBeVisible();
  const table = page.getByRole("region", { name: "Answers before and after" });
  await expect(table.getByRole("row", { name: /New questions/ })).toContainText("31");
  await expect(table.getByRole("row", { name: /Other skills/ })).toContainText("4");
  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download this report" }).click();
  expect((await saved).suggestedFilename()).toBe("eval_1.json");
});

test("a user asks, sees the source and reports a wrong answer", async ({ page }) => {
  const sent = await open(page);
  await page.route("**/v1/runs", (route) => {
    sent.push({ path: "/v1/runs", body: route.request().postDataJSON() as unknown });
    return route.fulfill({ status: 201, json: { run_id: "run_inc_1", answer: trace.answer, error: null } });
  });
  await page.getByRole("link", { name: "Ask", exact: true }).click();
  await page.getByLabel("Question", { exact: true }).fill(question);
  await page.getByLabel("Delivered on").fill("2026-12-31");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText(trace.answer)).toBeVisible();
  await expect(page.getByText("Source: KB-117@2")).toBeVisible();
  await page.getByLabel("What is wrong").selectOption("WRONG_DEADLINE");
  await page.getByLabel(/personal data/).check();
  await page.getByRole("button", { name: "Report this answer" }).click();
  await expect(page.getByText("Reported. A person will check it")).toBeVisible();
  expect(sent[0]!.body).toMatchObject({ input: { task: "policy", text: question, start_date: "2026-12-31" } });
  expect(sent[1]).toEqual({ path: "/v1/feedback", body: { run_id: "run_inc_1", reason: "WRONG_DEADLINE", evidence_ref: null, personal: true } });
});
