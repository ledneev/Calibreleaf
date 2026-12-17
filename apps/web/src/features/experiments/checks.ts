import type {
  CheckOut,
  CreateExperimentBody,
  ExperimentOut,
  ModelKey,
  RunLimits,
} from "api-client";
import { utf8Bytes } from "./template";

export type Check = CheckOut["spec"];
export type Launch = Extract<CreateExperimentBody, { models: ModelKey[] }>;

export const CHECK_LABELS = {
  exact: "Exact match",
  contains: "Contains",
  json_valid: "Valid JSON",
  json_schema: "JSON Schema",
} as const satisfies Record<Check["kind"], string>;

export function newCheck(kind: string): Check {
  if (kind === "json_schema") return { kind, schema_text: "" };
  if (kind === "json_valid") return { kind };
  return { kind: kind === "contains" ? kind : "exact", expected_column: "" };
}

function sameCheck(left: Check, right: Check) {
  if (left.kind !== right.kind) return false;
  if (left.kind === "json_valid") return true;
  if (left.kind === "json_schema") {
    return right.kind === "json_schema" && left.schema_text === right.schema_text;
  }
  return "expected_column" in right && left.expected_column === right.expected_column;
}

export function checkProblems(
  checks: Check[],
  variables: string[],
  columns: string[],
  limits: RunLimits | undefined,
): (string | null)[] {
  return checks.map((spec, i) => {
    if (checks.slice(0, i).some((other) => sameCheck(spec, other))) {
      return "This check is already included. Change or remove the duplicate.";
    }
    if ("expected_column" in spec) {
      if (!columns.includes(spec.expected_column)) return "Choose an expected column.";
      if (variables.includes(spec.expected_column))
        return "A selected prompt uses this column. Choose a separate answer column.";
    }
    if (spec.kind === "json_schema") {
      if (!spec.schema_text.trim()) return "Enter a JSON schema.";
      if (limits && utf8Bytes(spec.schema_text) > limits.check_profile.schema_max_bytes)
        return "Shorten this schema to fit the byte limit.";
      try {
        const value: unknown = JSON.parse(spec.schema_text);
        if (!value || Array.isArray(value) || typeof value !== "object")
          return "Use a JSON object for the schema.";
      } catch {
        return "Enter a complete JSON object.";
      }
    }
    return null;
  });
}

// Measure the same JSON strings used by the generated client. A SHA-256 fingerprint is
// always 64 ASCII characters. A pending quick save will supply one canonical UUID.
export function requestSizes(
  selection: Omit<Launch, "id" | "name" | "estimate_fingerprint">,
  name: string,
  priced: boolean,
) {
  const launch = {
    ...selection,
    name,
    id: "00000000-0000-0000-0000-000000000000",
    ...(priced ? { estimate_fingerprint: "0".repeat(64) } : {}),
  };
  return {
    estimate: priced ? utf8Bytes(JSON.stringify(selection)) : 0,
    launch: utf8Bytes(JSON.stringify(launch)),
  };
}

export function inContext(
  run: ExperimentOut,
  id: string,
  projectId: string,
  datasetId: string,
  author: string | undefined,
) {
  return (
    !!author &&
    run.id === id &&
    run.created_by === author &&
    run.project_id === projectId &&
    run.dataset_id === datasetId
  );
}

/** The org-scoped caller also checks session, URL, author, project and dataset. */
export function sameLaunch(body: Launch, run: ExperimentOut): boolean {
  const checks = body.checks ?? [];
  if (
    run.checks.length !== checks.length ||
    !run.checks.every(({ position, spec }, i) => {
      const original = checks[i];
      return position === i + 1 && original !== undefined && sameCheck(original, spec);
    })
  )
    return false;

  const expected = body.models
    .flatMap(({ provider, model }) =>
      body.prompt_version_ids.map((version) =>
        JSON.stringify([provider, model, version, body.max_output_tokens]),
      ),
    )
    .sort();
  const actual = run.cells
    .map((cell) =>
      JSON.stringify([cell.provider, cell.model, cell.prompt_version_id, cell.max_output_tokens]),
    )
    .sort();
  return (
    actual.length === run.cell_count &&
    actual.length === expected.length &&
    actual.every((cell, i) => cell === expected[i])
  );
}
