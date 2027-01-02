import { expect, test } from "@playwright/test";

test("every file the site needs is served", async ({ request }) => {
  for (const path of ["", "evidence.json", "lab/banking.json", "lab/sms.json", "lab/vocabulary.txt", "lab/minilm-q8.onnx", "lab/banking-minilm.bin", "lab/language/model-2.bin", "THIRD-PARTY-LICENSES.txt"]) {
    const answer = await request.head(`./${path}`);
    expect(answer.status(), path || "index").toBe(200);
  }
});

for (const model of ["Word statistics", "MiniLM language model"]) {
  test(`a live experiment with ${model} trains and answers`, async ({ page }) => {
    const problems: string[] = [];
    page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
    page.on("pageerror", (e) => problems.push(e.message));
    await page.goto("./#/live");
    await page.getByText(model, { exact: true }).click();
    await page.getByRole("button", { name: "Train and test the model" }).click();
    const finding = page.getByText(/hidden questions answered correctly/);
    await expect(finding).toBeVisible({ timeout: 150_000 });
    expect(Number.parseFloat((await finding.textContent())!)).toBeGreaterThan(85);
    await page.getByLabel("Your text").fill("My top up is gone, where is my money?");
    await page.getByRole("button", { name: "Ask the model" }).click();
    await expect(page.locator(".asked")).toContainText("confident");
    expect(problems).toEqual([]);
  });
}

test("both versions of the language model answer", async ({ page }) => {
  const problems: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  await page.goto("./#/language");
  await page.getByRole("button", { name: /Load the model/ }).click();
  const ask = page.getByRole("button", { name: "Ask both versions" });
  await expect(ask).toBeEnabled({ timeout: 120_000 });
  await page.getByLabel("Start from an example").selectOption("policy/business_days");
  await ask.click();
  const unit = page.getByRole("row", { name: /^Unit/ }).getByRole("cell");
  await expect(unit).toHaveText(["calendar days (wrong)", "business days", "business days"], { timeout: 60_000 });
  expect(problems).toEqual([]);
});

test("the recorded evidence is shown", async ({ page }) => {
  await page.goto("./#/repair");
  await expect(page.getByText("Computed in the Web Worker")).toBeVisible();
});
