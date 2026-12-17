import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  type ExperimentListItem,
  type ExperimentListPage,
  getGetOrganizationQueryKey,
  IdentityChanged,
  type ListProjectExperimentsParams,
  useGetLimits,
  useGetProject,
  useListDatasets,
  useListProjectExperiments,
} from "api-client";
import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { PAGE_PADDING } from "@/shared/layout/page-padding";
import { ProjectSections } from "@/shared/layout/ProjectSections";
import { cn } from "@/shared/lib/cn";
import { historyParams, historySearch, projectPath } from "@/shared/lib/experiment-history-path";
import { usd } from "@/shared/lib/format-usd";
import { normalizedText, textProblem } from "@/shared/lib/text-limit";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { Select } from "@/shared/ui/select";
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
import { EXPERIMENT_STATUS } from "./status";

const HISTORY_POLL_MS = 15_000;
const created = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });

function isActiveRun({ status }: ExperimentListItem): boolean {
  return status === "queued" || status === "running" || status === "cancelling";
}

function lostAccess(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 403 || error.status === 404);
}

export function ExperimentHistoryPage() {
  const { projectId } = useParams();
  const { id, role } = useOrg();
  const user = useSessionData()?.user.id;
  if (!isCanonicalUuid(projectId)) return <NotFoundPage kind="project" />;
  return (
    <ExperimentHistory key={JSON.stringify([id, role, user, projectId])} projectId={projectId} />
  );
}

function ExperimentHistory({ projectId }: { projectId: string }) {
  const { id: orgId } = useOrg();
  const [search, setSearch] = useSearchParams();
  const params = historyParams(search);
  const scopeQuery = historySearch(params);
  const project = useGetProject(orgId, projectId);
  const history = useListProjectExperiments<ExperimentListPage, unknown>(orgId, projectId, params, {
    query: {
      gcTime: 0,
      refetchInterval: (query) =>
        query.state.error === null && query.state.data?.items.some(isActiveRun)
          ? HISTORY_POLL_MS
          : false,
      refetchIntervalInBackground: false,
    },
  });
  const denied = lostAccess(history.error) || lostAccess(project.error);
  const cache = useQueryClient();
  useEffect(() => {
    if (denied) {
      void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(orgId) });
    }
  }, [cache, denied, orgId]);

  const heading = useRef<HTMLHeadingElement>(null);
  const filters = { status: params.status, dataset_id: params.dataset_id, q: params.q };
  const change = (next: ListProjectExperimentsParams) => {
    setSearch(historySearch(next));
  };
  const first = () => {
    change(filters);
    heading.current?.focus();
  };
  const error = project.error ?? history.error;
  const sessionGone =
    error instanceof IdentityChanged || (error instanceof ApiError && error.status === 401);
  if (denied || (project.data !== undefined && project.data.id !== projectId)) {
    return <NotFoundPage kind="project" />;
  }
  if (sessionGone) return <Spinner />;

  const paged = params.after !== undefined || params.before !== undefined;
  const filtered = Boolean(params.status || params.dataset_id || params.q);
  const items = history.data?.items;
  const pageError = paged && error instanceof ApiError && error.status === 422;
  const datasetLink = projectPath(orgId, projectId);

  return (
    <section
      aria-labelledby="history-heading"
      className={cn("flex min-w-0 flex-col gap-4", PAGE_PADDING)}
    >
      <div className="flex flex-col gap-1">
        <Link
          to={`/orgs/${orgId}/projects`}
          className="self-start text-label text-primary-text underline underline-offset-2"
        >
          All projects
        </Link>
        {project.data && <p className="text-muted-foreground wrap-anywhere">{project.data.name}</p>}
        <h1 id="history-heading" ref={heading} tabIndex={-1} className="font-heading text-headline">
          Experiments
        </h1>
      </div>
      <ProjectSections orgId={orgId} projectId={projectId} />
      <HistoryFilters orgId={orgId} projectId={projectId} filters={filters} change={change} />
      {error !== null && (
        <Alert variant="destructive">
          <span>
            {pageError ? "This history page is no longer available." : errorMessage(error)}
          </span>
          <Button
            size="sm"
            variant="secondary"
            onClick={
              pageError
                ? first
                : () => {
                    if (project.error !== null) void project.refetch();
                    if (history.error !== null) void history.refetch();
                  }
            }
          >
            {pageError ? "First page" : "Try again"}
          </Button>
        </Alert>
      )}
      {items === undefined && error === null && (
        <p role="status" className="flex items-center gap-2 text-muted-foreground">
          <Spinner /> Loading experiments…
        </p>
      )}
      {items?.length === 0 && error === null && (
        <div className="flex flex-col items-start gap-2">
          <p role="status" className="text-muted-foreground">
            {paged
              ? "No experiments on this page."
              : filtered
                ? "No matching experiments."
                : "No experiments yet."}
          </p>
          {paged ? (
            <Button variant="secondary" onClick={first}>
              First page
            </Button>
          ) : filtered ? (
            <Button
              variant="secondary"
              onClick={() => {
                change({});
                heading.current?.focus();
              }}
            >
              Clear filters
            </Button>
          ) : (
            <Button asChild>
              <Link to={datasetLink}>Choose a dataset</Link>
            </Button>
          )}
        </div>
      )}
      {items !== undefined && items.length > 0 && !pageError && (
        <>
          <HistoryTable items={items} orgId={orgId} projectId={projectId} query={scopeQuery} />
          {(history.data?.prev_cursor || history.data?.next_cursor) && (
            <nav aria-label="Experiment pages" className="flex flex-wrap gap-2">
              {(["prev", "next"] as const).map((direction) => {
                const cursor =
                  direction === "prev" ? history.data.prev_cursor : history.data.next_cursor;
                return (
                  <Button
                    key={direction}
                    size="sm"
                    variant="secondary"
                    disabled={!cursor}
                    onClick={() => {
                      if (!cursor) return;
                      change({ ...filters, [direction === "prev" ? "before" : "after"]: cursor });
                      heading.current?.focus();
                    }}
                  >
                    {direction === "prev" ? "Previous page" : "Next page"}
                  </Button>
                );
              })}
            </nav>
          )}
        </>
      )}
    </section>
  );
}

function HistoryFilters({
  orgId,
  projectId,
  filters,
  change,
}: {
  orgId: string;
  projectId: string;
  filters: ListProjectExperimentsParams;
  change: (params: ListProjectExperimentsParams) => void;
}) {
  const datasets = useListDatasets(orgId, projectId);
  const limits = useGetLimits();
  const committed = filters.q ?? "";
  const [edit, setEdit] = useState<{ base: string; value: string; invalid: boolean }>();
  const currentEdit = edit?.base === committed ? edit : undefined;
  const draft = currentEdit?.value ?? committed;
  const problem = currentEdit?.invalid ?? false;
  const options = lostAccess(datasets.error) ? undefined : datasets.data;
  return (
    <form
      aria-label="Experiment filters"
      className="flex flex-wrap items-end gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        const q = normalizedText(draft);
        const invalid =
          textProblem(q, limits.data?.names.project_name, { required: false }) !== null;
        if (invalid) {
          setEdit({ base: committed, value: draft, invalid });
        } else {
          setEdit(undefined);
          change({ ...filters, q: q || undefined });
        }
      }}
    >
      <div className="flex min-w-0 grow items-end gap-2 sm:grow-0">
        <label className="flex min-w-0 grow flex-col gap-1 text-label">
          Search by name
          <Input
            type="search"
            value={draft}
            aria-invalid={problem || undefined}
            aria-describedby={problem ? "history-search-problem" : undefined}
            onChange={(event) => {
              setEdit({ base: committed, value: event.currentTarget.value, invalid: false });
            }}
          />
        </label>
        <Button type="submit" variant="secondary">
          Search
        </Button>
      </div>
      <div className="flex min-w-0 flex-col gap-1">
        <Label htmlFor="history-status">Status</Label>
        <Select
          id="history-status"
          value={filters.status ?? ""}
          onChange={(event) => {
            change({
              ...filters,
              status: (event.currentTarget.value ||
                undefined) as ListProjectExperimentsParams["status"],
            });
          }}
        >
          <option value="">All statuses</option>
          {Object.entries(EXPERIMENT_STATUS).map(([key, { label }]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex min-w-0 max-w-64 flex-col gap-1">
        <Label htmlFor="history-dataset">Dataset</Label>
        <Select
          id="history-dataset"
          disabled={options === undefined && !filters.dataset_id}
          value={filters.dataset_id ?? ""}
          onChange={(event) => {
            change({ ...filters, dataset_id: event.currentTarget.value || undefined });
          }}
        >
          <option value="">All datasets</option>
          {filters.dataset_id && !options?.some(({ id }) => id === filters.dataset_id) && (
            <option value={filters.dataset_id}>Selected dataset</option>
          )}
          {options?.map(({ id, name }) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </Select>
      </div>
      {datasets.isPending && (
        <p role="status" className="text-label">
          Loading datasets?
        </p>
      )}
      {datasets.error !== null && (
        <Alert variant="destructive" className="w-full">
          <span>{errorMessage(datasets.error)}</span>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => {
              void datasets.refetch();
            }}
          >
            Retry datasets
          </Button>
        </Alert>
      )}
      {problem && (
        <p id="history-search-problem" className="w-full text-label text-destructive">
          Search text is too long.
        </p>
      )}
    </form>
  );
}

const NOMINAL_BASIS = {
  fake: "Fake",
  zero: "Zero cost",
  measured: "Measured",
  estimated: "Estimated",
  mixed: "Measured + estimated",
};

function nominalLabel(item: ExperimentListItem): [string, string | undefined] {
  const cost = item.cost;
  if (cost.state === "unknown") return ["Cost unavailable", undefined];
  if (cost.state === "pending") return ["Cost pending", undefined];
  const description = [
    NOMINAL_BASIS[cost.state],
    isActiveRun(item) && cost.state !== "fake" ? "Recorded so far" : "",
    cost.has_unavailable_cost ? "Partial cost" : "",
  ].filter(Boolean);
  return [usd(cost.nominal_usd), description.join(" · ")];
}

function HistoryTable({
  items,
  orgId,
  projectId,
  query,
}: {
  items: ExperimentListItem[];
  orgId: string;
  projectId: string;
  query: string;
}) {
  return (
    <Table aria-label="Experiments">
      <TableHeader className={HEADER_FROM_MD}>
        <TableRow>
          <TableHead>Experiment</TableHead>
          {["Status", "Created", "Author", "Rows resolved", "Nominal cost"].map((label) => (
            <TableHead key={label} className={FROM_MD}>
              {label}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => {
          const status = EXPERIMENT_STATUS[item.status];
          const author =
            item.author.label ??
            {
              self: "You",
              member: "Member",
              former_member: "Former member",
              unknown: "Unknown author",
            }[item.author.kind];
          const date = created.format(new Date(item.created_at));
          const rows = `${String(item.resolved_rows)} / ${String(item.total_rows)}`;
          const [amount, basis] = nominalLabel(item);
          return (
            <TableRow key={item.id}>
              <TableCell className={MAIN_CELL}>
                <Link
                  to={`/orgs/${orgId}/experiments/${item.id}`}
                  state={{ historyOrg: orgId, historyProject: projectId, historyQuery: query }}
                  className="font-medium text-primary-text underline underline-offset-2"
                >
                  {item.name}
                </Link>
                <div className="text-caption text-muted-foreground">
                  {item.dataset_name} ·{" "}
                  {item.cell_count === 1 ? (
                    <>
                      {item.provider} / {item.model}
                    </>
                  ) : (
                    <>
                      {item.model_count} models × {item.version_count} versions ·{" "}
                      {item.models
                        .slice(0, 2)
                        .map((m) => m.model)
                        .join(", ")}
                      {item.models.length > 2 && " +" + String(item.models.length - 2)}
                    </>
                  )}
                  {item.unstarted_rows > 0 &&
                    " · " + String(item.unstarted_rows) + " never started"}
                  {item.open_reservations > 0 &&
                    " · " + String(item.open_reservations) + " open reservations"}
                </div>
                <div className="mt-1 md:hidden">
                  <Badge variant={status.variant}>{status.label}</Badge>
                </div>
                <TableMeta
                  values={[
                    date,
                    author,
                    `${rows} rows resolved`,
                    [amount, basis].filter(Boolean).join(" · "),
                  ]}
                />
              </TableCell>
              <TableCell className={FROM_MD}>
                <Badge variant={status.variant}>{status.label}</Badge>
              </TableCell>
              <TableCell className={cn(FROM_MD, "font-data")}>
                <time dateTime={item.created_at}>{date}</time>
              </TableCell>
              <TableCell className={cn(FROM_MD, MAIN_CELL)}>{author}</TableCell>
              <TableCell className={cn(FROM_MD, "font-data")}>{rows}</TableCell>
              <TableCell className={cn(FROM_MD, MAIN_CELL)}>
                <span className="font-data">{amount}</span>
                {basis && <div className="text-caption text-muted-foreground">{basis}</div>}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
