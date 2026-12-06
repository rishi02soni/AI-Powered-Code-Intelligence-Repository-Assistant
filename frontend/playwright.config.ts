import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.CODEATLAS_TEST_URL ?? "http://127.0.0.1:3010";
const executablePath = process.env.CHROMIUM_PATH;

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: true,
  workers: process.env.CI ? 1 : 2,
  retries: 0,
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    baseURL,
    launchOptions: executablePath ? { executablePath } : {},
    trace: "retain-on-failure",
  },
  webServer: process.env.CODEATLAS_TEST_URL ? undefined : [
    {
      command: "bash ../infra/scripts/e2e-api.sh",
      url: "http://127.0.0.1:8110/api/health",
      timeout: 45_000,
    },
    {
      command: "npm run dev -- --port 3010",
      env: { VITE_DEMO_ENABLED: "true", CODEATLAS_API_URL: "http://127.0.0.1:8110" },
      url: baseURL,
      timeout: 45_000,
    },
  ],
});
