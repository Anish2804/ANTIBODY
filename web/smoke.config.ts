import { defineConfig, devices } from "@playwright/test";

/** Checks a deployed copy of the public site: SITE_URL=https://… npx playwright test -c smoke.config.ts */
const site = process.env.SITE_URL;
if (!site) throw new Error("set SITE_URL to the address of the deployed site");

export default defineConfig({
  testDir: "smoke",
  retries: 1,
  timeout: 180_000,
  reporter: [["list"]],
  use: { ...devices["Desktop Chrome"], baseURL: site.endsWith("/") ? site : `${site}/` },
});
