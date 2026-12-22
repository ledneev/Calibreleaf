import { type CellOut, type ExperimentOut, type ResultsPage, ResultOutStatus } from "api-client";
import { isTerminal } from "./status";
import type { ComparisonView } from "./comparison-search";

/** Nonnegative Decimal strings from Results, in trillionths of a dollar. */
export function usdUnits(value: string | null | undefined): bigint | null {
  if (typeof value !== "string" || value.length > 128) return null;
  const match = /^(\d+)(?:\.(\d+))?(?:e([+-]?\d{1,3}))?$/i.exec(value);
  if (!match) return null;
  const [, whole = "", fraction = "", exponent = "0"] = match;
  const scale = parseInt(exponent, 10);
  if (Math.abs(scale) > 100) return null;
  const digits = whole + fraction;
  const shift = 12 + scale - fraction.length;
  if (shift >= 0) return BigInt(digits + "0".repeat(shift));
  if (/[1-9]/.test(digits.slice(shift))) return null;
  return BigInt(digits.slice(0, shift) || "0");
}

function costKey({ cost }: CellOut) {
  switch (cost.state) {
    case "pending":
    case "unknown":
    case "fake":
      return null;
    default:
      return usdUnits(cost.nominal_usd);
  }
}

function exclusion(cell: CellOut, rows: number, amount: bigint | null) {
  if (cell.provider === "fake") return "Simulated";
  if (cell.status !== "completed" || cell.error_code) return "Execution incomplete";
  const q = cell.quality;
  if (!q) return "No checks";
  if (q.evaluator_error_rows) return "Evaluation error";
  if (q.limit_rows) return "Evaluation limit";
  if (q.incomplete_rows) return "Missing checks";
  if (
    cell.total !== rows ||
    cell.unstarted_rows !== 0 ||
    cell.counts.succeeded !== rows ||
    q.planned !== rows ||
    q.evaluated !== rows ||
    q.not_evaluated !== 0 ||
    !Number.isInteger(q.passed) ||
    q.passed < 0 ||
    q.passed > rows ||
    q.failed !== rows - q.passed
  )
    return "Incomplete coverage";
  const cost = cell.cost;
  // A missing flag in an incompatible response cannot confirm complete measurement.
  const unavailable: unknown = cost.has_unavailable_cost;
  if (unavailable !== false) return "Incomplete cost";
  if (cost.state !== "measured") return "Measured cost required";
  if (amount === null || amount !== usdUnits(cost.measured_usd) || cost.estimated_usd !== null)
    return "Incomplete cost";
  return null;
}

function consistentCounts(run: ExperimentOut) {
  let resolved = 0;
  for (const status of Object.values(ResultOutStatus)) {
    const count = run.cells.reduce((n, c) => n + (c.counts[status] ?? 0), 0);
    if ((run.counts[status] ?? 0) !== count) return false;
    if (status !== "pending" && status !== "running") resolved += count;
  }
  return (
    run.resolved_rows === resolved &&
    run.unstarted_rows === run.cells.reduce((n, c) => n + c.unstarted_rows, 0)
  );
}

function blocked(run: ExperimentOut, current: boolean) {
  const { cells, status, cell_count } = run;
  if (!current) return "Waiting for current results";
  if (cell_count < 2) return "Single configuration";
  if (!run.checks.length) return "No checks configured";
  if (cells.some((c) => c.provider === "fake")) return "Simulated run";
  if (status === "cancelled" || status === "failed") return "Run " + status;
  if (!isTerminal(status) || cells.some((c) => !isTerminal(c.status))) return "Run in progress";
  if (
    !consistentCounts(run) ||
    run.total !== cell_count * run.dataset_rows ||
    run.cost.state === "fake" ||
    cells.some((c) => c.total !== run.dataset_rows) ||
    cells.length !== cell_count ||
    new Set(cells.map((c) => c.id)).size !== cell_count ||
    run.dataset_rows <= 0
  )
    return "Incomplete results";
  if (
    run.open_reservations !== 0 ||
    cells.some((c) => usdUnits(c.reserved_usd) === null || usdUnits(c.released_usd) === null)
  )
    return "Settlement incomplete";
  return null;
}

export function latencyFor(page: Partial<Pick<ResultsPage, "latencies">>, cell: CellOut) {
  const summaries = page.latencies?.filter((l) => l.cell_id === cell.id);
  const latency = summaries?.[0];
  return summaries?.length === 1 &&
    latency &&
    latency.observed > 0 &&
    latency.observed <= (cell.counts.succeeded ?? 0) &&
    latency.p50_ms !== null &&
    latency.p50_ms >= 0
    ? latency
    : null;
}

export function decide(page: ResultsPage, threshold: number, current: boolean) {
  const run = page.experiment;
  const reason = blocked(run, current);
  const rows = run.cells.map((cell) => {
    const amount = costKey(cell);
    const excluded = exclusion(cell, run.dataset_rows, amount);
    const meets =
      !excluded && !!cell.quality && cell.quality.passed * 100 >= threshold * run.dataset_rows;
    return { cell, amount, excluded, meets, latency: latencyFor(page, cell) };
  });
  const eligible = rows.filter((row) => !row.excluded);
  const qualified = eligible.filter((row) => row.meets);
  let min: bigint | null = null;
  if (!reason) {
    for (const { amount } of qualified) {
      if (amount !== null && (min === null || amount < min)) min = amount;
    }
  }
  const winners = qualified
    .filter((row) => min !== null && row.amount === min)
    .map((row) => row.cell);
  return { rows, reason, winners, eligible: eligible.length, qualified: qualified.length };
}

type Row = ReturnType<typeof decide>["rows"][number];

function compare(a: string | bigint | number, b: string | bigint | number) {
  return a < b ? -1 : a > b ? 1 : 0;
}

function stable(a: CellOut, b: CellOut) {
  return (
    compare(a.provider, b.provider) ||
    compare(a.model, b.model) ||
    compare(a.prompt_name, b.prompt_name) ||
    a.version - b.version ||
    compare(a.prompt_version_id, b.prompt_version_id) ||
    compare(a.id, b.id)
  );
}

function order<T>(a: T | null, b: T | null, direction: number, cmp: (left: T, right: T) => number) {
  if (a === null) return b === null ? 0 : 1;
  if (b === null) return -1;
  return direction * cmp(a, b);
}

export function present(rows: Row[], view: ComparisonView) {
  const direction = view.dir === "asc" ? 1 : -1;
  function primary(a: Row, b: Row) {
    switch (view.sort) {
      case "cost":
        return order(a.amount, b.amount, direction, compare);
      case "latency":
        return order(a.latency?.p50_ms ?? null, b.latency?.p50_ms ?? null, direction, compare);
      case "quality":
        return order(
          a.cell.quality,
          b.cell.quality,
          direction,
          (x, y) => x.passed * y.planned - y.passed * x.planned,
        );
    }
  }
  return rows
    .filter(({ cell }) => !view.version || cell.prompt_version_id === view.version)
    .sort((a, b) => primary(a, b) || stable(a.cell, b.cell));
}

const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 2 });

const precise = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 5 });

export function ratio(count: number, total: number) {
  if (!total) return "N/A";
  const label = percent.format(count / total);
  // Avoid rounding a fractional score across a whole-percent decision boundary.
  return (count * 100) % total !== 0 && !label.includes(".")
    ? precise.format(count / total)
    : label;
}
