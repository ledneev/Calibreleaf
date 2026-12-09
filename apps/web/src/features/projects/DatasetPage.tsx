import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  type DatasetOut,
  getGetOrganizationQueryKey,
  getListDatasetItemsQueryKey,
  getListDatasetsQueryKey,
  IdentityChanged,
  type ItemsPage,
  useDeleteDataset,
  useListDatasetItems,
} from "api-client";
import { type ReactNode, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { datasetDeleteErrorMessage, errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { historySearch, projectExperimentsPath } from "@/shared/lib/experiment-history-path";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
} from "@/shared/ui/alert-dialog";
import { Button } from "@/shared/ui/button";
import { closeUnlessBusy } from "@/shared/ui/close-guard";
import { Spinner } from "@/shared/ui/spinner";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";
import { canModifyProject } from "./permissions";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/** Rows per page; the API allows up to 100. */
export const PAGE_SIZE = 50;
/** The server refused because what the page showed is out of date. */
const STALE_CODES = new Set(["forbidden", "not_found"]);

/**
 * The rows of one dataset, a page at a time. The items answer carries the dataset itself; it is
 * shown only when it is the dataset of the URL and belongs to the project of the URL (an id the
 * API would not write is not found without a request). Values are text, never markup.
 */
export function DatasetPage({ runPanel }: { runPanel?: (dataset: DatasetOut) => ReactNode }) {
  const { projectId, datasetId } = useParams();
  if (!isCanonicalUuid(projectId) || !isCanonicalUuid(datasetId)) {
    return <NotFoundPage kind="dataset" />;
  }
  // Another dataset starts at its first page.
  return (
    <Dataset key={datasetId} projectId={projectId} datasetId={datasetId} runPanel={runPanel} />
  );
}

/**
 * `runPanel`: what the router puts between the header and the rows (the run form of the
 * experiments feature), given only after the dataset was checked to be the one of the URL.
 */
function Dataset({
  projectId,
  datasetId,
  runPanel,
}: {
  projectId: string;
  datasetId: string;
  runPanel: ((dataset: DatasetOut) => ReactNode) | undefined;
}) {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [offset, setOffset] = useState(0);
  const page = useListDatasetItems<ItemsPage, unknown>(
    org.id,
    datasetId,
    { offset, limit: PAGE_SIZE },
    {
      query: {
        // A dataset never changes after upload (ADR-0005): a page seen once is not asked again.
        staleTime: Infinity,
        // The previous page stays while the next one loads, for this dataset only.
        placeholderData: (previous) => (previous?.dataset.id === datasetId ? previous : undefined),
      },
    },
  );
  const remove = useDeleteDataset<unknown>({ mutation: { gcTime: 0 } });
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<unknown>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const projectPath = `/orgs/${org.id}/projects/${projectId}`;
  const { error } = page;

  if (error instanceof ApiError && error.status === 404) return <NotFoundPage kind="dataset" />;
  if (page.data === undefined) {
    if (page.isPending || (error instanceof ApiError && error.status === 401)) {
      return <Loading />;
    }
    if (error instanceof IdentityChanged) return <Loading />;
    return (
      <div className={PAGE_PADDING}>
        <Alert variant="destructive">
          <span>{errorMessage(error)}</span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              void page.refetch();
            }}
          >
            Try again
          </Button>
        </Alert>
      </div>
    );
  }
  const { dataset, items } = page.data;
  if (dataset.id !== datasetId || dataset.project_id !== projectId) {
    return <NotFoundPage kind="dataset" />;
  }

  const confirmDelete = () => {
    setDeleteError(null);
    remove.mutate(
      { orgId: org.id, datasetId },
      {
        onSuccess: () => {
          remove.reset();
          // Leave first, then forget: the items query must not be removed while observed.
          void Promise.resolve(navigate(projectPath, { replace: true })).then(() => {
            queryClient.removeQueries({ queryKey: getListDatasetItemsQueryKey(org.id, datasetId) });
            void queryClient.invalidateQueries({
              queryKey: getListDatasetsQueryKey(org.id, projectId),
            });
          });
        },
        onError: (failure) => {
          remove.reset();
          setDeleteError(failure);
          if (failure instanceof ApiError && STALE_CODES.has(failure.code)) {
            void queryClient.invalidateQueries({
              queryKey: getGetOrganizationQueryKey(org.id),
            });
            void queryClient.invalidateQueries({
              queryKey: getListDatasetsQueryKey(org.id, projectId),
            });
          }
        },
      },
    );
  };

  const last = Math.min(offset + items.length, dataset.row_count);
  return (
    <section
      aria-labelledby="page-heading"
      className={cn("flex min-w-0 flex-col gap-4", PAGE_PADDING)}
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <Link
            to={projectPath}
            className="self-start text-label text-primary-text underline underline-offset-2"
          >
            Back to the project
          </Link>
          <h1
            id="page-heading"
            ref={heading}
            tabIndex={-1}
            className="font-heading text-headline outline-none"
          >
            {dataset.name}
          </h1>
        </div>
        {canModifyProject(org.role, dataset.created_by, me) && (
          <Button
            variant="secondary"
            onClick={() => {
              setDeleteError(null);
              setDeleting(true);
            }}
          >
            Delete dataset…
          </Button>
        )}
      </div>

      <Link
        to={projectExperimentsPath(org.id, projectId) + historySearch({ dataset_id: dataset.id })}
        className="self-start text-label text-primary-text underline underline-offset-2"
      >
        View experiments
      </Link>
      {runPanel?.(dataset)}

      {/* Columns are the user's own data and can be many: this table alone scrolls sideways,
          the page does not (mobile design 3a). Focusable so the keyboard can scroll it. */}
      <div
        role="region"
        aria-label="Rows preview, scrolls sideways"
        tabIndex={0}
        className="overflow-x-auto focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      >
        <Table aria-labelledby="page-heading">
          <TableHeader>
            <TableRow>
              <TableHead>#</TableHead>
              {dataset.columns.map((column) => (
                <TableHead key={column}>{column}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item, index) => (
              <TableRow key={offset + index}>
                <TableCell className="font-data text-muted-foreground">
                  {offset + index + 1}
                </TableCell>
                {dataset.columns.map((column) => (
                  <TableCell key={column} className="max-w-80 align-top whitespace-pre-wrap">
                    {/* Own fields only: "constructor" must not show Object.prototype's. */}
                    <Value value={Object.hasOwn(item, column) ? item[column] : undefined} />
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      {dataset.row_count <= PAGE_SIZE ? (
        <p className="text-label text-muted-foreground" aria-live="polite">
          {`Rows ${String(items.length === 0 ? 0 : offset + 1)}–${String(last)} of ${String(dataset.row_count)}`}
        </p>
      ) : (
        <nav aria-label="Pages" className="flex flex-wrap items-center gap-3">
          <Button
            variant="secondary"
            size="sm"
            aria-disabled={offset === 0 || undefined}
            onClick={() => {
              if (offset > 0) setOffset(Math.max(0, offset - PAGE_SIZE));
            }}
          >
            Previous
          </Button>
          <p className="text-label text-muted-foreground" aria-live="polite">
            {`Rows ${String(items.length === 0 ? 0 : offset + 1)}–${String(last)} of ${String(dataset.row_count)}`}
          </p>
          <Button
            variant="secondary"
            size="sm"
            aria-disabled={last >= dataset.row_count || undefined}
            busy={page.isFetching && page.isPlaceholderData}
            onClick={() => {
              if (last < dataset.row_count) setOffset(offset + PAGE_SIZE);
            }}
          >
            Next
          </Button>
        </nav>
      )}

      <AlertDialog
        open={deleting}
        onOpenChange={closeUnlessBusy(remove.isPending, () => {
          setDeleting(false);
          setDeleteError(null);
        })}
      >
        {deleting && (
          <AlertDialogContent
            title={`Delete ${dataset.name}?`}
            description="Its rows are deleted with it. This cannot be undone."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
            }}
          >
            {deleteError !== null && (
              <Alert variant="destructive">{datasetDeleteErrorMessage(deleteError)}</Alert>
            )}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={remove.isPending || undefined} />
              <AlertDialogDestructive busy={remove.isPending} onClick={confirmDelete}>
                Delete dataset
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </section>
  );
}

/** A cell's value as text: a missing field and null look different from an empty string. */
function Value({ value }: { value: string | number | boolean | null | undefined }) {
  if (value === undefined) return <span className="text-muted-foreground">—</span>;
  if (value === null) return <span className="font-data text-muted-foreground">null</span>;
  if (typeof value === "string") return <>{value}</>;
  return <span className="font-data">{String(value)}</span>;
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
