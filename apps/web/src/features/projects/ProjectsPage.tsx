import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import {
  getGetOrganizationQueryKey,
  getListProjectsQueryKey,
  type ProjectOut,
  useGetLimits,
  useListProjects,
} from "api-client";
import { useState } from "react";
import { errorMessage } from "@/shared/api/errors";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Spinner } from "@/shared/ui/spinner";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";
import { CreateProjectDialog } from "./CreateProjectDialog";

const created = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

/** Projects of the organization in the URL. Any member may create one. */
export function ProjectsPage() {
  const org = useOrg();
  const queryClient = useQueryClient();
  const projects = useListProjects<ProjectOut[], unknown>(org.id);
  const limits = useGetLimits();
  const [creating, setCreating] = useState(false);
  const names = limits.data?.names;

  return (
    <section aria-labelledby="page-heading" className="flex flex-col gap-4 p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <p className="overline-label text-muted-foreground">{org.name}</p>
          <h1 id="page-heading" className="font-heading text-headline">
            Projects
          </h1>
        </div>
        <Button
          onClick={() => {
            setCreating(true);
          }}
        >
          New project…
        </Button>
      </div>
      <ProjectsTable state={projects} />
      {creating && (
        <CreateProjectDialog
          orgId={org.id}
          limits={
            names === undefined
              ? undefined
              : { name: names.project_name, description: names.project_description }
          }
          onClose={() => {
            setCreating(false);
          }}
          onCreatedOrUnknown={() => {
            void queryClient.invalidateQueries({ queryKey: getListProjectsQueryKey(org.id) });
          }}
          onStale={() => {
            void queryClient.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
          }}
        />
      )}
    </section>
  );
}

function ProjectsTable({ state }: { state: UseQueryResult<ProjectOut[], unknown> }) {
  if (state.data === undefined) {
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
  if (state.data.length === 0) {
    return (
      <p className="text-muted-foreground">
        No projects yet. Create one to upload a dataset and evaluate models on it.
      </p>
    );
  }
  return (
    <Table aria-labelledby="page-heading">
      <TableHeader>
        <TableRow>
          <TableHead>Name</TableHead>
          <TableHead>Description</TableHead>
          <TableHead>Created</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {state.data.map((project) => (
          <TableRow key={project.id}>
            <TableCell className="font-medium">{project.name}</TableCell>
            <TableCell className="text-muted-foreground">{project.description}</TableCell>
            <TableCell className="font-data">
              {created.format(new Date(project.created_at))}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
