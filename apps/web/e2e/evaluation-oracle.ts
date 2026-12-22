/** Fixed expectations independent of the Python provider, validator and SQL aggregates. */
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { expect } from "@playwright/test";
import type { ExperimentOut, ResultsPage } from "api-client";

export const RULES = [
  { kind: "exact", expected_column: "expected" },
  { kind: "contains", expected_column: "needle" },
  { kind: "json_valid" },
  {
    kind: "json_schema",
    schema_text:
      '{"type":"object","properties":{"a":{"const":"YES"}},"required":["a"],"additionalProperties":false}',
  },
] as const;

const PATTERNS = [
  ['{"a":"YES"}', [null, null, null, null]],
  ['{"a": "YES"}', ["exact_mismatch", null, null, null]],
  ['{"a":"NO"}', ["exact_mismatch", "not_contained", null, "schema_mismatch"]],
  ["YES", ["exact_mismatch", null, "json_invalid", "json_invalid"]],
  ["", ["empty_output", "empty_output", "json_invalid", "json_invalid"]],
] as const;

const CELLS = [
  ["offline-1", 1, [30, 5, 5, 5, 5], "0.02765", "0.000016"],
  ["offline-1", 2, [25, 10, 5, 5, 5], "0.02775", "0.000016"],
  ["offline-2", 1, [20, 15, 5, 5, 5], "0.05530", "0.000032"],
  ["offline-2", 2, [15, 20, 5, 5, 5], "0.05550", "0.000032"],
] as const;

type Snapshot = {
  observations: [string, string, number | null][];
  definitions: unknown[][];
  jobs: [string, number, string][];
  checks: unknown[][];
  results: unknown[][];
  ledger: unknown[][];
};

function database(org: string, id: string): Snapshot {
  const script = "apps/web/e2e/financial_evidence.py";
  const evidence = spawnSync("uv", ["run", "--locked", "python", script, org, id], {
    cwd: fileURLToPath(new URL("../../..", import.meta.url)),
    encoding: "utf8",
  });
  if (evidence.status !== 0) throw new Error("SQL evidence reader failed");
  return JSON.parse(evidence.stdout) as Snapshot;
}

function identical(label: string, actual: unknown[][], expected: unknown[][]) {
  if (actual.length !== expected.length) throw new Error(label + " count differs");
  const index = actual.findIndex((value, i) => !isDeepStrictEqual(value, expected[i]));
  if (index !== -1) throw new Error(label + " mismatch at index " + String(index));
}

// All financial values are compared as integral trillionths of a dollar.
export function units(value: unknown) {
  if (typeof value !== "string" || !/^\d+(?:\.\d{1,12})?$/.test(value))
    throw new Error("Missing or invalid amount");
  const [whole, fraction = ""] = value.split(".");
  return BigInt((whole ?? "") + fraction.padEnd(12, "0"));
}

function decimal(amount: bigint) {
  const digits = String(amount).padStart(13, "0");
  return digits.slice(0, -12) + "." + digits.slice(-12);
}

type Phase = "CHECKS" | "CHECKS-STOP" | "CHECKS-BASE";

// Done jobs are cleaned by the scheduler. Observe all four at the provider barrier.
export function verifyJobs(org: string, id: string) {
  const { jobs } = database(org, id);
  expect(jobs.map(([model, v]) => [model, v])).toEqual(CELLS.map(([m, v]) => [m, v]));
  const states = jobs.map(([, , state]) => state).sort();
  expect(states).toEqual(["queued", "queued", "running", "running"]);
  return states;
}

function observations(db: Snapshot, page: ResultsPage) {
  expect(page.latencies).toHaveLength(page.experiment.cell_count);
  expect(db.observations).toHaveLength(db.results.length);
  return page.experiment.cells.map((cell) => {
    const times = db.observations
      .filter(
        ([id, status, ms]) => id === cell.id && status === "succeeded" && ms !== null && ms >= 0,
      )
      .flatMap(([, , ms]) => (ms === null ? [] : [ms]))
      .sort((a, b) => a - b);
    const median = times[Math.floor((times.length - 1) / 2)] ?? null;
    expect(times.length).toBe(cell.counts.succeeded);
    expect(page.latencies).toContainEqual({
      cell_id: cell.id,
      observed: times.length,
      p50_ms: median,
    });
    return {
      model: cell.model,
      version: cell.version,
      observed: times.length,
      p50_ms: median,
      times,
    };
  });
}

export function verifyTrade(org: string, page: ResultsPage) {
  const run = page.experiment;
  const db = database(org, run.id);
  const latency = observations(db, page);
  expect(db.definitions).toEqual(RULES.map((rule, i) => [i + 1, rule.kind]));
  expect(run).toMatchObject({
    status: "completed",
    total: 20,
    cell_count: 2,
    open_reservations: 0,
  });
  expect(run.checks.map((c) => c.spec)).toEqual(RULES);
  const expected: unknown[][] = [];
  const outputs: unknown[][] = [];
  const actuals: unknown[][] = [];
  const totals = [];
  for (const [model, passed, price] of [
    ["offline-1", 6, "0.000016"],
    ["offline-2", 9, "0.000032"],
  ] as const) {
    const c = run.cells.find((v) => v.model === model);
    if (!c) throw Error("Missing model");
    const amount = units(price) * 10n;
    expect(c.status).toBe("completed");
    expect(c.quality).toMatchObject({
      evaluated: 10,
      passed,
      failed: 10 - passed,
      planned: 10,
      not_evaluated: 0,
    });
    expect(c.cost.state).toBe("measured");
    expect(units(c.cost.nominal_usd)).toBe(amount);
    expect(units(c.reserved_usd) - units(c.released_usd)).toBe(amount);
    totals.push({ model, passed, nominal_usd: decimal(amount) });
    for (let i = 0; i < 10; i++) {
      outputs.push([model, 1, i, "succeeded", 1]);
      actuals.push([model, 1, i, 1, "measured", units(price)]);
      const pattern = i < passed ? PATTERNS[0] : PATTERNS[2];
      pattern[1].forEach((detail, k) => {
        expected.push([model, 1, i, k + 1, 1, detail === null, detail]);
      });
    }
  }
  identical("trade checks", db.checks, expected);
  identical("trade results", db.results, outputs);
  identical(
    "trade actuals",
    db.ledger
      .filter((r) => r[2] === "actual")
      .map((r) => [r[0], r[1], r[4], r[5], r[6], units(r[7])]),
    actuals,
  );
  expect(units(run.cost.nominal_usd)).toBe(units("0.00048"));
  expect(db.checks.filter((row) => row[5] === true)).toHaveLength(65);
  return {
    latency,
    totals,
    results: db.results.length,
    checks: db.checks.length,
    passedChecks: 65,
    failedChecks: 15,
    actual: run.cost.nominal_usd,
  };
}

export async function verifyEvaluation(
  org: string,
  run: ExperimentOut,
  phase: Phase,
  observedJobs: string[],
  calls: string[],
  read: (id: string, cell: string) => Promise<ResultsPage>,
) {
  const stop = phase === "CHECKS-STOP";
  const checked = phase !== "CHECKS-BASE";
  const db = database(org, run.id);
  const defs = checked ? RULES.map((spec, i) => ({ spec, position: i + 1 })) : [];
  expect(run.checks).toEqual(defs);
  expect(db.definitions).toEqual(defs.map(({ spec, position }) => [position, spec.kind]));
  expect(run.cells).toHaveLength(4);
  expect(db.jobs.every(([, , state]) => state === "done" || (stop && state === "queued"))).toBe(
    true,
  );
  expect(run).toMatchObject({
    total: 200,
    status: stop ? "cancelled" : "completed",
    resolved_rows: stop ? 100 : 200,
    unstarted_rows: stop ? 100 : 0,
    open_reservations: 0,
    counts: {
      succeeded: stop ? 4 : 200,
      cancelled: stop ? 96 : 0,
      failed: 0,
      unknown: 0,
      not_run: 0,
    },
  });
  expect(units(run.open_reserved_usd)).toBe(0n);
  expect(units(run.overrun_usd)).toBe(0n);
  const ledger: unknown[][] = [];
  const results: unknown[][] = [];
  const checks: unknown[][] = [];
  const expectedCalls: string[] = [];
  const byKind = [0, 0, 0, 0];
  const cells = [];
  let total = 0n;
  let empty = 0;
  let passed = 0;
  for (const [model, version, sizes, reserve, actual] of CELLS) {
    const cell = run.cells.find((c) => c.model === model && c.version === version);
    if (!cell) throw new Error("Missing configuration");
    const page = await read(run.id, cell.id);
    expect(page.selected_cell_id).toBe(cell.id);
    expect(page.experiment).toEqual(run);
    const latency = observations(db, page).find((l) => l.model === model && l.version === version);
    const prefix = model.slice(-1) + " " + String(version) + " ";
    const size = stop ? (calls.includes(prefix + "0") ? 2 : 0) : 50;
    const positions = size ? 50 : 0;
    const billed = units(actual) * BigInt(size);
    total += billed;
    const p = stop ? size : sizes[0];
    const quality = checked
      ? {
          planned: 50,
          evaluated: size,
          passed: p,
          failed: size - p,
          not_evaluated: 50 - size,
          limit_rows: 0,
          evaluator_error_rows: 0,
          incomplete_rows: 0,
        }
      : null;
    expect(cell.quality).toEqual(quality);
    expect(cell.status).toBe(stop ? "cancelled" : "completed");
    expect(cell.unstarted_rows).toBe(50 - positions);
    expect(units(cell.reserved_usd)).toBe(units(reserve));
    expect(units(cell.released_usd)).toBe(units(reserve) - billed);
    expect(units(cell.measured_usd)).toBe(billed);
    expect(page.items).toHaveLength(positions);
    const answers = sizes.flatMap((n, i) => Array.from({ length: n }, () => PATTERNS[i]));
    for (let i = 0; i < positions; i++) {
      const row = page.items[i];
      if (!row || row.item_idx !== i) throw new Error("Missing or misplaced result");
      const received = i < size;
      results.push([model, version, i, received ? "succeeded" : "cancelled", received ? 1 : 0]);
      if (!received) {
        expect(row).toMatchObject({
          status: "cancelled",
          attempts: 0,
          check_results: [],
          evaluation_state: "not_evaluated",
        });
        continue;
      }
      const pattern = answers[i];
      if (!pattern) throw new Error("Missing reference answer");
      const [answer, codes] = pattern;
      if (!answer) empty++;
      if (checked && codes.every((code) => code === null)) passed++;
      expectedCalls.push(prefix + String(i));
      ledger.push([model, version, "actual", null, i, 1, "measured", units(actual)]);
      const outcomes = checked
        ? codes.map((detail_code, index) => {
            const pass = detail_code === null;
            if (pass) byKind[index] = (byKind[index] ?? 0) + 1;
            checks.push([model, version, i, index + 1, 1, pass, detail_code]);
            return { position: index + 1, passed: pass, detail_code };
          })
        : [];
      expect(row).toMatchObject({
        status: "succeeded",
        attempts: 1,
        output_text: answer,
        output_truncated: false,
        finish_reason: answer ? "stop" : "length",
        empty_truncated: !answer,
        input_tokens: 8,
        output_tokens: 4,
        cost_basis: "measured",
        evaluation_state: checked ? (i < p ? "passed" : "failed") : null,
      });
      expect(row.check_results).toEqual(outcomes);
      expect(units(row.nominal_cost_usd)).toBe(units(actual));
      expect(row.latency_ms).toBeGreaterThanOrEqual(0);
    }
    ledger.push([model, version, "release", null, null, null, null, units(reserve) - billed]);
    ledger.push([model, version, "reserve", "original", null, null, null, units(reserve)]);
    cells.push({
      model,
      version,
      quality,
      status: cell.status,
      measured: cell.measured_usd,
      original: cell.reserved_usd,
      latency,
      released: cell.released_usd,
    });
  }
  expect(calls).toEqual(expectedCalls.sort());
  expect(calls).toHaveLength(stop ? 4 : 200);
  expect(checks).toHaveLength(checked ? (stop ? 16 : 800) : 0);
  expect(empty).toBe(stop ? 0 : 20);
  expect(byKind).toEqual(checked ? (stop ? [4, 4, 4, 4] : [90, 160, 160, 140]) : [0, 0, 0, 0]);
  expect(passed).toBe(checked ? (stop ? 4 : 90) : 0);
  const actualLedger = db.ledger.map((row) => [...row.slice(0, -1), units(row.at(-1))]);
  identical("SQL results", db.results, results);
  identical("SQL checks", db.checks, checks);
  identical("SQL ledger", actualLedger, ledger);
  if (phase === "CHECKS") {
    const badCode = structuredClone(checks);
    const badAmount = structuredClone(ledger);
    const firstCheck = badCode[0],
      firstEntry = badAmount[0];
    if (!firstCheck || !firstEntry) throw new Error("Empty controls");
    firstCheck[6] = "schema_mismatch";
    firstEntry[7] = units("0.000016000001");
    expect(() => {
      identical("SQL checks", db.checks, badCode);
    }).toThrow("SQL checks mismatch at index 0");
    expect(() => {
      identical("SQL ledger", actualLedger, badAmount);
    }).toThrow("SQL ledger mismatch at index 0");
  }
  expect(units(run.reserved_usd)).toBe(units("0.16620"));
  expect(units(run.cost.measured_usd)).toBe(total);
  expect(units(run.released_usd)).toBe(units("0.16620") - total);
  if (!stop) expect(total).toBe(units("0.0048"));
  const trueChecks = byKind.reduce((a, b) => a + b, 0);
  return {
    phase,
    cells,
    providerPosts: calls.length,
    unique: new Set(calls).size,
    jobs: observedJobs.length,
    jobsAtBarrier: observedJobs,
    results: db.results.length,
    checks: db.checks.length,
    counts: run.counts,
    resolved: run.resolved_rows,
    unstarted: run.unstarted_rows,
    empty,
    trueChecks,
    byKind,
    falseChecks: checks.length - trueChecks,
    passedRows: checked ? passed : null,
    measured: decimal(total),
    reserve: run.reserved_usd,
    release: run.released_usd,
    actuals: db.ledger.filter((r) => r[2] === "actual").length,
    open: run.open_reservations,
    negativeControls:
      phase === "CHECKS" ? ["one changed code rejected", "one trillionth USD rejected"] : [],
  };
}
