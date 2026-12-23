import { useMutation } from "@tanstack/react-query";
import {
  ApiError,
  type DatasetLimits,
  getUploadDatasetMutationKey,
  type TextLimit,
  uploadDataset,
} from "api-client";
import { type ChangeEvent, type SyntheticEvent, useEffect, useRef, useState } from "react";
import {
  DATASET_MESSAGES,
  DATASET_REASON_MESSAGES,
  datasetUploadErrorMessage,
  isAbort,
  MESSAGES,
} from "@/shared/api/errors";
import { textProblem } from "@/shared/lib/text-limit";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/shared/ui/dialog";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import {
  defaultDatasetName,
  type FileProblem,
  fileSizeCeiling,
  isJsonLines,
  type Item,
  parseDatasetText,
  type ReadResult,
  uploadBody,
} from "./dataset-file";

export type UploadLimits =
  { dataset: DatasetLimits; column: TextLimit; name: TextLimit } | undefined;

const PROBLEM_TEXT: Record<FileProblem, string> = {
  file_too_large: DATASET_MESSAGES.file_too_large,
  not_json: DATASET_REASON_MESSAGES.not_json,
  not_a_list: DATASET_REASON_MESSAGES.items_not_a_list,
  no_items: DATASET_REASON_MESSAGES.no_items,
  too_many_rows: DATASET_REASON_MESSAGES.too_many_rows,
  item_not_an_object: DATASET_REASON_MESSAGES.item_not_an_object,
  nested_value: DATASET_REASON_MESSAGES.nested_value,
  invalid_column_name: DATASET_REASON_MESSAGES.invalid_column_name,
  too_many_columns: DATASET_REASON_MESSAGES.too_many_columns,
  duplicate_column: DATASET_REASON_MESSAGES.duplicate_column,
  value_too_long: DATASET_REASON_MESSAGES.value_too_long,
  payload_too_large: MESSAGES.payload_too_large,
};

function problemText(result: Extract<ReadResult, { ok: false }>): string {
  if (result.problem === "not_json" && result.line !== undefined) {
    return DATASET_MESSAGES.not_json_line(result.line);
  }
  return PROBLEM_TEXT[result.problem];
}

type Picked =
  | { state: "none" }
  | { state: "reading"; fileName: string }
  | { state: "read"; fileName: string; result: ReadResult };

/**
 * Upload a JSON or JSONL file as a dataset. The file is read and checked here, with the limits
 * from `GET /api/limits` (missing limits: the server decides), and the body's size is checked as
 * it will be sent. While the upload is on its way, Cancel stops it (an exception to
 * closeUnlessBusy, decision Р-3-1): the outcome is then unknown, so the page asks the list again
 * and says so (`onStopped`); Escape and outside clicks still do nothing while it is busy. The
 * generated hook takes no per-call signal, so this mutation calls the generated function itself.
 */
export function UploadDatasetDialog({
  orgId,
  projectId,
  limits,
  onClose,
  onUploaded,
  onStopped,
  onProjectGone,
}: {
  orgId: string;
  projectId: string;
  limits: UploadLimits;
  onClose: () => void;
  onUploaded: () => void;
  onStopped: () => void;
  onProjectGone: () => void;
}) {
  const controller = useRef<AbortController | null>(null);
  // Leaving the page while an upload is on its way stops it: its callbacks would not run any
  // more, so nobody could tell the user its outcome (security review of PR-3, LOW-3). After the
  // answer has arrived, aborting changes nothing.
  useEffect(
    () => () => {
      controller.current?.abort();
    },
    [],
  );
  const upload = useMutation<unknown, unknown, { name: string; items: Item[] }>({
    mutationKey: getUploadDatasetMutationKey(),
    mutationFn: ({ name, items }) => {
      const abort = new AbortController();
      controller.current = abort;
      return uploadDataset(orgId, projectId, { name, items }, { signal: abort.signal });
    },
    gcTime: 0,
  });
  const [picked, setPicked] = useState<Picked>({ state: "none" });
  const [name, setName] = useState("");
  const [fileError, setFileError] = useState<string | null>(null);
  const [nameError, setNameError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Only one file is read at a time: an older read finishing late is ignored.
  const reading = useRef(0);
  const busy = upload.isPending;

  const choose = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    setError(null);
    setFileError(null);
    const ticket = ++reading.current;
    if (file === undefined) {
      setPicked({ state: "none" });
      return;
    }
    // Keep a name the user typed; replace one that was only the previous file's name.
    if (picked.state === "none" || name === defaultDatasetName(picked.fileName)) {
      setName(defaultDatasetName(file.name));
    }
    if (limits !== undefined && file.size > fileSizeCeiling(limits.dataset)) {
      setPicked({ state: "read", fileName: file.name, result: problem("file_too_large") });
      setFileError(DATASET_MESSAGES.file_too_large);
      return;
    }
    setPicked({ state: "reading", fileName: file.name });
    file.text().then(
      (text) => {
        if (ticket !== reading.current) return;
        const result = parseDatasetText(
          text,
          isJsonLines(file.name),
          limits && { dataset: limits.dataset, column: limits.column },
        );
        setPicked({ state: "read", fileName: file.name, result });
        setFileError(result.ok ? null : problemText(result));
      },
      () => {
        if (ticket !== reading.current) return;
        setPicked({ state: "read", fileName: file.name, result: problem("not_json") });
        setFileError(DATASET_REASON_MESSAGES.not_json);
      },
    );
  };

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    setError(null);
    const nameProblem = textProblem(name, limits?.name, { required: true });
    setNameError(
      nameProblem === null
        ? null
        : nameProblem === "empty"
          ? DATASET_MESSAGES.name_required
          : DATASET_MESSAGES.name_too_long,
    );
    if (picked.state !== "read") {
      if (picked.state === "none") setFileError(DATASET_MESSAGES.file_required);
      return;
    }
    if (!picked.result.ok || nameProblem !== null) return;
    const { items } = picked.result;
    if (limits !== undefined && uploadBody(name, items).bytes > limits.dataset.max_bytes) {
      setFileError(MESSAGES.payload_too_large);
      return;
    }
    upload.mutate(
      { name, items },
      {
        onSuccess: () => {
          upload.reset();
          onUploaded();
          onClose();
        },
        onError: (failure) => {
          upload.reset();
          // Cancel already told the page (cancel() below).
          if (isAbort(failure)) return;
          if (failure instanceof TypeError) {
            onStopped();
            onClose();
            return;
          }
          if (failure instanceof ApiError && failure.code === "not_found") onProjectGone();
          if (failure instanceof ApiError && failure.code === "name_taken") {
            setNameError(DATASET_MESSAGES.name_taken);
            return;
          }
          setError(datasetUploadErrorMessage(failure));
        },
      },
    );
  };

  const cancel = () => {
    if (busy) {
      controller.current?.abort();
      onStopped();
    }
    onClose();
  };

  const summary =
    picked.state === "reading"
      ? "Reading the file…"
      : picked.state === "read" && picked.result.ok
        ? `${String(picked.result.items.length)} items, fields: ${picked.result.columns.join(", ")}`
        : null;

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent
        title="Upload a dataset"
        description="A JSON file with a list of objects, or a JSONL file with one object per line. Each object is one example; its fields become the dataset's columns."
        onEscapeKeyDown={(event) => {
          if (busy) event.preventDefault();
        }}
        onInteractOutside={(event) => {
          event.preventDefault();
        }}
      >
        <form className="flex min-w-0 flex-col gap-4" onSubmit={submit}>
          <Field label="File" error={fileError}>
            {(control) => (
              <Input
                {...control}
                type="file"
                className="h-auto py-1.5 file:mr-3 file:border-0 file:bg-transparent file:font-medium file:text-foreground"
                name="file"
                accept=".json,.jsonl,.ndjson,application/json"
                // Another file cannot replace the one on its way.
                disabled={busy}
                onChange={choose}
              />
            )}
          </Field>
          {summary !== null && (
            <p role="status" className="min-w-0 wrap-anywhere text-label text-muted-foreground">
              {summary}
            </p>
          )}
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
          {error !== null && <Alert variant="destructive">{error}</Alert>}
          <DialogFooter>
            <Button variant="secondary" onClick={cancel}>
              {busy ? "Stop upload" : "Cancel"}
            </Button>
            <Button type="submit" busy={busy || picked.state === "reading"}>
              Upload
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function problem(kind: FileProblem): ReadResult {
  return { ok: false, problem: kind };
}
