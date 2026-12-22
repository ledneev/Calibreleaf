import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  cancelExperiment,
  type CellOut,
  type CheckOut,
  type ExperimentOut,
  getListProjectExperimentsQueryKey,
  getGetBudgetQueryKey,
  getGetOrganizationQueryKey,
  getListExperimentResultsQueryKey,
  IdentityChanged,
  type ResultOut,
  type ResultsPage,
  useListExperimentResults,
} from "api-client";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { historyReturn } from "@/shared/lib/experiment-history-path";
import { cn } from "@/shared/lib/cn";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { PAGE_PADDING } from "@/shared/layout/page-padding";
import { useOrg } from "@/shared/org/org-context";
import { useOrgRequest } from "@/shared/org/use-org-request";
import { Alert } from "@/shared/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
} from "@/shared/ui/alert-dialog";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { closeUnlessBusy } from "@/shared/ui/close-guard";
import { Progress } from "@/shared/ui/progress";
import { Spinner } from "@/shared/ui/spinner";
import {
  FROM_MD,
  HEADER_FROM_MD,
  MAIN_CELL,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableMeta,
  TableRow,
} from "@/shared/ui/table";
import { ResultDetails } from "./ResultDetails";
import { QualitySummary, QualityBadge } from "./Quality";
import { ComparisonTable, Latency } from "./ComparisonTable";
import { readView, viewParams } from "./comparison-search";
import { RowCost, RunFinance, TotalFinance } from "./RunFinance";
import { usage } from "./usage";
import { canCancel } from "./permissions";
import {
  cellLabel,
  CELL_ERROR,
  EXPERIMENT_STATUS,
  isStoppable,
  isTerminal,
  POLL_MS,
  RESULT_ERROR,
  RESULT_STATUS,
  UNKNOWN_ROW,
} from "./status";
import { EXPERIMENT_MESSAGES } from "./messages";
import { noAnswer, REQUEST_TIMEOUT_MS } from "./use-run";

/** Rows per page; the API allows up to 100. */
export const PAGE_SIZE = 50;

/**
 * One run: its status and rows, polled while they can change (ADR-0006, ADR-0008 section 10).
 * One request brings both, so the status and the rows on screen never disagree. Model output is
 * untrusted text: shown as text only (ADR-0008 section 2).
 */
export function ExperimentPage() {
  const { experimentId } = useParams();
  const { id, role } = useOrg();
  const user = useSessionData()?.user.id;
  if (!isCanonicalUuid(experimentId)) return <NotFoundPage kind="experiment" />;
  return (
    <Experiment key={JSON.stringify([id, role, user, experimentId])} experimentId={experimentId} />
  );
}

function Experiment({ experimentId }: { experimentId: string }) {
  const org = useOrg();
  const [params, setParams] = useSearchParams();
  const state: unknown = useLocation().state;
  const requested = params.get("cell") ?? undefined;
  const valid = requested === undefined || isCanonicalUuid(requested);
  const position = Number(params.get("offset"));
  const offset =
    Number.isSafeInteger(position) &&
    position > 0 &&
    position <= 2147483647 &&
    position % PAGE_SIZE === 0
      ? position
      : 0;
  function show(id: string | undefined, at: number) {
    const next = new URLSearchParams(params);
    if (id) next.set("cell", id);
    else next.delete("cell");
    if (at) next.set("offset", String(at));
    else next.delete("offset");
    setParams(next, { replace: true, preventScrollReset: true, state });
  }
  const page = useListExperimentResults<ResultsPage, unknown>(
    org.id,
    experimentId,
    { offset, limit: PAGE_SIZE, cell_id: requested },
    {
      query: {
        enabled: valid,
        refetchInterval: (query) =>
          isTerminal(query.state.data?.experiment.status) ? false : POLL_MS,
        placeholderData: (previous) =>
          previous?.experiment.id === experimentId ? previous : undefined,
      },
    },
  );
  const cache = useQueryClient();
  // Scope confirmation to the mounted identity, organization and experiment.
  // A denial invalidates every cached page, including successes under a different key.
  const [confirmed, setConfirmed] = useState(false);
  const current =
    page.isSuccess &&
    page.isFetchedAfterMount &&
    page.fetchStatus === "idle" &&
    !page.isPlaceholderData &&
    page.data.offset === offset;
  const refused =
    page.error instanceof ApiError && (page.error.status === 403 || page.error.status === 404);
  if (confirmed && refused) setConfirmed(false);
  if (!confirmed && current) setConfirmed(true);
  const run = confirmed ? page.data?.experiment : undefined;
  const project = run?.project_id;
  const open = run?.open_reservations;
  const priced = run?.cells.some((c) => c.provider !== "fake");
  const terminal = isTerminal(run?.status);
  useEffect(() => {
    if (!project) return;
    if (priced) void cache.invalidateQueries({ queryKey: getGetBudgetQueryKey(org.id) });
    void cache.invalidateQueries({ queryKey: getListProjectExperimentsQueryKey(org.id, project) });
  }, [cache, org.id, priced, project, terminal, open]);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusCell = useRef<{ id: string; trigger: Element | null } | null>(null);
  useLayoutEffect(() => {
    if (
      focusCell.current &&
      !page.isPlaceholderData &&
      page.data?.selected_cell_id === focusCell.current.id &&
      !page.error
    ) {
      if (document.activeElement === focusCell.current.trigger) heading.current?.focus();
      focusCell.current = null;
    }
  }, [page.data, page.isPlaceholderData, page.error, requested]);
  const { error } = page;
  if (error instanceof IdentityChanged || (error instanceof ApiError && error.status === 401))
    return <Loading />;

  if (!valid || (requested && error instanceof ApiError && error.status === 404))
    return (
      <div className={PAGE_PADDING}>
        <Alert variant="destructive">
          Configuration unavailable.
          <Button
            variant="secondary"
            onClick={() => {
              show(undefined, 0);
            }}
          >
            Open experiment
          </Button>
        </Alert>
      </div>
    );

  if (error instanceof ApiError && error.status === 404) return <NotFoundPage kind="experiment" />;
  if (page.data === undefined) {
    if (page.isPending) return <Loading />;
    return (
      <div className={PAGE_PADDING}>
        <Alert variant="destructive">
          <span>{errorMessage(error)}</span>
          <Button variant="secondary" size="sm" onClick={() => void page.refetch()}>
            Try again
          </Button>
        </Alert>
      </div>
    );
  }
  const { experiment, items } = page.data;
  const cell = experiment.cells.find((c) => c.id === (requested ?? page.data.selected_cell_id));
  if (
    experiment.id !== experimentId ||
    !cell ||
    (!page.isPlaceholderData && cell.id !== page.data.selected_cell_id)
  )
    return <NotFoundPage kind="experiment" />;
  if (page.isSuccess && !page.isPlaceholderData && page.data.offset !== offset) {
    return (
      <Alert variant="destructive">
        Unexpected response page.
        <Button variant="secondary" onClick={() => void page.refetch()}>
          Try again
        </Button>
      </Alert>
    );
  }
  if (!confirmed) {
    if (!error) return <Loading />;
    // Retain pending Stop feedback without displaying private data from the cache.
    return (
      <section className={PAGE_PADDING}>
        <Header experiment={experiment} restricted onStopped={() => void page.refetch()} />
        {refused && <Alert variant="destructive">{errorMessage(error)}</Alert>}
        <Alert role="status">{EXPERIMENT_MESSAGES.status_stale}</Alert>
        <Button variant="secondary" onClick={() => void page.refetch()}>
          Try again
        </Button>
      </section>
    );
  }
  const multi = experiment.cell_count > 1;
  const materialized = Object.values(cell.counts).reduce((n, count) => n + count, 0);
  const incompletePage =
    current &&
    (items.length !== Math.max(0, Math.min(PAGE_SIZE, materialized - offset)) ||
      items.some((item, index) => item.item_idx !== offset + index));
  const switching = page.isPlaceholderData && cell.id !== page.data.selected_cell_id;

  return (
    <section
      aria-labelledby="page-heading"
      className={cn("flex min-w-0 flex-col gap-4", PAGE_PADDING)}
    >
      <Header experiment={experiment} onStopped={() => void page.refetch()} />
      {page.isRefetchError && <Alert role="status">{EXPERIMENT_MESSAGES.status_stale}</Alert>}
      {incompletePage && (
        <Alert role="status">Incomplete response page. Reload to verify these results.</Alert>
      )}
      {multi && (
        <ComparisonTable
          page={page.data}
          selected={cell}
          current={current && !incompletePage}
          view={readView(params, experiment.cells)}
          change={(view) => {
            setParams(viewParams(params, view), { replace: true, preventScrollReset: true, state });
          }}
          choose={(id) => {
            if (id === cell.id && !page.isPlaceholderData) heading.current?.focus();
            else {
              focusCell.current = { id, trigger: document.activeElement };
              show(id, id === cell.id ? offset : 0);
            }
          }}
        />
      )}
      {multi && priced && <TotalFinance run={experiment} />}
      {multi ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 tabIndex={-1} ref={heading} className="text-title wrap-anywhere">
            {cell.provider} / {cellLabel(cell)}
          </h2>
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              (
                document.getElementById("rows-" + cell.id) ??
                document.getElementById("comparison-heading")
              )?.focus()
            }
          >
            Back to comparison
          </Button>
        </div>
      ) : (
        <div className="text-label">
          Successful call p50 · <Latency page={page.data} cell={cell} />
        </div>
      )}
      <QualitySummary cell={cell} experiment={experiment} />
      {priced && <RunFinance cell={cell} terminal={isTerminal(cell.status)} />}
      {switching ? (
        <Loading />
      ) : (
        <Rows
          key={cell.id}
          checks={experiment.checks}
          cell={cell}
          items={items}
          offset={page.data.offset}
          requestedOffset={offset}
          onPage={(at) => {
            show(requested, at);
          }}
        />
      )}
    </section>
  );
}

function Header({
  experiment,
  onStopped,
  restricted,
}: {
  experiment: ExperimentOut;
  onStopped: () => void;
  restricted?: boolean;
}) {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const queryClient = useQueryClient();
  const request = useOrgRequest();
  const pending = useRef(false);
  const stopButton = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [stopping, setStopping] = useState(false);
  const [stopError, setStopError] = useState<unknown>(null);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const cancel = useMutation<ExperimentOut, unknown, AbortSignal>({
    gcTime: 0,
    mutationFn: (signal) =>
      cancelExperiment(org.id, experiment.id, {
        signal,
        retryCsrf: false,
      }),
  });
  const status = EXPERIMENT_STATUS[experiment.status];
  const counts = experiment.counts;
  const finished = experiment.resolved_rows;
  const first = experiment.cells[0];
  const historyLocation = historyReturn(useLocation().state, org.id, experiment.project_id);
  const datasetPath = `/orgs/${org.id}/projects/${experiment.project_id}/datasets/${experiment.dataset_id}`;
  const refresh = () =>
    queryClient.invalidateQueries({
      queryKey: getListExperimentResultsQueryKey(org.id, experiment.id),
    });

  const confirmStop = () => {
    if (pending.current) return;
    const scope = request();
    if (!scope.current()) return;
    pending.current = true;
    setStopError(null);
    setUnconfirmed(false);
    cancel.mutate(AbortSignal.any([scope.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]), {
      onSuccess: () => {
        pending.current = false;
        if (!scope.current()) return;
        cancel.reset();
        if (first?.provider !== "fake") {
          void queryClient.invalidateQueries({ queryKey: getGetBudgetQueryKey(org.id) });
        }
        setStopping(false);
        void refresh();
      },
      onError: (failure) => {
        pending.current = false;
        if (!scope.current()) return;
        cancel.reset();
        if (
          noAnswer(failure) ||
          (failure instanceof ApiError &&
            (failure.status >= 500 || failure.code === "invalid_response"))
        ) {
          // The cancel may have happened: the next answer of the page shows what is true.
          setStopping(false);
          setUnconfirmed(true);
          onStopped();
          return;
        }
        setStopError(failure);
        if (
          failure instanceof ApiError &&
          (failure.code === "forbidden" || failure.code === "not_found")
        ) {
          void queryClient.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
          void refresh();
        }
      },
    });
  };

  if (restricted)
    return unconfirmed ? (
      <Alert role="status">{EXPERIMENT_MESSAGES.cancel_unconfirmed}</Alert>
    ) : null;

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <Link
              to={historyLocation}
              className="text-label text-primary-text underline underline-offset-2"
            >
              Back to experiments
            </Link>
            <Link
              to={datasetPath}
              className="text-label text-primary-text underline underline-offset-2"
            >
              Back to the dataset
            </Link>
          </div>
          <h1
            id="page-heading"
            ref={heading}
            tabIndex={-1}
            className="font-heading text-headline wrap-anywhere focus-visible:outline-2 focus-visible:outline-ring"
          >
            {experiment.name}
          </h1>
          <div className="flex flex-wrap items-center gap-2 text-label text-muted-foreground">
            <Badge role="status" variant={status.variant}>
              {status.label}
            </Badge>
            <span className="font-data wrap-anywhere">
              {experiment.cell
                ? experiment.cell.provider + " / " + experiment.cell.model
                : String(experiment.cell_count) +
                  " configurations · " +
                  String(experiment.dataset_rows) +
                  (experiment.dataset_rows === 1 ? " row each" : " rows each")}
            </span>
            <span>·</span>
            <span>{`Max output ${String(first?.max_output_tokens)} tokens`}</span>
          </div>
        </div>
        {isStoppable(experiment.status) && canCancel(org.role, experiment.created_by, me) && (
          <Button
            ref={stopButton}
            variant="secondary"
            onClick={() => {
              setStopError(null);
              setStopping(true);
            }}
          >
            Stop run…
          </Button>
        )}
      </div>

      <div className="flex flex-col gap-1.5">
        <Progress
          value={experiment.total === 0 ? 0 : (finished / experiment.total) * 100}
          label="Run progress"
        />
        <p className="text-label text-muted-foreground" aria-live="polite">
          {`${String(finished)} of ${String(experiment.total)} rows resolved`}
          {experiment.cell_count > 1 && " · " + String(counts.succeeded ?? 0) + " succeeded"}
          {!!counts.cancelled && " · " + String(counts.cancelled) + " cancelled"}
          {!!counts.not_run && " · " + String(counts.not_run) + " not run"}
          {!!experiment.unstarted_rows &&
            " · " + String(experiment.unstarted_rows) + " never started"}
        </p>
      </div>

      {experiment.cell?.error_code && (
        <Alert variant="destructive" role="status">
          {CELL_ERROR[experiment.cell.error_code]}
        </Alert>
      )}
      {unconfirmed && isStoppable(experiment.status) && (
        <Alert role="status">{EXPERIMENT_MESSAGES.cancel_unconfirmed}</Alert>
      )}

      <AlertDialog
        open={stopping}
        onOpenChange={closeUnlessBusy(cancel.isPending, () => {
          setStopping(false);
          setStopError(null);
        })}
      >
        {stopping && (
          <AlertDialogContent
            title={`Stop ${experiment.name}?`}
            description={
              "Stop all configurations? Already authorized requests may still run. Saved results and costs will remain."
            }
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              (stopButton.current ?? heading.current)?.focus();
            }}
          >
            {stopError !== null && (
              <Alert variant="destructive">{stopErrorMessage(stopError)}</Alert>
            )}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={cancel.isPending || undefined} />
              <AlertDialogDestructive busy={cancel.isPending} onClick={confirmStop}>
                Stop run
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </>
  );
}

function stopErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === "forbidden") return EXPERIMENT_MESSAGES.forbidden;
  if (error instanceof ApiError && error.code === "not_found") return EXPERIMENT_MESSAGES.not_found;
  return errorMessage(error);
}

function Rows({
  checks,
  cell,
  items,
  offset,
  requestedOffset,
  onPage,
}: {
  checks: CheckOut[];
  cell: CellOut;
  items: ResultOut[];
  offset: number;
  requestedOffset: number;
  onPage: (offset: number) => void;
}) {
  const priced = cell.provider !== "fake";
  const pages = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    // The table can grow by 50 rows above this control when a page arrives.
    if (pages.current?.contains(document.activeElement)) {
      pages.current.scrollIntoView({ block: "center" });
    }
  }, [offset, requestedOffset]);
  const shown = Object.values(cell.counts).reduce((sum, n) => sum + n, 0);
  if (shown === 0) {
    const text =
      cell.status === "queued"
        ? EXPERIMENT_MESSAGES.waiting
        : cell.status === "cancelled"
          ? EXPERIMENT_MESSAGES.cancelled_before_start
          : EXPERIMENT_MESSAGES.no_rows;
    return <p className="text-muted-foreground">{text}</p>;
  }
  if (offset >= shown)
    return (
      <Button
        variant="secondary"
        onClick={() => {
          onPage(0);
        }}
      >
        Show first rows
      </Button>
    );
  // Keep the focused page controls mounted while hiding the previous answers.
  const loadingMore = offset !== requestedOffset;
  const last = offset + items.length;
  return (
    <>
      <Table aria-label="Rows" className="md:table-fixed">
        <TableHeader className={HEADER_FROM_MD}>
          <TableRow>
            <TableHead className="w-14">#</TableHead>
            <TableHead className={cn("w-36", priced && FROM_MD)}>Status</TableHead>
            <TableHead>Answer</TableHead>
            <TableHead className={cn(FROM_MD, "w-32")}>Tokens in / out</TableHead>
            <TableHead className={cn(FROM_MD, "w-28")}>Latency</TableHead>
            {priced && <TableHead className={cn(FROM_MD, "w-40 xl:w-52")}>Nominal cost</TableHead>}
          </TableRow>
        </TableHeader>
        <TableBody>
          {!loadingMore &&
            items.map((row) => (
              <Row key={row.item_idx} row={row} priced={priced} checks={checks} />
            ))}
        </TableBody>
      </Table>
      {shown > PAGE_SIZE && (
        <nav ref={pages} aria-label="Pages" className="flex flex-wrap items-center gap-3">
          <Button
            variant="secondary"
            size="sm"
            aria-disabled={loadingMore || offset === 0 || undefined}
            busy={requestedOffset < offset}
            onClick={() => {
              if (!loadingMore && offset > 0) onPage(Math.max(0, offset - PAGE_SIZE));
            }}
          >
            Previous
          </Button>
          <p role="status" className="text-label text-muted-foreground">
            {loadingMore
              ? "Loading rows…"
              : `Rows ${String(offset + 1)}–${String(last)} of ${String(shown)}`}
          </p>
          <Button
            variant="secondary"
            size="sm"
            aria-disabled={loadingMore || last >= shown || undefined}
            busy={requestedOffset > offset}
            onClick={() => {
              if (!loadingMore && last < shown) onPage(offset + PAGE_SIZE);
            }}
          >
            Next
          </Button>
        </nav>
      )}
    </>
  );
}

function Row({ row, priced, checks }: { row: ResultOut; priced: boolean; checks: CheckOut[] }) {
  const status = RESULT_STATUS[row.status];
  const tokens =
    row.input_tokens === null && row.output_tokens === null
      ? priced
        ? "Unavailable"
        : "—"
      : `${usage(row.input_tokens)} / ${usage(row.output_tokens)}`;
  const latency = row.latency_ms === null ? "—" : `${String(row.latency_ms)} ms`;
  const problem =
    row.error_code !== null
      ? RESULT_ERROR[row.error_code]
      : row.status === "unknown"
        ? UNKNOWN_ROW
        : null;
  return (
    <TableRow>
      <TableCell className="align-top font-data text-muted-foreground">
        {row.item_idx + 1}
      </TableCell>
      <TableCell className={cn("align-top", priced && FROM_MD)}>
        <div className="flex flex-wrap gap-1">
          <Badge variant={status.variant}>{status.label}</Badge>
          <QualityBadge row={row} />
        </div>
      </TableCell>
      <TableCell className={cn(MAIN_CELL, "align-top")}>
        {priced && (
          <div className="mb-1 flex flex-wrap gap-1 md:hidden">
            <Badge variant={status.variant}>{status.label}</Badge>
            <QualityBadge row={row} />
          </div>
        )}
        {row.output_text !== null && (
          <span className="line-clamp-3 whitespace-pre-wrap">{row.output_text}</span>
        )}
        {row.empty_truncated && (
          <span className="block text-caption text-muted-foreground">
            Empty answer at the output limit.
          </span>
        )}
        {row.output_truncated && (
          <span className="block text-caption text-muted-foreground">Answer cut for storage.</span>
        )}
        {problem !== null && <span className="block text-caption text-destructive">{problem}</span>}
        <TableMeta values={[`Tokens ${tokens}`, latency]} />
        {(priced || checks.length > 0) && (
          <div className="flex flex-col items-start gap-1">
            {priced && (
              <div className="text-caption md:hidden">
                <RowCost row={row} />
              </div>
            )}
            <ResultDetails row={row} checks={checks} priced={priced} />
          </div>
        )}
      </TableCell>
      <TableCell className={cn(FROM_MD, "align-top font-data")}>{tokens}</TableCell>
      <TableCell className={cn(FROM_MD, "align-top font-data")}>{latency}</TableCell>
      {priced && (
        <TableCell className={cn(FROM_MD, "align-top")}>
          <RowCost row={row} />
        </TableCell>
      )}
    </TableRow>
  );
}

function Loading() {
  return (
    <div
      aria-busy="true"
      className={cn("flex items-center gap-2 text-label text-muted-foreground", PAGE_PADDING)}
    >
      <Spinner />
      <span>Loading…</span>
    </div>
  );
}
