import type { CellOut, ExperimentOut, ResultsPage } from "api-client";
import { decide, latencyFor, present, ratio, usdUnits } from "./comparison";
import { readView, viewParams, parseThreshold } from "./comparison-search";

function cell(id: string, passed: number, amount: string, planned = 50): CellOut {
  return {
    id,
    model: id,
    provider: "groq",
    prompt_name: "Prompt",
    version: 1,
    prompt_version_id: "00000000-0000-4000-8000-0000000000f" + id,
    max_output_tokens: 16,
    status: "completed",
    finished_at: null,
    error_code: null,
    total: planned,
    counts: { succeeded: planned },
    unstarted_rows: 0,
    quality: {
      planned,
      evaluated: planned,
      passed,
      failed: planned - passed,
      not_evaluated: 0,
      evaluator_error_rows: 0,
      limit_rows: 0,
      incomplete_rows: 0,
    },
    cost: {
      state: "measured",
      nominal_usd: amount,
      measured_usd: amount,
      estimated_usd: null,
      has_unavailable_cost: false,
    },
    reserved_usd: amount,
    released_usd: "0",
  };
}

function snapshot(cells: CellOut[], overrides: Partial<ExperimentOut> = {}): ResultsPage {
  const planned = cells[0]?.total ?? 0;
  const total = cells.length * planned;
  return {
    experiment: {
      id: "run",
      created_by: "me",
      created_at: "today",
      finished_at: null,
      name: "Example",
      dataset_id: "data",
      project_id: "project",
      dataset_rows: planned,
      cell_count: cells.length,
      cells,
      cell: null,
      status: "completed",
      checks: [{ position: 1, spec: { kind: "json_valid" } }],
      check_profile: null,
      cost: {
        state: "measured",
        measured_usd: "1",
        estimated_usd: null,
        nominal_usd: "1",
        has_unavailable_cost: false,
      },
      open_reservations: 0,
      open_reserved_usd: "0",
      reserved_usd: "1",
      released_usd: "0",
      overrun_usd: "0",
      total,
      counts: { succeeded: total },
      resolved_rows: total,
      unstarted_rows: 0,
      ...overrides,
    },
    selected_cell_id: "1",
    items: [],
    offset: 0,
    latencies: cells.map((c, i) => ({ cell_id: c.id, observed: c.total, p50_ms: i })),
  };
}

const a = cell("1", 30, "0.00080");
const b = cell("2", 25, "8e-4");
const c = cell("3", 20, "0.00160");
const d = cell("4", 15, "0.00160");
const view = readView(new URLSearchParams(), [a, b]);

test("Decimal inputs keep all twelve places and reject malformed amounts", () => {
  expect(usdUnits("1E-12")).toBe(1n);
  expect(usdUnits("0.0000000000010")).toBe(1n);
  expect(usdUnits("0E-12")).toBe(0n);
  expect(usdUnits("1.2e+2")).toBe(120000000000000n);
  for (const bad of [
    "-1",
    "1E999",
    "0.0000000000009",
    "1E-13",
    " 0",
    "1.",
    ".5",
    "NaN",
    "Infinity",
    "",
    null,
    undefined,
  ])
    expect(usdUnits(bad)).toBeNull();
  const less = cell("1", 40, "100000000000.000000000001");
  const more = cell("2", 50, "100000000000.000000000002");
  const result = decide(snapshot([more, less]), 80, true);
  expect(result.winners).toEqual([less]);
  expect(present(result.rows, { ...view, sort: "cost", dir: "asc" }).map((r) => r.cell)).toEqual([
    less,
    more,
  ]);
  const zero = cell("3", 40, "0E-12");
  expect(decide(snapshot([more, zero]), 80, true).winners).toEqual([zero]);
});

test("global ties are invariant under every permutation, sort and filter", () => {
  let count = 0;
  for (const x of [a, b, c, d])
    for (const y of [a, b, c, d])
      for (const z of [a, b, c, d])
        for (const w of [a, b, c, d]) {
          const cells = [x, y, z, w];
          if (new Set(cells).size !== 4) continue;
          count++;
          const page = snapshot(cells);
          const result = decide(page, 50, true);
          expect(present(result.rows, view).map((r) => r.cell)).toEqual([a, b, c, d]);
          expect(
            present(result.rows, { ...view, version: d.prompt_version_id }).map((r) => r.cell),
          ).toEqual([d]);
          expect(result.rows.map((r) => r.cell)).toEqual(cells);
          expect(result.winners.map((v) => v.id).sort()).toEqual(["1", "2"]);
          expect(decide(page, 55, true).winners).toEqual([a]);
          expect(decide(page, 65, true).winners).toEqual([]);
        }
  expect(count).toBe(24);
});

test("compare fractions before formatting and include endpoints", () => {
  expect(ratio(5499, 9999)).toBe("54.9955%");
  expect(ratio(8499, 9999)).toBe("84.9985%");
  expect(ratio(2, 3)).toBe("66.67%");
  const below = cell("1", 5499, "0", 9999);
  const above = cell("2", 5500, "1", 9999);
  expect(decide(snapshot([below, above]), 55, true).winners).toEqual([above]);
  expect(decide(snapshot([cell("1", 0, "0"), b]), 0, true).winners.map((x) => x.id)).toEqual(["1"]);
  const perfect = cell("2", 50, "1");
  expect(decide(snapshot([a, perfect]), 100, true).winners).toEqual([perfect]);
});

test("only recommend after completion and settlement for a current checked matrix", () => {
  for (const status of ["draft", "queued", "running", "cancelling", "cancelled", "failed"] as const)
    expect(decide(snapshot([a, b], { status }), 0, true).winners).toEqual([]);
  expect(decide(snapshot([a, b]), 0, false).winners).toEqual([]);
  for (const page of [
    snapshot([a]),
    snapshot([a, b], { checks: [] }),
    snapshot([a, b], { open_reservations: 1 }),
    snapshot([a, { ...b, released_usd: null }]),
    snapshot([a, { ...b, status: "running" }]),
    snapshot([a, a]),
    snapshot([a, b].map((x) => ({ ...x, provider: "fake" }))),
  ])
    expect(decide(page, 0, true).winners).toEqual([]);
  expect(
    decide(snapshot([a, { ...b, status: "failed" }], { status: "completed_with_errors" }), 0, true)
      .winners,
  ).toEqual([a]);
});

test("reject incomplete coverage and uncertain or non-measured amounts", () => {
  const invalid: CellOut[] = [
    ...(["pending", "unknown", "estimated", "mixed", "fake", "zero"] as const).map((state) => ({
      ...a,
      cost: { ...a.cost, state },
    })),
    { ...a, cost: { ...a.cost, has_unavailable_cost: true } },
    { ...a, cost: { ...a.cost, measured_usd: null } },
    { ...a, cost: { ...a.cost, estimated_usd: "0" } },
    { ...a, counts: { succeeded: 49, not_run: 1 } },
    { ...a, quality: null },
    ...(["evaluator_error_rows", "limit_rows", "incomplete_rows"] as const).map((code) => ({
      ...a,
      quality: a.quality && {
        ...a.quality,
        evaluated: 49,
        failed: 19,
        not_evaluated: 1,
        [code]: 1,
      },
    })),
  ];
  for (const bad of invalid) {
    const page = snapshot([bad, c]);
    if (bad.counts.not_run) page.experiment.counts = { succeeded: 99, not_run: 1 };
    expect(decide(page, 0, true).winners).toEqual([c]);
  }
});

test("missing metrics stay last both ways, including on a twelve-cell matrix", () => {
  const rows = Array.from({ length: 12 }, (_, i) => cell(String(i + 1), i, String(i)));
  const last = rows[0];
  if (!last) throw Error();
  last.quality = null;
  last.cost.state = "unknown";
  const page = snapshot(rows);
  page.latencies.shift();
  const result = decide(page, 0, true);
  expect(result.rows).toHaveLength(12);
  for (const sort of ["cost", "quality", "latency"] as const)
    for (const dir of ["asc", "desc"] as const) {
      const ordered = present(result.rows, { ...view, sort, dir });
      expect(ordered.at(-1)?.cell).toBe(last);
      expect(ordered[0]?.cell.id).toBe(dir === "asc" ? "2" : "12");
    }
  expect(latencyFor(page, last)).toBeNull();
  expect(latencyFor(snapshot([a]), a)?.p50_ms).toBe(0);
});

test("view state preserves cell and paging and rejects malformed or duplicated values", () => {
  const params = new URLSearchParams("cell=abc&offset=50&extra=1");
  expect(view).toEqual({ threshold: 85, sort: "quality", dir: "desc", version: "" });
  const changed = { ...view, threshold: 0, sort: "cost" as const, version: b.prompt_version_id };
  const next = viewParams(params, changed);
  expect(readView(next, [a, b])).toEqual(changed);
  expect(viewParams(next, view).toString()).toBe(params.toString());
  expect(
    readView(
      new URLSearchParams(
        "minQuality=55&minQuality=50&sort=x&dir=q&promptVersion=" + c.prompt_version_id,
      ),
      [a, b],
    ),
  ).toEqual(view);
  for (const bad of ["", "-1", "101", "1e2", "2.5", "00"]) expect(parseThreshold(bad)).toBeNull();
});
