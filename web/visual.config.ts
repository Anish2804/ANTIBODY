import { defineConfig, devices } from "@playwright/test";

/** Pictures of every page of SITE_URL. `make compare-site` takes them of the published site and then compares a new build. */
export default defineConfig({
  testDir: "visual",
  workers: 2,
  reporter: [["list"]],
  outputDir: "test-results/visual",
  snapshotPathTemplate: "test-results/published/{arg}{ext}",
  use: { ...devices["Desktop Chrome"], baseURL: process.env.SITE_URL, reducedMotion: "reduce" },
  ...(process.env.SITE_URL?.startsWith("http://localhost") && {
    webServer: { command: "npx vite preview --mode public --outDir dist-public --port 5303 --strictPort --base /demo/", url: process.env.SITE_URL },
  }),
});
