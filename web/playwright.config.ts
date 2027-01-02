import { defineConfig, devices } from "@playwright/test";

const everywhere = /(site|console)\.spec/;

export default defineConfig({
  testDir: "tests",
  fullyParallel: true,
  workers: 2,
  forbidOnly: Boolean(process.env.CI),
  reporter: [["list"]],
  use: { baseURL: "http://localhost:5301", trace: "retain-on-failure" },
  webServer: [
    { command: "npx vite preview", url: "http://localhost:5301", reuseExistingServer: !process.env.CI },
    { command: "npm run build:public && npx vite preview --mode public --outDir dist-public --port 5302 --base /demo/",
      url: "http://localhost:5302/demo/", reuseExistingServer: false },
  ],
  projects: [
    { name: "unit", testMatch: /(metrics|lab|language|vitals)\.spec/ },
    { name: "public", testMatch: /public\.spec/, use: { ...devices["Desktop Chrome"], baseURL: "http://localhost:5302/demo/" } },
    { name: "public-firefox", testMatch: /public\.spec/, use: { ...devices["Desktop Firefox"], baseURL: "http://localhost:5302/demo/" } },
    { name: "public-webkit", testMatch: /public\.spec/, use: { ...devices["Desktop Safari"], baseURL: "http://localhost:5302/demo/" } },
    { name: "chromium", testMatch: everywhere, use: devices["Desktop Chrome"] },
    { name: "firefox", testMatch: everywhere, use: devices["Desktop Firefox"] },
    { name: "webkit", testMatch: everywhere, use: devices["Desktop Safari"] },
  ],
});
