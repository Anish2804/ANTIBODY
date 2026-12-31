import { defineConfig, devices } from "@playwright/test";

const everywhere = /site\.spec/;

export default defineConfig({
  testDir: "tests",
  fullyParallel: true,
  workers: 2,
  forbidOnly: Boolean(process.env.CI),
  reporter: [["list"]],
  use: { baseURL: "http://localhost:5301", trace: "retain-on-failure" },
  webServer: { command: "npx vite preview", url: "http://localhost:5301", reuseExistingServer: !process.env.CI },
  projects: [
    { name: "unit", testMatch: /metrics\.spec/ },
    { name: "chromium", testMatch: everywhere, use: devices["Desktop Chrome"] },
    { name: "firefox", testMatch: everywhere, use: devices["Desktop Firefox"] },
    { name: "webkit", testMatch: everywhere, use: devices["Desktop Safari"] },
  ],
});
