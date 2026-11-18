import { ApiError, type TextLimit, useCreateProject } from "api-client";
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

/**
 * Create a project. Lengths are checked before sending with the limits from `GET /api/limits`
 * (missing limits: the server decides). While the request is on its way the dialog stays open, so
 * its answer lands here. A refusal that means the page is out of date (the organization is gone)
 * goes to `onStale`. No answer at all: the list is asked again, a repeat is safe (a duplicate name
 * is refused).
 */
export function CreateProjectDialog({
  orgId,
  limits,
  onClose,
  onCreatedOrUnknown,
  onStale,
}: {
  orgId: string;
  limits: { name: TextLimit; description: TextLimit } | undefined;
  onClose: () => void;
  onCreatedOrUnknown: () => void;
  onStale: () => void;
}) {
  const create = useCreateProject<unknown>({ mutation: { gcTime: 0 } });
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [descriptionError, setDescriptionError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const busy = create.isPending;

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    setError(null);
    const nameProblem = textProblem(name, limits?.name, { required: true });
    const descriptionTooLong =
      textProblem(description, limits?.description, { required: false }) !== null;
    setNameError(nameProblem === null ? null : NAME_PROBLEM[nameProblem]);
    setDescriptionError(descriptionTooLong ? PROJECT_MESSAGES.description_too_long : null);
    if (nameProblem !== null || descriptionTooLong) return;
    create.mutate(
      { orgId, data: { name, description } },
      {
        onSuccess: () => {
          create.reset();
          onCreatedOrUnknown();
          onClose();
        },
        onError: (failure) => {
          create.reset();
          if (failure instanceof TypeError) onCreatedOrUnknown();
          if (failure instanceof ApiError && failure.code === "name_taken") {
            setNameError(PROJECT_MESSAGES.name_taken);
            return;
          }
          if (failure instanceof ApiError && failure.code === "not_found") onStale();
          setError(projectErrorMessage(failure));
        },
      },
    );
  };

  const close = () => {
    if (!busy) onClose();
  };

  return (
    <Dialog open onOpenChange={closeUnlessBusy(busy, close)}>
      <DialogContent
        title="New project"
        description="A project holds the datasets you evaluate models on."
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
              Create project
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
