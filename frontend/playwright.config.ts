import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests run the real UI against the real API (docker compose stack).
 *
 * - Against the Docker frontend (production image): `docker compose up -d --build`, then
 *   `E2E_BASE_URL=http://localhost:3000 npx playwright test`. No server is started here.
 * - Against a local build: `docker compose up -d`, `npm run build`, then
 *   `npx playwright test` (starts `next start` on E2E_PORT, default 3000).
 */
const PORT = Number(process.env.E2E_PORT ?? 3000);
const EXTERNAL = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: "./e2e",
  timeout: 300_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: EXTERNAL ?? `http://localhost:${PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: EXTERNAL
    ? undefined
    : {
        command: `npx next start -p ${PORT}`,
        url: `http://localhost:${PORT}`,
        reuseExistingServer: !process.env.CI,
        timeout: 120_000,
      },
});
