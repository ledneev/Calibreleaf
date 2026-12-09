import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  getGetOrganizationQueryKey,
  getListProjectsQueryKey,
  type ProjectOut,
  type Role,
  useDeleteProject,
  useGetLimits,
  useListProjects,
} from "api-client";
import { useRef, useState } from "react";
import { Link } from "react-router";
import { errorMessage, projectErrorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { normalizedText } from "@/shared/lib/text-limit";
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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { blockOpeningWhile } from "@/shared/ui/menu-trigger";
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
import { canModifyProject } from "./permissions";
import { ProjectDialog, type ProjectNameLimits } from "./ProjectDialog";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/** The server refused because what the page showed is out of date (the project, the role). */
const STALE_CODES = new Set(["forbidden", "not_found"]);

const created = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

type Editing = { kind: "create" } | { kind: "edit"; project: ProjectOut };

/**
 * Projects of the organization in the URL. Any member creates one; the author or an admin/owner
 * edits and deletes it (permissions.ts). A refusal anyway (the role or the project changed
 * meanwhile) shows a text on the page and reloads the list and the organization, so the actions
 * follow the fresh state.
 */
export function ProjectsPage() {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const queryClient = useQueryClient();
  const projects = useListProjects<ProjectOut[], unknown>(org.id);
  const limits = useGetLimits();
  const remove = useDeleteProject<unknown>({ mutation: { gcTime: 0 } });
  const [editing, setEditing] = useState<Editing | null>(null);
  const [deleting, setDeleting] = useState<ProjectOut | null>(null);
  const [confirmName, setConfirmName] = useState("");
  const [deleteError, setDeleteError] = useState<unknown>(null);
  const [pageNotice, setPageNotice] = useState<string | null>(null);
  // Where focus goes when a dialog opened from a row menu closes: the menu item is gone by then.
  const heading = useRef<HTMLHeadingElement>(null);
  const names = limits.data?.names;
  const nameLimits: ProjectNameLimits =
    names === undefined
      ? undefined
      : { name: names.project_name, description: names.project_description };

  const reloadList = () => {
    void queryClient.invalidateQueries({ queryKey: getListProjectsQueryKey(org.id) });
  };
  const reloadAfterRefusal = (error: unknown) => {
    reloadList();
    if (error instanceof ApiError && STALE_CODES.has(error.code)) {
      void queryClient.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
    }
  };

  const confirmDelete = () => {
    if (deleting === null) return;
    setDeleteError(null);
    remove.mutate(
      { orgId: org.id, projectId: deleting.id },
      {
        onSuccess: () => {
          remove.reset();
          setDeleting(null);
          reloadList();
        },
        onError: (error) => {
          remove.reset();
          setDeleteError(error);
          reloadAfterRefusal(error);
        },
      },
    );
  };

  const nameMatches = deleting !== null && normalizedText(confirmName) === deleting.name;

  return (
    <section aria-labelledby="page-heading" className={cn("flex flex-col gap-4", PAGE_PADDING)}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <p className="overline-label text-muted-foreground">{org.name}</p>
          <h1
            id="page-heading"
            ref={heading}
            tabIndex={-1}
            className="font-heading text-headline outline-none"
          >
            Projects
          </h1>
        </div>
        <Button
          onClick={() => {
            setPageNotice(null);
            setEditing({ kind: "create" });
          }}
        >
          New project…
        </Button>
      </div>
      {pageNotice !== null && <Alert variant="destructive">{pageNotice}</Alert>}
      <ProjectsTable
        state={projects}
        role={org.role}
        me={me}
        // One delete observer for the page: no row menu opens while a delete is on its way.
        menusBlocked={remove.isPending}
        onEdit={(project) => {
          setPageNotice(null);
          setEditing({ kind: "edit", project });
        }}
        onDelete={(project) => {
          setPageNotice(null);
          setDeleteError(null);
          setConfirmName("");
          setDeleting(project);
        }}
      />
      {editing !== null && (
        <ProjectDialog
          orgId={org.id}
          project={editing.kind === "edit" ? editing.project : undefined}
          limits={nameLimits}
          onClose={() => {
            setEditing(null);
          }}
          onChangedOrUnknown={reloadList}
          onStale={(error) => {
            setEditing(null);
            setPageNotice(
              projectErrorMessage(editing.kind === "edit" ? "update" : "create", error),
            );
            reloadAfterRefusal(error);
          }}
        />
      )}
      <AlertDialog
        open={deleting !== null}
        onOpenChange={closeUnlessBusy(remove.isPending, () => {
          setDeleting(null);
          setDeleteError(null);
        })}
      >
        {deleting !== null && (
          <AlertDialogContent
            title={`Delete ${deleting.name}?`}
            description="Its datasets are deleted with it. This cannot be undone."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
            }}
          >
            <form
              className="flex flex-col gap-4"
              onSubmit={(event) => {
                event.preventDefault();
                if (nameMatches) confirmDelete();
              }}
            >
              <Field label="Type the project's name to confirm">
                {(control) => (
                  <Input
                    {...control}
                    name="confirm-name"
                    autoComplete="off"
                    value={confirmName}
                    onChange={(event) => {
                      setConfirmName(event.target.value);
                    }}
                  />
                )}
              </Field>
              {deleteError !== null && (
                <Alert variant="destructive">{projectErrorMessage("delete", deleteError)}</Alert>
              )}
              <AlertDialogFooter>
                <AlertDialogCancel aria-disabled={remove.isPending || undefined} />
                {/* Submits the form (also on Enter in the field); busy swallows the click. */}
                <AlertDialogDestructive
                  type="submit"
                  busy={remove.isPending}
                  aria-disabled={remove.isPending || !nameMatches || undefined}
                >
                  Delete project
                </AlertDialogDestructive>
              </AlertDialogFooter>
            </form>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </section>
  );
}

function ProjectsTable({
  state,
  role,
  me,
  menusBlocked,
  onEdit,
  onDelete,
}: {
  state: UseQueryResult<ProjectOut[], unknown>;
  role: Role;
  me: string | undefined;
  menusBlocked: boolean;
  onEdit: (project: ProjectOut) => void;
  onDelete: (project: ProjectOut) => void;
}) {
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
      <TableHeader className={HEADER_FROM_MD}>
        <TableRow>
          <TableHead>Name</TableHead>
          <TableHead className={FROM_MD}>Description</TableHead>
          <TableHead className={FROM_MD}>Created</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {state.data.map((project) => (
          <TableRow key={project.id}>
            <TableCell className={cn("font-medium", MAIN_CELL)}>
              <Link to={project.id} className="text-primary-text underline underline-offset-2">
                {project.name}
              </Link>
              <TableMeta
                values={[
                  ...(project.description ? [project.description] : []),
                  `Created ${created.format(new Date(project.created_at))}`,
                ]}
              />
            </TableCell>
            <TableCell className={cn("text-muted-foreground", FROM_MD)}>
              {project.description}
            </TableCell>
            <TableCell className={cn("font-data", FROM_MD)}>
              {created.format(new Date(project.created_at))}
            </TableCell>
            <TableCell className="text-right">
              <div className="flex flex-wrap justify-end gap-1">
                <Button asChild size="sm" variant="secondary">
                  <Link to={project.id} aria-label={"Open " + project.name}>
                    Open
                  </Link>
                </Button>
                {canModifyProject(role, project.created_by, me) && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild {...blockOpeningWhile(menusBlocked)}>
                      <Button variant="ghost" size="sm" aria-label={`Actions for ${project.name}`}>
                        Actions ▾
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent>
                      <DropdownMenuItem
                        onSelect={() => {
                          onEdit(project);
                        }}
                      >
                        Edit…
                      </DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem
                        destructive
                        onSelect={() => {
                          onDelete(project);
                        }}
                      >
                        Delete project…
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </div>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
