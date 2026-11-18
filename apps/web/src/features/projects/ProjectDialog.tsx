import {
  ApiError,
  type ProjectOut,
  type TextLimit,
  useCreateProject,
  useUpdateProject,
} from "api-client";
import { type SyntheticEvent, useState } from "react";
import { PROJECT_MESSAGES, projectErrorMessage } from "@/shared/api/errors";
import { type TextProblem, textProblem } from "@/shared/lib/text-limit";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { closeUnlessBusy } from "@/shared/ui/close-guard";
import { Dialog, DialogContent, DialogFooter } from "@/shared/ui/dialog";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

const NAME_PROBLEM: Record<TextProblem, string> = {
  empty: PROJECT_MESSAGES.name_required,
  too_long: PROJECT_MESSAGES.name_too_long,
};

/** A refusal that means the page is out of date: the project or the role changed meanwhile. */
const STALE_CODES = new Set(["forbidden", "not_found"]);

export type ProjectNameLimits = { name: TextLimit; description: TextLimit } | undefined;

/**
 * Create a project, or rename one (`project` given). Lengths are checked before sending with the
 * limits from `GET /api/limits` (missing limits: the server decides). While the request is on its
 * way the dialog stays open, so its answer lands here. A taken name is shown at the field. A
 * refusal that means the page is out of date goes to `onStale` (the page shows it and reloads).
 * No answer at all: the list is asked again (`onChangedOrUnknown`) and the dialog says the outcome
 * is unknown; repeating is safe (a duplicate name is refused, a rename to the same name is a no-op).
 */
export function ProjectDialog({
  orgId,
  project,
  limits,
  onClose,
  onChangedOrUnknown,
  onStale,
}: {
  orgId: string;
  project?: ProjectOut;
  limits: ProjectNameLimits;
  onClose: () => void;
  onChangedOrUnknown: () => void;
  onStale: (error: unknown) => void;
}) {
  const create = useCreateProject<unknown>({ mutation: { gcTime: 0 } });
  const update = useUpdateProject<unknown>({ mutation: { gcTime: 0 } });
  const [name, setName] = useState(project?.name ?? "");
  const [description, setDescription] = useState(project?.description ?? "");
  const [nameError, setNameError] = useState<string | null>(null);
  const [descriptionError, setDescriptionError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const busy = create.isPending || update.isPending;
  const action = project === undefined ? "create" : "update";

  const callbacks = {
    onSuccess: () => {
      create.reset();
      update.reset();
      onChangedOrUnknown();
      onClose();
    },
    onError: (failure: unknown) => {
      create.reset();
      update.reset();
      if (failure instanceof TypeError) onChangedOrUnknown();
      if (failure instanceof ApiError && failure.code === "name_taken") {
        setNameError(PROJECT_MESSAGES.name_taken);
        return;
      }
      if (failure instanceof ApiError && STALE_CODES.has(failure.code)) {
        onStale(failure);
        return;
      }
      setError(projectErrorMessage(action, failure));
    },
  };

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    setError(null);
    const nameProblem = textProblem(name, limits?.name, { required: true });
    const descriptionTooLong =
      textProblem(description, limits?.description, { required: false }) !== null;
    setNameError(nameProblem === null ? null : NAME_PROBLEM[nameProblem]);
    setDescriptionError(descriptionTooLong ? PROJECT_MESSAGES.description_too_long : null);
    if (nameProblem !== null || descriptionTooLong) return;
    if (project === undefined) {
      create.mutate({ orgId, data: { name, description } }, callbacks);
    } else {
      update.mutate({ orgId, projectId: project.id, data: { name, description } }, callbacks);
    }
  };

  const close = () => {
    if (!busy) onClose();
  };

  return (
    <Dialog open onOpenChange={closeUnlessBusy(busy, close)}>
      <DialogContent
        title={project === undefined ? "New project" : `Edit ${project.name}`}
        description={
          project === undefined
            ? "A project holds the datasets you evaluate models on."
            : "Change the project's name or description."
        }
        onEscapeKeyDown={(event) => {
          if (busy) event.preventDefault();
        }}
        onInteractOutside={(event) => {
          event.preventDefault();
        }}
      >
        <form className="flex flex-col gap-4" onSubmit={submit}>
          <Field label="Name" error={nameError}>
            {(control) => (
              <Input
                {...control}
                name="name"
                autoComplete="off"
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Description" hint="Optional." error={descriptionError}>
            {(control) => (
              <Input
                {...control}
                name="description"
                autoComplete="off"
                value={description}
                onChange={(event) => {
                  setDescription(event.target.value);
                }}
              />
            )}
          </Field>
          {error !== null && <Alert variant="destructive">{error}</Alert>}
          <DialogFooter>
            <Button variant="secondary" aria-disabled={busy || undefined} onClick={close}>
              Cancel
            </Button>
            <Button type="submit" busy={busy}>
              {project === undefined ? "Create project" : "Save changes"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
