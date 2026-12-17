import type { CellOut, CheckOut, ExperimentOut, ResultOut } from "api-client";
import { Badge } from "@/shared/ui/badge";
import { Card } from "@/shared/ui/card";
import { CheckList } from "./CheckList";
import { CHECK_LABELS } from "./checks";
import { CHECK_DETAIL, EVALUATION, isTerminal } from "./status";

const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 2 });

function ratio(count: number, total: number) {
  return total ? percent.format(count / total) : "N/A";
}

export function QualityLine({ cell }: { cell: CellOut }) {
  const q = cell.quality;
  return (
    <p className="text-label">
      Quality{" "}
      <span className="font-data font-medium">{q ? ratio(q.passed, q.planned) : "N/A"}</span>
      {" · "}Coverage <span className="font-data">{q ? ratio(q.evaluated, q.planned) : "N/A"}</span>
      {q && !isTerminal(cell.status) && (
        <span className="text-muted-foreground"> · Provisional</span>
      )}
    </p>
  );
}

function Metric({
  name,
  count,
  total,
  description,
}: {
  name: string;
  count: number;
  total: number;
  description: string;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-label text-muted-foreground">{name}</dt>
      <dd className="font-data text-title font-medium">{ratio(count, total)}</dd>
      <dd className="text-caption text-muted-foreground">
        {total ? (
          <>
            <span className="font-data">
              {count}/{total}
            </span>{" "}
            {description}
          </>
        ) : (
          "No evaluated rows"
        )}
      </dd>
    </div>
  );
}

export function QualitySummary({ cell, experiment }: { cell: CellOut; experiment: ExperimentOut }) {
  const q = cell.quality;
  if (!q)
    return (
      <p className="text-label text-muted-foreground">
        Quality, coverage and pass rate are N/A. This run has no checks.
      </p>
    );
  return (
    <Card
      role="region"
      className="grid min-w-0 gap-4 p-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]"
      aria-label="Quality summary"
    >
      <div className="flex min-w-0 flex-col gap-3">
        <h3 className="text-title">Answer quality{!isTerminal(cell.status) && " · Provisional"}</h3>
        <dl className="grid grid-cols-3 gap-3">
          <Metric
            name="Quality"
            count={q.passed}
            total={q.planned}
            description="passed of planned"
          />
          <Metric
            name="Coverage"
            count={q.evaluated}
            total={q.planned}
            description="evaluated of planned"
          />
          <Metric
            name="Pass rate"
            count={q.passed}
            total={q.evaluated}
            description="passed of evaluated"
          />
        </dl>
        <p className="text-label">
          {q.passed} passed · {q.failed} failed · {q.not_evaluated} not evaluated
        </p>
        {q.not_evaluated > 0 && (
          <p className="text-label text-muted-foreground">
            Only successful calls with all checks evaluated count toward coverage.
            {cell.unstarted_rows > 0 && <> {cell.unstarted_rows} rows never started.</>}
            {q.evaluator_error_rows > 0 && <> Evaluator errors on {q.evaluator_error_rows} rows.</>}
            {q.limit_rows > 0 && <> Evaluation limits reached on {q.limit_rows} rows.</>}
            {q.incomplete_rows > 0 && <> Missing check results on {q.incomplete_rows} rows.</>}
          </p>
        )}
      </div>
      <div className="flex min-w-0 flex-col gap-2 border-t pt-3 xl:border-t-0 xl:border-l xl:pt-0 xl:pl-4">
        <h3 className="text-title">All checks must pass</h3>
        <CheckList checks={experiment.checks.map((item) => item.spec)} />
        <p className="text-caption text-muted-foreground">
          Evaluation profile v{experiment.check_profile?.version} · Same checks for every
          configuration
        </p>
      </div>
    </Card>
  );
}

export function QualityBadge({ row }: { row: ResultOut }) {
  const state = row.evaluation_state;
  if (!state) return null;
  return (
    <Badge variant={state === "passed" ? "pass" : state === "failed" ? "failed" : "neutral"}>
      {EVALUATION[state]}
    </Badge>
  );
}

export function EvaluationDetails({ row, checks }: { row: ResultOut; checks: CheckOut[] }) {
  if (!checks.length) return null;
  return (
    <section aria-label="Check results" className="flex min-w-0 flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">Quality checks</h3>
        <QualityBadge row={row} />
      </div>
      {row.status !== "succeeded" ? (
        <p className="text-label text-muted-foreground">Only successful answers are checked.</p>
      ) : (
        <ol className="divide-y border-y">
          {checks.map(({ position, spec }) => {
            const verdict = row.check_results.find((v) => v.position === position);
            const passed = verdict?.passed;
            const detail = verdict?.detail_code;
            return (
              <li key={position} className="flex flex-col gap-1 py-2 text-label">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="min-w-0 wrap-anywhere">
                    {position}. {CHECK_LABELS[spec.kind]}
                    {"expected_column" in spec && (
                      <>
                        {" "}
                        · <span className="font-data">{spec.expected_column}</span>
                      </>
                    )}
                  </span>
                  <Badge variant={passed == null ? "neutral" : passed ? "pass" : "failed"}>
                    {passed == null ? "Not evaluated" : passed ? "Passed" : "Failed"}
                  </Badge>
                </div>
                {detail && <span className="text-muted-foreground">{CHECK_DETAIL[detail]}</span>}
                {!verdict && <span className="text-muted-foreground">Missing check result.</span>}
              </li>
            );
          })}
        </ol>
      )}
      {row.output_truncated && (
        <p className="text-label text-muted-foreground">
          Only part of the answer was saved. Checks used the full answer.
        </p>
      )}
      {row.empty_truncated && (
        <p className="text-label text-muted-foreground">
          The provider reached the output limit without returning text. Checks used the empty
          answer.
        </p>
      )}
    </section>
  );
}
