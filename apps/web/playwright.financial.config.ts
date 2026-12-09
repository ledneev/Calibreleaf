import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { e2eConfig } from "./playwright.config";

process.env.FINANCE_E2E_DIR ??= mkdtempSync(join(tmpdir(), "benchpress-financial-"));
export default e2eConfig(false, true);
