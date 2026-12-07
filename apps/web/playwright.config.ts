import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

/**
 * The end-to-end smoke test (step е8): the built app in `vite preview` against the real API and
 * Postgres. Postgres with its migrations is started outside (CLAUDE.md, "Commands"; the `e2e`
 * job in CI). Both servers are started here and never reused: a dev API already on port 8000
 * would have another allowed origin, so the run fails loudly on the busy port instead.
 */
const ORIGIN = "http://localhost:4173";
const repoRoot = fileURLToPath(new URL("../..", import.meta.url));

export function e2eConfig(byok: boolean) {
  return defineConfig({
    testDir: "e2e",
    testMatch: byok ? "byok.e2e.ts" : "smoke.e2e.ts",
    globalSetup: "./e2e/global-setup.ts",
    forbidOnly: Boolean(process.env.CI),
    // A failure is a signal, not flakiness to hide.
    retries: 0,
    workers: 1,
    reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
    use: {
      baseURL: ORIGIN,
      // The trace holds what was typed (the generated password, the invitation link) in plain
      // text and cannot mask it: kept only for a failure, the CI artifact lives 7 days.
      trace: byok ? "off" : "retain-on-failure",
      video: "off",
    },
    projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
    webServer: [
      {
        // Never plain uvicorn (CLAUDE.md); Python commands run from the repo root.
        command: byok
          ? "uv run --locked python apps/web/e2e/byok_server.py"
          : "uv run benchpress serve",
        cwd: repoRoot,
        env: {
          ...process.env,
          BENCHPRESS_ENVIRONMENT: "dev",
          BENCHPRESS_ALLOWED_ORIGIN: ORIGIN,
        },
        url: "http://127.0.0.1:8000/health",
        reuseExistingServer: false,
        timeout: 60_000,
      },
      {
        // A fresh build every run, then preview, which proxies /api like dev (server.proxy).
        command: "npx vite build && npx vite preview --port 4173 --strictPort",
        url: ORIGIN,
        reuseExistingServer: false,
        timeout: 180_000,
      },
    ],
  });
}

export default e2eConfig(false);
