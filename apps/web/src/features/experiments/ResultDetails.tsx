import { EvaluationDetails } from "./Quality";
import type { CheckOut, ResultOut } from "api-client";
import { usd } from "@/shared/lib/format-usd";
import { Button } from "@/shared/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogTrigger,
} from "@/shared/ui/dialog";
import { RESULT_STATUS } from "./status";
import { RowCost } from "./RunFinance";
import { usage } from "./usage";

export function ResultDetails({
  row,
  checks,
  priced,
}: {
  row: ResultOut;
  checks: CheckOut[];
  priced: boolean;
}) {
  const title = "Row " + String(row.item_idx + 1);
  const fields = [
    ["Input tokens", usage(row.input_tokens)],
    ["Output tokens", usage(row.output_tokens)],
    ["Cached input tokens", usage(row.cached_input_tokens)],
    ["Reasoning tokens", usage(row.reasoning_tokens)],
    ["Latency", row.latency_ms === null ? "Unavailable" : String(row.latency_ms) + " ms"],
    ["Finish reason", row.finish_reason ?? "Unavailable"],
    ["Attempts", String(row.attempts)],
  ];
  const diagnostics = [
    ["Price snapshot", row.price_table_version],
    [
      "Input price per token",
      row.prices?.input_usd_per_token && usd(row.prices.input_usd_per_token),
    ],
    [
      "Output price per token",
      row.prices?.output_usd_per_token && usd(row.prices.output_usd_per_token),
    ],
    [
      "Cached input price per token",
      row.prices?.cached_input_usd_per_token && usd(row.prices.cached_input_usd_per_token),
    ],
    ["Row estimate", row.row_estimate_usd && usd(row.row_estimate_usd)],
    ["Estimated input tokens", row.estimated_input_tokens],
    ["Provider request ID", row.request_id],
    ["HTTP status", row.http_status],
    ["Output truncated", row.output_truncated ? "Yes" : "No"],
    [
      "Output empty after truncation",
      row.empty_truncated == null ? null : row.empty_truncated ? "Yes" : "No",
    ],
    ...Object.entries(row.timings ?? {}).map(([label, amount]) => [
      "Timing (" + label + ")",
      amount,
    ]),
  ];
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button
          size="sm"
          variant="ghost"
          aria-label={"Details for row " + String(row.item_idx + 1)}
        >
          Details
        </Button>
      </DialogTrigger>
      <DialogContent title={title} description={RESULT_STATUS[row.status].label}>
        <div className="flex min-w-0 flex-col gap-3">
          <EvaluationDetails row={row} checks={checks} />
          {row.output_text !== null && (
            <p className="wrap-anywhere whitespace-pre-wrap">{row.output_text}</p>
          )}
          {priced && (
            <div className="flex flex-wrap items-start gap-2">
              <span>Nominal cost</span>
              <RowCost row={row} />
            </div>
          )}
          <dl className="grid grid-cols-2 gap-3">
            {fields.map(([label, value]) => (
              <div key={label}>
                <dt className="text-label text-muted-foreground">{label}</dt>
                <dd className="font-data wrap-anywhere">{value}</dd>
              </div>
            ))}
          </dl>
          {priced && (
            <details>
              <summary className="min-h-11 w-fit cursor-pointer content-center text-primary-text lg:min-h-7">
                Diagnostics
              </summary>
              <dl className="grid grid-cols-2 gap-3 pt-2">
                {diagnostics.map(([label, value]) => (
                  <div key={label}>
                    <dt className="text-label text-muted-foreground">{label}</dt>
                    <dd className="font-data wrap-anywhere">{value ?? "Unavailable"}</dd>
                  </div>
                ))}
              </dl>
            </details>
          )}
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary">Done</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
