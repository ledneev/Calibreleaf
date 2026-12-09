import type { CellOut, ResultOut } from "api-client";
import { cn } from "@/shared/lib/cn";
import { usd } from "@/shared/lib/format-usd";
import { Badge } from "@/shared/ui/badge";
import { Card } from "@/shared/ui/card";

const amountGrid = "grid gap-3 sm:grid-cols-2";

export function RunFinance({ cell, terminal }: { cell: CellOut; terminal: boolean }) {
  return (
    <Card className="flex flex-col gap-3 p-4">
      <h2 className="text-title">{terminal ? "Nominal cost" : "Nominal cost so far"}</h2>
      <dl className={amountGrid}>
        {terminal ? (
          <>
            <Amount label="Measured" value={usd(cell.measured_usd)} />
            <Amount label="Estimated" value={usd(cell.estimated_usd)} />
          </>
        ) : (
          <>
            <Amount label="Original reserve" value={usd(cell.reserved_usd)} />
            <Amount label="Measured spend so far" value={usd(cell.measured_usd)} />
          </>
        )}
      </dl>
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
          Estimated row costs are recorded as spend when the run settles.
        </p>
      )}
      <p className="text-label text-muted-foreground">
        These amounts affect the BenchPress budget. Groq billing is separate.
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
