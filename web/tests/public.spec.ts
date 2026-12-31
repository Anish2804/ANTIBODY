import { expect, test } from "@playwright/test";

test("the public site stands alone, asks for no password and obeys its content policy", async ({ page }) => {
  const problems: string[] = [];
  const outside: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("request", (r) => {
    const { pathname, origin, protocol } = new URL(r.url());
    if (protocol !== "data:" && !(origin === "http://localhost:5302" && pathname.startsWith("/demo/"))) outside.push(r.url());
  });
  for (const view of ["incident", "cause", "repair", "release", "method", "console"]) {
    await page.goto(`./#/${view}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
    await expect(page.locator("form, input[type=password]")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Console" })).toHaveCount(0);
  }
  await page.goto("./#/repair");
  await expect(page.getByText("Computed in the Web Worker")).toBeVisible();
  expect(problems).toEqual([]);
  expect(outside).toEqual([]);
});

test("licence texts are published with the bundle", async ({ request }) => {
  const notices = await (await request.get("./THIRD-PARTY-LICENSES.txt")).text();
  for (const name of ["react\n", "react-dom\n", "scheduler\n"]) expect(notices).toContain(name);
  expect(await (await request.get("./LICENSE.txt")).text()).toContain("Apache License");
});
