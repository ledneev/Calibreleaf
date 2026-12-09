import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { e2eConfig } from "./playwright.config";

// Reject ambient development databases before Playwright starts the server or creates an owner.
function fixtureTarget(name: string, role: string) {
  try {
    const url = new URL(process.env[name] ?? "");
    if (
      url.protocol === "postgresql+asyncpg:" &&
      url.hostname === "127.0.0.1" &&
      url.pathname === "/benchpress_financial_e2e" &&
      url.username === role &&
      !url.search &&
      !url.hash
    ) {
      return url.host + url.pathname;
    }
  } catch {
    // Connection strings may contain a password.
  }
  throw new Error(
    name + " must explicitly target the dedicated loopback benchpress_financial_e2e database",
  );
}

if (
  fixtureTarget("BENCHPRESS_DATABASE_URL", "benchpress_app") !==
  fixtureTarget("BENCHPRESS_WORKER_DATABASE_URL", "benchpress_worker")
) {
  throw new Error("The API and worker must use the same financial E2E database");
}

process.env.FINANCE_E2E_DIR ??= mkdtempSync(join(tmpdir(), "benchpress-financial-"));
export default e2eConfig(false, true);
