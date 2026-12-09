import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  getGetOrganizationQueryKey,
  ReauthenticationCancelled,
  setBudget,
  type PoolSet,
  type Summary,
  useGetBudget,
} from "api-client";
import { useRef, useState, type SyntheticEvent } from "react";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { PAGE_PADDING } from "@/shared/layout/page-padding";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { cn } from "@/shared/lib/cn";
import { usd } from "@/shared/lib/format-usd";
import { useOrg } from "@/shared/org/org-context";
import { useOrgRequest } from "@/shared/org/use-org-request";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Card } from "@/shared/ui/card";
import { closeUnlessBusy } from "@/shared/ui/close-guard";
import { Dialog, DialogContent, DialogFooter } from "@/shared/ui/dialog";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Spinner } from "@/shared/ui/spinner";

export function BudgetPage() {
  const { id, role } = useOrg();
  const user = useSessionData()?.user.id;
  return <Budget key={JSON.stringify([id, role, user])} />;
}

function Budget() {
  const org = useOrg();
  const query = useGetBudget(org.id);
  const cache = useQueryClient();
  const request = useOrgRequest();
  const [dialog, setDialog] = useState(false);
  const [amount, setAmount] = useState("");
  const [problem, setProblem] = useState("");
  const [notice, setNotice] = useState("");
  const [ambiguous, setAmbiguous] = useState<PoolSet | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const edit = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const data = query.data;
  const denied = query.error instanceof ApiError && query.error.status === 404;
  if (denied) return <NotFoundPage />;

  const canEdit = org.role !== "member";
  const checkingPool = ambiguous !== null && query.fetchStatus !== "idle";
  const poolRefreshFailed = ambiguous !== null && query.isError;
  const available = usd(data?.available_usd);
  const deficit = available.startsWith("−");

  const save = async (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pending.current || !canEdit || checkingPool || poolRefreshFailed) return;
    if (!/^(0|[1-9]\d{0,11})(\.\d{1,12})?$/.test(amount)) {
      setProblem(
        "Enter a nonnegative USD amount with up to 12 digits before and after the decimal point.",
      );
      return;
    }
    const scope = request();
    if (!scope.current()) return;
    const body = ambiguous ?? { operation_id: crypto.randomUUID(), amount_usd: amount };
    pending.current = true;
    setBusy(true);
    setProblem("");
    try {
      const result = await setBudget(org.id, body, { signal: scope.signal, retryCsrf: false });
      if (!scope.current()) return;
      await query.refetch();
      if (!scope.current()) return;
      setNotice(
        result.operation_revision < result.summary.pool_revision
          ? "The change was recorded, and the pool has since changed."
          : "Budget pool saved.",
      );
      setAmbiguous(null);
      setDialog(false);
    } catch (error) {
      if (!scope.current()) return;
      if (error instanceof ReauthenticationCancelled) return;
      if (error instanceof ApiError && (error.status === 403 || error.status === 404)) {
        setDialog(false);
        setAmbiguous(null);
        setNotice(errorMessage(error));
        void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
        void query.refetch();
      } else if (
        error instanceof TypeError ||
        (error instanceof ApiError && (error.status >= 500 || error.code === "invalid_response"))
      ) {
        setAmbiguous(body);
        setProblem(
          "Save could not be confirmed. Review the current pool before retrying the original change.",
        );
        void query.refetch();
      } else {
        setProblem(
          error instanceof ApiError && error.code === "budget_insufficient"
            ? "This reduction would leave the organization with an internal budget deficit."
            : errorMessage(error),
        );
        void query.refetch();
      }
    } finally {
      pending.current = false;
      if (scope.current()) setBusy(false);
    }
  };

  return (
    <section
      aria-labelledby="budget-title"
      className={cn("flex min-w-0 flex-col gap-4", PAGE_PADDING)}
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 id="budget-title" ref={heading} tabIndex={-1} className="font-heading text-headline">
            Organization budget
          </h1>
          <p className="text-muted-foreground">
            BenchPress internal budget. Groq billing is separate.
          </p>
        </div>
        {canEdit && data && !query.isError && (
          <Button
            ref={edit}
            onClick={() => {
              setAmount(usd(data.pool_total_usd).slice(1));
              setProblem("");
              setNotice("");
              setAmbiguous(null);
              setDialog(true);
            }}
          >
            Change budget pool
          </Button>
        )}
      </div>
      {notice && <Alert role="status">{notice}</Alert>}
      {query.isPending && (
        <p className="flex items-center gap-2" aria-busy="true">
          <Spinner />
          Loading budget…
        </p>
      )}
      {query.isError && (
        <Alert variant={data ? "info" : "destructive"} role="status">
          <span>
            {data ? "The displayed budget may be out of date." : errorMessage(query.error)}
          </span>
          <Button variant="secondary" size="sm" onClick={() => void query.refetch()}>
            Refresh budget
          </Button>
        </Alert>
      )}
      {data && (
        <>
          <Card className="flex flex-col gap-2 p-4">
            <h2 className="overline-label">{deficit ? "Budget deficit" : "Available budget"}</h2>
            <p
              className={cn("font-data text-display wrap-anywhere", deficit && "text-destructive")}
            >
              {available}
            </p>
            {data.pool_revision === 0 && (
              <p className="text-muted-foreground">No budget pool has been set.</p>
            )}
            {deficit && (
              <p>
                This shortfall affects the internal budget.{" "}
                {canEdit
                  ? "Increase the pool before a new Groq run."
                  : "Ask an organization admin to increase the pool."}
              </p>
            )}
          </Card>
          <BudgetBreakdown data={data} />
        </>
      )}
      <Dialog
        open={dialog && canEdit}
        onOpenChange={closeUnlessBusy(busy, () => {
          setDialog(false);
        })}
      >
        {dialog && canEdit && (
          <DialogContent
            title="Change budget pool"
            description="Set the total pool amount for this organization."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              (edit.current ?? heading.current)?.focus();
            }}
          >
            <form onSubmit={(event) => void save(event)} className="flex flex-col gap-4">
              <Field label="Total pool in USD" error={problem || undefined}>
                {(props) => (
                  <Input
                    {...props}
                    inputMode="decimal"
                    value={amount}
                    readOnly={busy || ambiguous !== null}
                    onChange={(event) => {
                      setAmount(event.target.value);
                      setProblem("");
                    }}
                  />
                )}
              </Field>
              {ambiguous && (
                <Alert role="status" className="flex-col items-start">
                  {checkingPool
                    ? "Checking the current pool…"
                    : poolRefreshFailed
                      ? "Could not refresh the pool. Last known amount " +
                        usd(data?.pool_total_usd) +
                        "."
                      : "Current pool " +
                        usd(data?.pool_total_usd) +
                        ". Retrying may replace a newer pool if the original change was never recorded."}
                  {poolRefreshFailed && (
                    <Button
                      variant="secondary"
                      busy={checkingPool}
                      onClick={() => void query.refetch()}
                    >
                      Refresh pool
                    </Button>
                  )}
                </Alert>
              )}
              <DialogFooter>
                <Button
                  variant="secondary"
                  aria-disabled={busy || undefined}
                  onClick={() => {
                    if (!busy) setDialog(false);
                  }}
                >
                  {ambiguous ? "Dismiss" : "Cancel"}
                </Button>
                <Button
                  type="submit"
                  busy={busy || checkingPool}
                  aria-disabled={busy || checkingPool || poolRefreshFailed || undefined}
                >
                  {ambiguous ? "Retry original change" : "Save budget"}
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        )}
      </Dialog>
    </section>
  );
}

function BudgetBreakdown({ data }: { data: Summary }) {
  const amounts = [
    ["Budget pool", data.pool_total_usd],
    ["Reserved for open runs", data.open_reserved_usd],
    ["Measured spend", data.measured_actual_usd],
    ["Estimated spend", data.estimated_actual_usd],
  ] as const;
  return (
    <>
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {amounts.map(([label, amount]) => (
          <div className="min-w-0 rounded-md border border-border bg-card p-4" key={label}>
            <dt className="text-label text-muted-foreground">{label}</dt>
            <dd className="font-data text-title wrap-anywhere">{usd(amount)}</dd>
          </div>
        ))}
      </dl>
      <Card className="p-4">
        <details>
          <summary className="min-h-11 w-fit cursor-pointer content-center text-primary-text lg:min-h-7">
            Budget details
          </summary>
          <dl className="mt-2 grid gap-3 sm:grid-cols-3">
            <div>
              <dt>Pending estimates</dt>
              <dd className="font-data">{usd(data.pending_estimated_usd)}</dd>
            </div>
            <div>
              <dt>Unknown outcomes with estimated cost</dt>
              <dd className="font-data">{data.unknown_count}</dd>
            </div>
            <div>
              <dt>Failed outcomes with estimated cost</dt>
              <dd className="font-data">{data.failed_estimated_count}</dd>
            </div>
          </dl>
        </details>
      </Card>
    </>
  );
}
