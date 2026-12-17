import type { CellOut, ExperimentOut } from "api-client";
import { usd } from "@/shared/lib/format-usd";
import { cn } from "@/shared/lib/cn";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { QualityLine } from "./Quality";
import { cellLabel, CELL_ERROR, EXPERIMENT_STATUS } from "./status";

export function Configurations({
  experiment,
  selected,
  choose,
}: {
  experiment: ExperimentOut;
  selected: CellOut;
  choose: (id: string) => void;
}) {
  return (
    <section className="flex flex-col gap-2" aria-label="Configurations">
      <h2 className="text-title">Configurations</h2>
      <ul className="grid gap-2 md:grid-cols-2 2xl:grid-cols-4">
        {experiment.cells.map((cell, index) => {
          const active = selected.id === cell.id;
          const status = EXPERIMENT_STATUS[cell.status];
          const c = cell.counts;
          const resolved =
            (c.succeeded ?? 0) +
            (c.failed ?? 0) +
            (c.unknown ?? 0) +
            (c.cancelled ?? 0) +
            (c.not_run ?? 0);
          const priced = cell.provider !== "fake";
          return (
            <li
              key={cell.id}
              className={cn(
                "flex min-w-0 flex-col gap-2 rounded-md border p-3",
                active ? "border-primary bg-primary-subtle" : "bg-card",
              )}
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <h3 className="min-w-0 font-medium wrap-anywhere">{cell.model}</h3>
                <Badge variant={status.variant}>{status.label}</Badge>
              </div>
              <p className="text-label wrap-anywhere">
                {cell.prompt_name} · v{cell.version} ·{" "}
                <span className="font-data text-muted-foreground">
                  {cell.prompt_version_id.slice(0, 8)}
                </span>
              </p>
              <p className="text-label">
                {resolved} / {cell.total} resolved · {c.succeeded ?? 0} succeeded
                {cell.unstarted_rows > 0 && " · " + String(cell.unstarted_rows) + " never started"}
                {!!c.not_run && " · " + String(c.not_run) + " not run"}
              </p>
              <QualityLine cell={cell} />
              {cell.error_code && (
                <p className="text-label text-destructive">{CELL_ERROR[cell.error_code]}</p>
              )}
              <div className="mt-auto flex flex-wrap items-center justify-between gap-2">
                {priced && (
                  <span className="font-data text-label wrap-anywhere">
                    {cell.cost.state === "pending"
                      ? "Cost pending"
                      : cell.cost.state === "unknown"
                        ? "Cost unavailable"
                        : usd(cell.cost.nominal_usd) + " · " + cell.cost.state}
                    {cell.cost.has_unavailable_cost && " · partial"}
                  </span>
                )}
                <Button
                  variant={active ? "primary" : "secondary"}
                  size="sm"
                  onClick={() => {
                    choose(cell.id);
                  }}
                  aria-pressed={active}
                  aria-label={"Show configuration " + String(index + 1) + " · " + cellLabel(cell)}
                >
                  {active ? "Selected" : "View rows"}
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
