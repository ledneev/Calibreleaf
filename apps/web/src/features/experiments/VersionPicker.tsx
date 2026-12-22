import { type ComponentProps, type RefObject, useRef, useState } from "react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogFooter,
  AlertDialogDestructive,
  AlertDialogTrigger,
} from "@/shared/ui/alert-dialog";
import { errorMessage } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Checkbox } from "@/shared/ui/checkbox";
import { fieldSummary } from "./template";
import { versionLabel, type useVersions } from "./use-versions";

export function VersionPicker({
  versions: v,
  locked,
  columns,
}: {
  versions: ReturnType<typeof useVersions>;
  locked: boolean;
  columns: string[];
}) {
  const rows = v.list.data?.items ?? [];
  const other = v.selected.filter((item) => !rows.some((r) => r.id === item.id));
  return (
    <fieldset className="flex min-w-0 flex-col gap-2">
      <legend className="mb-1 text-label font-medium">
        Saved versions · {v.selected.length} selected
      </legend>
      {v.list.isPending && (
        <p className="text-label text-muted-foreground" aria-busy="true">
          Loading versions…
        </p>
      )}
      {v.list.isError && (
        <Alert variant="destructive">
          <span>{errorMessage(v.list.error)}</span>
          <Button type="button" size="sm" variant="secondary" onClick={() => void v.list.refetch()}>
            Reload versions
          </Button>
        </Alert>
      )}
      {v.list.isSuccess && !rows.length && !v.offset && (
        <p className="text-label text-muted-foreground">
          Save a prompt here to start a version history.
        </p>
      )}
      {(rows.length > 0 || other.length > 0) && (
        <ul className="divide-y rounded-md border">
          {[...other, ...rows].map((item) => {
            const checked = v.selected.some((s) => s.id === item.id);
            const missing = item.variables.filter((c) => !columns.includes(c));
            return (
              <li
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-1 px-2 py-1.5"
              >
                <Checkbox
                  checked={checked}
                  className="min-w-0 flex-1 [&>input]:shrink-0"
                  disabled={locked || (!checked && missing.length > 0)}
                  onChange={() => {
                    v.toggle(item);
                  }}
                  label={
                    <span className="min-w-0 wrap-anywhere">
                      <span className="block font-medium">{versionLabel(item)}</span>
                      <span className="block">{fieldSummary(item.variables)}</span>
                      <span className="block text-caption text-muted-foreground">
                        {new Date(item.created_at).toLocaleDateString()}{" "}
                        {missing.length > 0 && " · Missing columns " + missing.join(", ")}
                      </span>
                    </span>
                  }
                />
                <ReplaceDraft
                  editor={v.editor}
                  dirty={v.dirty}
                  aria-label={"Open " + versionLabel(item)}
                  busy={v.busy === item.id}
                  disabled={locked && v.busy !== item.id}
                  action={() => {
                    v.open(item);
                  }}
                >
                  Open
                </ReplaceDraft>
              </li>
            );
          })}
        </ul>
      )}
      {(v.offset > 0 || v.list.data?.has_more) && (
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={v.previous}
            disabled={locked || !v.offset}
          >
            Newer versions
          </Button>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={v.next}
            disabled={locked || !v.list.data?.has_more}
          >
            Older versions
          </Button>
        </div>
      )}
    </fieldset>
  );
}

export function ReplaceDraft({
  editor,
  dirty,
  action,
  ...props
}: Pick<ComponentProps<"button">, "aria-label" | "children" | "disabled"> & {
  editor: RefObject<HTMLTextAreaElement | null>;
  busy?: boolean;
  dirty: boolean;
  action: () => void;
}) {
  const [open, setOpen] = useState(false);
  const discarded = useRef(false);
  const control = (
    <Button
      {...props}
      type="button"
      variant="ghost"
      size="sm"
      onClick={dirty ? undefined : action}
    />
  );
  if (!dirty) return control;
  return (
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogTrigger asChild>{control}</AlertDialogTrigger>
      <AlertDialogContent
        title="Discard unsaved edits?"
        onCloseAutoFocus={(event) => {
          // A confirmed replacement may remove the trigger. Escape still returns to it.
          if (discarded.current && editor.current) {
            event.preventDefault();
            editor.current.focus();
          }
          discarded.current = false;
        }}
        description="The current draft will be lost. This cannot be undone. Saved versions stay unchanged."
      >
        <AlertDialogFooter>
          <AlertDialogCancel />
          <AlertDialogDestructive
            onClick={() => {
              discarded.current = true;
              setOpen(false);
              action();
            }}
          >
            Discard edits
          </AlertDialogDestructive>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
