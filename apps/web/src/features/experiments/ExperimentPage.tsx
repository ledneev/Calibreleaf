import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  cancelExperiment,
  type ExperimentOut,
  getGetOrganizationQueryKey,
  getListExperimentResultsQueryKey,
  IdentityChanged,
  type ResultOut,
  type ResultsPage,
  useListExperimentResults,
} from "api-client";
import { useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { cn } from "@/shared/lib/cn";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { PAGE_PADDING } from "@/shared/layout/page-padding";
import { useOrg } from "@/shared/org/org-context";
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
import { canCancel } from "./permissions";
import {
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
  if (!isCanonicalUuid(experimentId)) return <NotFoundPage kind="experiment" />;
  return <Experiment key={experimentId} experimentId={experimentId} />;
}

function Experiment({ experimentId }: { experimentId: string }) {
  const org = useOrg();
  const [offset, setOffset] = useState(0);
  const page = useListExperimentResults<ResultsPage, unknown>(
    org.id,
    experimentId,
    { offset, limit: PAGE_SIZE },
    {
      query: {
        refetchInterval: (query) =>
          isTerminal(query.state.data?.experiment.status) ? false : POLL_MS,
        placeholderData: (previous) =>
          previous?.experiment.id === experimentId ? previous : undefined,
      },
    },
  );
  const { error } = page;

  if (error instanceof ApiError && error.status === 404) return <NotFoundPage kind="experiment" />;
  if (page.data === undefined) {
    if (page.isPending || (error instanceof ApiError && error.status === 401)) return <Loading />;
    if (error instanceof IdentityChanged) return <Loading />;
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
  if (experiment.id !== experimentId) return <NotFoundPage kind="experiment" />;

  return (
    <section
      aria-labelledby="page-heading"
      className={cn("flex min-w-0 flex-col gap-4", PAGE_PADDING)}
    >
      <Header experiment={experiment} onStopped={() => void page.refetch()} />
      {page.isRefetchError && <Alert role="status">{EXPERIMENT_MESSAGES.status_stale}</Alert>}
      <Rows
        experiment={experiment}
        items={items}
        offset={offset}
        loadingMore={page.isFetching && page.isPlaceholderData}
        onPage={setOffset}
      />
    </section>
  );
}

function Header({ experiment, onStopped }: { experiment: ExperimentOut; onStopped: () => void }) {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const queryClient = useQueryClient();
  const heading = useRef<HTMLHeadingElement>(null);
  const [stopping, setStopping] = useState(false);
  const [stopError, setStopError] = useState<unknown>(null);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const cancel = useMutation<ExperimentOut>({
    gcTime: 0,
    mutationFn: () =>
      cancelExperiment(org.id, experiment.id, { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) }),
  });
  const status = EXPERIMENT_STATUS[experiment.status];
  const counts = experiment.counts;
  const finished =
    (counts.succeeded ?? 0) +
    (counts.failed ?? 0) +
    (counts.unknown ?? 0) +
    (counts.cancelled ?? 0) +
    (counts.not_run ?? 0);
  const datasetPath = `/orgs/${org.id}/projects/${experiment.project_id}/datasets/${experiment.dataset_id}`;
  const refresh = () =>
    queryClient.invalidateQueries({
      queryKey: getListExperimentResultsQueryKey(org.id, experiment.id),
    });

  const confirmStop = () => {
    setStopError(null);
    setUnconfirmed(false);
    cancel.mutate(undefined, {
      onSuccess: () => {
        cancel.reset();
        setStopping(false);
        void refresh();
      },
      onError: (failure) => {
        cancel.reset();
        if (noAnswer(failure)) {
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

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <Link
            to={datasetPath}
            className="self-start text-label text-primary-text underline underline-offset-2"
          >
            Back to the dataset
          </Link>
          <h1
            id="page-heading"
            ref={heading}
            tabIndex={-1}
            className="font-heading text-headline wrap-anywhere outline-none"
          >
            {experiment.name}
          </h1>
          <div className="flex flex-wrap items-center gap-2 text-label text-muted-foreground">
            <Badge role="status" variant={status.variant}>
              {status.label}
            </Badge>
            <span className="font-data">
              {experiment.cell.provider} / {experiment.cell.model}
            </span>
            <span>·</span>
            <span>{`Max output ${String(experiment.cell.max_output_tokens)} tokens`}</span>
          </div>
        </div>
        {isStoppable(experiment.status) && canCancel(org.role, experiment.created_by, me) && (
          <Button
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
          {`${String(finished)} of ${String(experiment.total)} rows finished`}
        </p>
      </div>

      {experiment.cell.error_code !== null && (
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
            description="Rows already sent finish; the others are not run. Results so far stay."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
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
  experiment,
  items,
  offset,
  loadingMore,
  onPage,
}: {
  experiment: ExperimentOut;
  items: ResultOut[];
  offset: number;
  loadingMore: boolean;
  onPage: (offset: number) => void;
}) {
  const shown = Object.values(experiment.counts).reduce((sum, n) => sum + n, 0);
  if (shown === 0) {
    const text =
      experiment.status === "queued"
        ? EXPERIMENT_MESSAGES.waiting
        : experiment.status === "cancelled"
          ? EXPERIMENT_MESSAGES.cancelled_before_start
          : EXPERIMENT_MESSAGES.no_rows;
    return <p className="text-muted-foreground">{text}</p>;
  }
  const last = offset + items.length;
  return (
    <>
      <Table aria-label="Rows" className="md:table-fixed">
        <TableHeader className={HEADER_FROM_MD}>
          <TableRow>
            <TableHead className="w-14">#</TableHead>
            <TableHead className="w-36">Status</TableHead>
            <TableHead>Answer</TableHead>
            <TableHead className={cn(FROM_MD, "w-32")}>Tokens in / out</TableHead>
            <TableHead className={cn(FROM_MD, "w-28")}>Latency</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((row) => (
            <Row key={row.item_idx} row={row} />
          ))}
        </TableBody>
      </Table>
      {shown > PAGE_SIZE && (
        <nav aria-label="Pages" className="flex flex-wrap items-center gap-3">
          <Button
            variant="secondary"
            size="sm"
            aria-disabled={offset === 0 || undefined}
            onClick={() => {
              if (offset > 0) onPage(Math.max(0, offset - PAGE_SIZE));
            }}
          >
            Previous
          </Button>
          <p className="text-label text-muted-foreground">
            {`Rows ${String(offset + 1)}–${String(last)} of ${String(shown)}`}
          </p>
          <Button
            variant="secondary"
            size="sm"
            aria-disabled={last >= shown || undefined}
            busy={loadingMore}
            onClick={() => {
              if (last < shown) onPage(offset + PAGE_SIZE);
            }}
          >
            Next
          </Button>
        </nav>
      )}
    </>
  );
}

function Row({ row }: { row: ResultOut }) {
  const status = RESULT_STATUS[row.status];
  const tokens =
    row.input_tokens === null
      ? "—"
      : `${String(row.input_tokens)} / ${String(row.output_tokens ?? 0)}`;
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
      <TableCell className="align-top">
        <Badge variant={status.variant}>{status.label}</Badge>
      </TableCell>
      <TableCell className={cn(MAIN_CELL, "align-top")}>
        {row.output_text !== null && (
          <span className="line-clamp-3 whitespace-pre-wrap">{row.output_text}</span>
        )}
        {row.output_truncated && (
          <span className="block text-caption text-muted-foreground">Answer cut for storage.</span>
        )}
        {problem !== null && <span className="block text-caption text-destructive">{problem}</span>}
        <TableMeta values={[`Tokens ${tokens}`, latency]} />
      </TableCell>
      <TableCell className={cn(FROM_MD, "align-top font-data")}>{tokens}</TableCell>
      <TableCell className={cn(FROM_MD, "align-top font-data")}>{latency}</TableCell>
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
