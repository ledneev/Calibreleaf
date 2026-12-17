import type { CellOut, ResultOut, ExperimentOut } from "api-client";
import { cn } from "@/shared/lib/cn";
import { usd } from "@/shared/lib/format-usd";
import { Badge } from "@/shared/ui/badge";
import { Card } from "@/shared/ui/card";

const amountGrid = "grid gap-3 sm:grid-cols-2";

export function TotalFinance({ run }: { run: ExperimentOut }) {
  const cost = run.cost;
  return (
    <section aria-label="Experiment budget" className="rounded-md border bg-card p-4">
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Amount
          label="Nominal spend"
          value={cost.state === "pending" ? "Pending" : usd(cost.nominal_usd)}
        />
        <Amount label="Original reserves" value={usd(run.reserved_usd)} />
        <Amount label="Overrun" value={usd(run.overrun_usd)} />
        <Amount label="Released" value={usd(run.released_usd)} />
      </dl>
      <p className="mt-2 text-label text-muted-foreground">
        {run.open_reservations === 0
          ? "All reservations closed"
          : String(run.open_reservations) +
            " open reservations · " +
            usd(run.open_reserved_usd) +
            " reserved"}
        {cost.measured_usd !== null && " · Measured " + usd(cost.measured_usd)}
        {cost.estimated_usd !== null && " · Estimated " + usd(cost.estimated_usd)}
        {cost.has_unavailable_cost && " · Some costs are unavailable"}
      </p>
    </section>
  );
}

export function RunFinance({ cell, terminal }: { cell: CellOut; terminal: boolean }) {
  return (
    <Card className="flex flex-col gap-3 p-4">
      <h2 className="text-title">{terminal ? "Nominal cost" : "Nominal cost so far"}</h2>
      <dl className={amountGrid}>
        {terminal ? (
          <>
            <Amount
              label="Measured"
              value={cell.cost.measured_usd === null ? "N/A" : usd(cell.cost.measured_usd)}
            />
            <Amount
              label="Estimated"
              value={cell.cost.estimated_usd === null ? "N/A" : usd(cell.cost.estimated_usd)}
            />
          </>
        ) : (
          <>
            <Amount label="Original reserve" value={usd(cell.reserved_usd)} />
            <Amount label="Measured spend so far" value={usd(cell.measured_usd)} />
          </>
        )}
      </dl>
      {terminal && (
        <p className="text-label text-muted-foreground">
          Cost basis · {cell.cost.state === "zero" ? "No charge" : cell.cost.state}
          {cell.cost.has_unavailable_cost && " · Some costs are unavailable"}
        </p>
      )}
      {terminal ? (
        <details className="border-t border-border pt-2">
          <summary className="min-h-11 w-fit cursor-pointer content-center text-primary-text lg:min-h-7">
            Settlement details
          </summary>
          <dl className={cn(amountGrid, "pt-2")}>
            <Amount label="Original reserve" value={usd(cell.reserved_usd)} />
            <Amount label="Released to budget" value={usd(cell.released_usd)} />
            <Amount label="Overrun" value={usd(cell.overrun_usd)} />
          </dl>
        </details>
      ) : (
        <p className="text-label text-muted-foreground">
          Estimated row costs are recorded as spend when this configuration settles.
        </p>
      )}
      <p className="text-label text-muted-foreground">
        {cell.released_usd == null ? "Reservation open." : "Reservation closed."} These amounts
        affect the BenchPress budget. Groq billing is separate.
      </p>
    </Card>
  );
}

function Amount({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-label text-muted-foreground">{label}</dt>
      <dd className="font-data text-title wrap-anywhere">{value}</dd>
    </div>
  );
}

const BASIS = {
  measured: "Measured",
  estimated: "Estimated",
  zero: "Zero cost",
  fake: "Fake",
} as const;

export function RowCost({ row }: { row: ResultOut }) {
  if (row.nominal_cost_usd == null) {
    return (
      <span>
        {row.status === "running" || row.status === "pending" ? "Cost pending" : "Cost unavailable"}
      </span>
    );
  }
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="font-data wrap-anywhere">{usd(row.nominal_cost_usd)}</span>
      {row.cost_basis && (
        <Badge variant={row.cost_basis === "measured" ? "pass" : "neutral"}>
          {BASIS[row.cost_basis]}
        </Badge>
      )}
    </span>
  );
}
