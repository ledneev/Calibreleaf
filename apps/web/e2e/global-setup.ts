import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";

const repoRoot = fileURLToPath(new URL("../../..", import.meta.url));

/**
 * The owner of a new organization, made by the CLI as in production (CLAUDE.md, "First org +
 * owner"); the CLI also checks that the app role is subject to RLS. A new e-mail per run, so a
 * local database that already has earlier runs does not get in the way. The password is
 * random, goes to the CLI on stdin and to the tests through this process's environment
 * (inherited by the workers), never into a file or a log.
 */
export default function globalSetup(): void {
  const run = `${Date.now().toString(36)}-${randomBytes(3).toString("hex")}`;
  const email = `owner-${run}@example.com`;
  const password = randomBytes(18).toString("base64url");

  const result = spawnSync(
    "uv",
    [
      "run",
      "benchpress",
      "create-owner",
      "--email",
      email,
      "--org-name",
      `E2E ${run}`,
      "--password-stdin",
    ],
    {
      cwd: repoRoot,
      input: password,
      encoding: "utf8",
      env: { ...process.env, BENCHPRESS_ENVIRONMENT: "dev" },
    },
  );
  if (result.status !== 0) {
    throw new Error(`create-owner failed (exit ${String(result.status)}): ${result.stderr}`);
  }

  process.env.E2E_RUN = run;
  process.env.E2E_OWNER_EMAIL = email;
  process.env.E2E_OWNER_PASSWORD = password;
}
