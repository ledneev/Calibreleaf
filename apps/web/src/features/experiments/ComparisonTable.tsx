import { useId, useRef, useState } from "react";
import type { CellOut, ResultsPage } from "api-client";
import { cn } from "@/shared/lib/cn";
import { usd } from "@/shared/lib/format-usd";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Select } from "@/shared/ui/select";
import { Slider } from "@/shared/ui/slider";
import {
  SortableHead,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/shared/ui/table";
import { decide, latencyFor, present, ratio } from "./comparison";
import { type ComparisonView, parseThreshold } from "./comparison-search";
import { CELL_ERROR, cellLabel, EXPERIMENT_STATUS } from "./status";

type Props = {
  page: ResultsPage;
  selected: CellOut;
  current: boolean;
  view: ComparisonView;
  change: (view: ComparisonView) => void;
  choose: (id: string) => void;
};

function Threshold({ value, commit }: { value: number; commit: (value: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const errorId = useId();
  const invalid = draft !== null && parseThreshold(draft) === null;
  function apply() {
    if (draft === null) return;
    const next = parseThreshold(draft);
    if (next !== null) {
      commit(next);
      setDraft(null);
    }
  }
  return (
    <div className="flex min-w-0 flex-wrap items-end gap-3">
      <Slider
        label="Minimum quality"
        format={(v) => String(v) + "%"}
        min={0}
        max={100}
        value={value}
        className="flex-wrap max-sm:[&_label]:w-full"
        onValueChange={(v) => {
          setDraft(null);
          commit(v);
        }}
      />
      <Input
        aria-label="Minimum quality percent"
        type="number"
        min={0}
        max={100}
        step={1}
        className="w-21 font-data"
        value={draft ?? value}
        aria-invalid={invalid}
        aria-describedby={invalid ? errorId : undefined}
        onChange={(event) => {
          setDraft(event.currentTarget.value);
        }}
        onBlur={apply}
        onKeyDown={(event) => {
          if (event.key === "Enter") apply();
          if (event.key === "Escape") setDraft(null);
        }}
      />
      {invalid && (
        <span id={errorId} role="alert" className="text-label text-destructive">
          Use a whole percent from 0 to 100. Current minimum {value}%.
        </span>
      )}
    </div>
  );
}

const sortLabels = { quality: "Quality", cost: "Nominal cost", latency: "p50" };
const sorts = ["quality", "cost", "latency"] as const;

export function Latency({ page, cell }: { page: ResultsPage; cell: CellOut }) {
  const latency = latencyFor(page, cell);
  const n = latency?.observed ?? 0;
  const total = cell.counts.succeeded ?? 0;
  return (
    <>
      <span className="font-data">{latency ? String(latency.p50_ms) + " ms" : "N/A"}</span>
      <span className="block text-caption text-muted-foreground">
        {n}/{total} observed{n < total && " · Partial sample"}
        {cell.provider === "fake" && " · Local simulation"}
      </span>
    </>
  );
}

export function ComparisonTable({ page, selected, current, view, change, choose }: Props) {
  const run = page.experiment;
  const { rows, reason, winners, eligible, qualified } = decide(page, view.threshold, current);
  const visible = present(rows, view);
  const visibleIds = new Set(visible.map((r) => r.cell.id));
  const hidden = winners.filter((c) => !visibleIds.has(c.id));
  const versions = new Map(run.cells.map((c) => [c.prompt_version_id, c]));
  const prefix = (id: string) =>
    [...versions.keys()].some((v) => v !== id && v.slice(0, 8) === id.slice(0, 8))
      ? id
      : id.slice(0, 8);
  const control = useRef<HTMLSelectElement>(null);
  const showThreshold = run.checks.length > 0 && !run.cells.some((c) => c.provider === "fake");
  function toggle(sort: ComparisonView["sort"]) {
    const asc = view.sort === sort ? view.dir === "desc" : sort !== "quality";
    change({ ...view, sort, dir: asc ? "asc" : "desc" });
  }
  return (
    <section aria-labelledby="comparison-heading" className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 tabIndex={-1} id="comparison-heading" className="text-title">
          Compare configurations
        </h2>
        {showThreshold && (
          <Threshold
            value={view.threshold}
            commit={(threshold) => {
              change({ ...view, threshold });
            }}
          />
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-72 text-label">
          <p role="status" className="font-medium">
            {reason ??
              (eligible === 0
                ? "No fully evaluated configurations with complete measured cost"
                : String(eligible) +
                  " eligible of " +
                  String(rows.length) +
                  " · " +
                  String(qualified) +
                  (qualified === 1 ? " meets the " : " meet the ") +
                  String(view.threshold) +
                  "% minimum" +
                  (winners.length > 1 ? " · Tied at the same nominal cost" : ""))}
          </p>
          {showThreshold && (
            <p className="text-muted-foreground">
              Best value is the lowest measured nominal cost among fully evaluated configurations
              meeting the quality threshold for this dataset and these checks.
            </p>
          )}
        </div>
        {versions.size > 1 && (
          <label className="flex min-w-0 max-w-full flex-col gap-1 text-label">
            Prompt version
            <Select
              ref={control}
              className="max-w-64"
              value={view.version}
              onChange={(e) => {
                change({ ...view, version: e.target.value });
              }}
            >
              <option value="">All versions</option>
              {[...versions.values()]
                .sort((a, b) => a.version - b.version)
                .map((c) => (
                  <option key={c.prompt_version_id} value={c.prompt_version_id}>
                    {c.prompt_name} · v{c.version} · {prefix(c.prompt_version_id)}
                  </option>
                ))}
            </Select>
          </label>
        )}
        <label className="flex w-full flex-col gap-1 text-label lg:hidden">
          Sort configurations
          <Select
            value={view.sort + "-" + view.dir}
            onChange={(e) => {
              const [key, direction] = e.target.value.split("-");
              const sort = sorts.find((s) => s === key);
              if (sort) change({ ...view, sort, dir: direction === "desc" ? "desc" : "asc" });
            }}
          >
            {sorts.flatMap((s) =>
              ["asc", "desc"].map((dir) => (
                <option key={s + dir} value={s + "-" + dir}>
                  {sortLabels[s]} {dir === "asc" ? "ascending" : "descending"}
                </option>
              )),
            )}
          </Select>
        </label>
      </div>
      {view.version && (
        <div className="flex flex-wrap items-center gap-2 text-label">
          <span role="status" className="min-w-0 wrap-anywhere">
            {visible.length} of {rows.length} shown
            {hidden.length > 0 &&
              " · " +
                String(hidden.length) +
                " best value hidden: " +
                hidden.map(cellLabel).join(", ")}
            {!visibleIds.has(selected.id) && " · Selected configuration hidden"}
          </span>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              control.current?.focus();
              change({ ...view, version: "" });
            }}
          >
            Show all
          </Button>
        </div>
      )}
      <div className="rounded-md border border-border bg-card">
        <Table aria-label="Configurations" className="table-fixed max-lg:block">
          <TableHeader className="max-lg:hidden">
            <tr>
              <TableHead className="w-[23%]">Configuration</TableHead>
              <TableHead className="w-[18%]">Execution</TableHead>
              {sorts.map((sort) => (
                <SortableHead
                  key={sort}
                  sort={
                    view.sort !== sort ? undefined : view.dir === "asc" ? "ascending" : "descending"
                  }
                  onSort={() => {
                    toggle(sort);
                  }}
                >
                  {sortLabels[sort]}
                </SortableHead>
              ))}
              <TableHead>Decision</TableHead>
            </tr>
          </TableHeader>
          <TableBody className="max-lg:block">
            {visible.map(({ cell, excluded, meets }) => {
              const q = cell.quality;
              const c = cell.counts;
              const resolved =
                (c.succeeded ?? 0) +
                (c.failed ?? 0) +
                (c.cancelled ?? 0) +
                (c.unknown ?? 0) +
                (c.not_run ?? 0);
              const status = EXPERIMENT_STATUS[cell.status];
              const best = winners.includes(cell);
              const active = selected.id === cell.id;
              const cost = cell.cost;
              const simulated = cell.provider === "fake";
              return (
                <TableRow
                  key={cell.id}
                  best={best}
                  className="wrap-anywhere last:border-b-0 max-lg:grid max-lg:grid-cols-2"
                >
                  <TableCell className="max-lg:col-span-2">
                    <div className="font-medium">{cell.model}</div>
                    <div className="text-caption text-muted-foreground">
                      {cell.provider} · {cell.prompt_name} · v{cell.version} ·{" "}
                      {prefix(cell.prompt_version_id)}
                    </div>
                  </TableCell>
                  <TableCell>
                    <Badge className="h-auto min-h-5.5 whitespace-normal" variant={status.variant}>
                      {status.label}
                    </Badge>
                    <div className="text-caption text-muted-foreground">
                      {resolved}/{cell.total} resolved · {c.succeeded ?? 0} succeeded
                      {cell.unstarted_rows > 0 &&
                        " · " + String(cell.unstarted_rows) + " never started"}
                      {!!c.not_run && " · " + String(c.not_run) + " not run"}
                    </div>
                    {cell.error_code && (
                      <div className="text-caption text-destructive">
                        {CELL_ERROR[cell.error_code]}
                      </div>
                    )}
                  </TableCell>
                  <TableCell>
                    <span className="block text-caption text-muted-foreground lg:hidden">
                      Quality
                    </span>
                    <div className="font-data">
                      {q
                        ? ratio(q.passed, q.planned) +
                          " · " +
                          String(q.passed) +
                          "/" +
                          String(q.planned)
                        : "N/A"}
                    </div>
                    <div className="text-caption text-muted-foreground">
                      Coverage{" "}
                      {q
                        ? ratio(q.evaluated, q.planned) +
                          " · " +
                          String(q.evaluated) +
                          "/" +
                          String(q.planned)
                        : "N/A"}
                    </div>
                  </TableCell>
                  <TableCell>
                    <span className="block text-caption text-muted-foreground lg:hidden">
                      Nominal cost
                    </span>
                    <div className="font-data">
                      {simulated
                        ? "Simulated"
                        : cost.state === "pending"
                          ? "Pending"
                          : cost.state === "unknown"
                            ? "Unknown"
                            : usd(cost.nominal_usd)}
                    </div>
                    {!simulated && (
                      <div className="text-caption text-muted-foreground">
                        {cost.state === "zero"
                          ? "No charge"
                          : cost.state === "unknown" || cost.state === "pending"
                            ? ""
                            : cost.state}
                        {cost.has_unavailable_cost && " · Partial"}
                        {cell.released_usd == null && " · So far · Reservation open"}
                      </div>
                    )}
                  </TableCell>
                  <TableCell>
                    <span className="block text-caption text-muted-foreground lg:hidden">p50</span>
                    <Latency page={page} cell={cell} />
                  </TableCell>
                  <TableCell className="max-lg:col-span-2">
                    <div className="flex flex-wrap items-center gap-1.5 lg:flex-col lg:items-start">
                      {best ? (
                        <Badge variant="best">Best value</Badge>
                      ) : (
                        <span className="text-caption text-muted-foreground">
                          {!run.checks.length
                            ? "No checks"
                            : (excluded ??
                              reason ??
                              (meets ? "Higher nominal cost" : "Below threshold"))}
                        </span>
                      )}
                      <Button
                        id={"rows-" + cell.id}
                        size="sm"
                        variant={active ? "secondary" : "ghost"}
                        className={cn("max-w-full", active && "border-primary")}
                        aria-pressed={active}
                        aria-label={
                          "View rows for " +
                          cell.provider +
                          " / " +
                          cellLabel(cell) +
                          " · " +
                          prefix(cell.prompt_version_id)
                        }
                        onClick={() => {
                          choose(cell.id);
                        }}
                      >
                        View rows
                      </Button>
                      {active && <span className="text-caption">Selected</span>}
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
      <p className="text-caption text-muted-foreground">
        Quality is passed / planned. Coverage is evaluated / planned. Nominal USD may differ from
        provider billing. p50 is the lower median of observed successful calls, excluding queue
        time, earlier attempts and evaluation.
      </p>
    </section>
  );
}
