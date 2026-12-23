import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./e2e", timeout: 360_000, workers: 1, retries: 0, reporter: [["list"], ["json", { outputFile: "test-results/e2e.json" }]],
  use: { baseURL: process.env.BASE_URL || "http://localhost:3000", video: { mode: "on", size: { width: 1280, height: 800 } }, viewport: { width: 1280, height: 800 }, trace: "retain-on-failure", screenshot: "only-on-failure" },
});
