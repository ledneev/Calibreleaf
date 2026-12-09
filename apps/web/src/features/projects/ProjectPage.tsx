import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  type DatasetOut,
  getGetProjectQueryKey,
  getListDatasetsQueryKey,
  IdentityChanged,
  type MemberOut,
  type ProjectOut,
  useGetLimits,
  useGetProject,
  useListDatasets,
  useListMembers,
} from "api-client";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { DATASET_MESSAGES, errorMessage } from "@/shared/api/errors";
import { ProjectSections } from "@/shared/layout/ProjectSections";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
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
import { UploadDatasetDialog, type UploadLimits } from "./UploadDatasetDialog";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

const created = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

/**
 * One project of the organization in the URL, with its datasets. Like the organization guard: an
 * id the API would not write is not found without a request; a 404 is not found; an answer for
 * another id is never shown under this address.
 */
export function ProjectPage() {
  const { projectId } = useParams();
  if (!isCanonicalUuid(projectId)) return <NotFoundPage kind="project" />;
  return <Project projectId={projectId} />;
}

function Project({ projectId }: { projectId: string }) {
  const org = useOrg();
  const project = useGetProject<ProjectOut, unknown>(org.id, projectId);
  const { error } = project;

  if (error instanceof ApiError && error.status === 404) return <NotFoundPage kind="project" />;
  // The session ended or changed: the session guard above takes over (as in RequireMembership).
  const sessionGone =
    (error instanceof ApiError && error.status === 401) || error instanceof IdentityChanged;
  if (project.data === undefined) {
    if (sessionGone) return <Spinner />;
    return (
      <div className={PAGE_PADDING}>
        <Loaded state={project} />
      </div>
    );
  }
  if (project.data.id !== projectId) return <NotFoundPage kind="project" />;
  return (
    <section aria-labelledby="page-heading" className={cn("flex flex-col gap-4", PAGE_PADDING)}>
      <div className="flex flex-col gap-1">
        <Link
          to={`/orgs/${org.id}/projects`}
          className="self-start text-label text-primary-text underline underline-offset-2"
        >
          All projects
        </Link>
        <h1 id="page-heading" className="font-heading text-headline">
          {project.data.name}
        </h1>
        {project.data.description !== "" && (
          <p className="text-muted-foreground">{project.data.description}</p>
        )}
      </div>
      <ProjectSections orgId={org.id} projectId={projectId} />
      <Datasets orgId={org.id} projectId={projectId} />
    </section>
  );
}

function Datasets({ orgId, projectId }: { orgId: string; projectId: string }) {
  const datasets = useListDatasets<DatasetOut[], unknown>(orgId, projectId);
  // Authors by id: the datasets answer carries only the id (any member may list the members).
  const members = useListMembers<MemberOut[], unknown>(orgId);
  const queryClient = useQueryClient();
  const limits = useGetLimits();
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const uploadLimits: UploadLimits =
    limits.data === undefined
      ? undefined
      : {
          dataset: limits.data.dataset,
          column: limits.data.names.column_name,
          name: limits.data.names.dataset_name,
        };
  const reloadList = () => {
    void queryClient.invalidateQueries({ queryKey: getListDatasetsQueryKey(orgId, projectId) });
  };
  const author = (id: string | null): string => {
    if (members.data === undefined) return "…";
    return members.data.find((m) => m.user_id === id)?.email ?? "Former member";
  };

  return (
    <section aria-labelledby="datasets-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="datasets-heading" className="text-title font-semibold">
          Datasets
        </h2>
        <Button
          onClick={() => {
            setNotice(null);
            setUploading(true);
          }}
        >
          Upload dataset…
        </Button>
      </div>
      {notice !== null && <Alert>{notice}</Alert>}
      {datasets.data === undefined ? (
        <Loaded state={datasets} />
      ) : datasets.data.length === 0 ? (
        <p className="text-muted-foreground">
          No datasets yet. Upload a JSON or JSONL file with the examples to evaluate.
        </p>
      ) : (
        <Table aria-labelledby="datasets-heading">
          <TableHeader className={HEADER_FROM_MD}>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead className={FROM_MD}>Rows</TableHead>
              <TableHead className={FROM_MD}>Columns</TableHead>
              <TableHead className={FROM_MD}>Added by</TableHead>
              <TableHead className={FROM_MD}>Created</TableHead>
              <TableHead>
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {datasets.data.map((dataset) => (
              <TableRow key={dataset.id}>
                <TableCell className={cn("font-medium", MAIN_CELL)}>
                  <Link
                    to={`datasets/${dataset.id}`}
                    className="text-primary-text underline underline-offset-2"
                  >
                    {dataset.name}
                  </Link>
                  <TableMeta
                    values={[
                      `${String(dataset.row_count)} rows`,
                      `${String(dataset.columns.length)} columns`,
                      `Added by ${author(dataset.created_by)}`,
                      `Created ${created.format(new Date(dataset.created_at))}`,
                    ]}
                  />
                </TableCell>
                <TableCell className={cn("font-data", FROM_MD)}>{dataset.row_count}</TableCell>
                <TableCell className={cn("font-data", FROM_MD)}>{dataset.columns.length}</TableCell>
                <TableCell className={FROM_MD}>{author(dataset.created_by)}</TableCell>
                <TableCell className={cn("font-data", FROM_MD)}>
                  {created.format(new Date(dataset.created_at))}
                </TableCell>
                <TableCell className="text-right">
                  <Button asChild size="sm" variant="secondary">
                    <Link to={"datasets/" + dataset.id} aria-label={"Open " + dataset.name}>
                      Open
                    </Link>
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {uploading && (
        <UploadDatasetDialog
          orgId={orgId}
          projectId={projectId}
          limits={uploadLimits}
          onClose={() => {
            setUploading(false);
          }}
          onUploaded={reloadList}
          onStopped={() => {
            setNotice(DATASET_MESSAGES.unconfirmed);
            reloadList();
          }}
          onProjectGone={() => {
            // The project page asks again and shows not found.
            void queryClient.invalidateQueries({
              queryKey: getGetProjectQueryKey(orgId, projectId),
            });
          }}
        />
      )}
    </section>
  );
}

/** Loading, or an error with a retry, for a query without data yet. */
function Loaded({ state }: { state: UseQueryResult<unknown, unknown> }) {
  if (state.isPending) {
    return (
      <div aria-busy="true" className="flex items-center gap-2 text-label text-muted-foreground">
        <Spinner />
        <span>Loading…</span>
      </div>
    );
  }
  return (
    <Alert variant="destructive">
      <span>{errorMessage(state.error)}</span>
      <Button
        variant="secondary"
        size="sm"
        onClick={() => {
          void state.refetch();
        }}
      >
        Try again
      </Button>
    </Alert>
  );
}
