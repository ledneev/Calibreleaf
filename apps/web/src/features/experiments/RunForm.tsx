import {
  getSessionGeneration,
  ApiError,
  type LimitsOut,
  type ModelOut,
  useGetLimits,
  useListModels,
} from "api-client";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import { Link, Navigate } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { textProblem } from "@/shared/lib/text-limit";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
  AlertDialogTrigger,
} from "@/shared/ui/alert-dialog";
import { Button } from "@/shared/ui/button";
import { Card } from "@/shared/ui/card";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Checkbox } from "@/shared/ui/checkbox";
import { ReplaceDraft, VersionPicker } from "./VersionPicker";
import { launchInputs, useVersions, versionLabel } from "./use-versions";
import { Spinner } from "@/shared/ui/spinner";
import { Textarea } from "@/shared/ui/textarea";
import { PromptHint, PromptInputs } from "./PromptInputs";
import { EstimatePanel } from "./EstimatePanel";
import { CheckEditor } from "./CheckEditor";
import { checkProblems, requestSizes, type Check } from "./checks";
import { templateVariables, utf8Bytes } from "./template";
import { RUN_MESSAGES } from "./messages";
import { useRun } from "./use-run";

const DEFAULT_MAX_OUTPUT_TOKENS = 256;
const INVALID_PROMPT: Record<string, string> = {
  too_large: RUN_MESSAGES.text_too_long,
  empty_template: RUN_MESSAGES.template_required,
  invalid_unicode: "The prompt contains characters that cannot be stored. Remove them.",
};

type Props = {
  rows: number;
  projectId: string;
  datasetId: string;
  datasetName: string;
  columns: string[];
};

export function RunForm(props: Props) {
  const org = useOrg();
  const user = useSessionData()?.user.id;
  return (
    <ScopedRunForm
      key={JSON.stringify([
        org.id,
        org.role,
        user,
        getSessionGeneration(),
        props.projectId,
        props.datasetId,
      ])}
      {...props}
    />
  );
}

function ScopedRunForm(props: Props) {
  const org = useOrg();
  const models = useListModels();
  const limits = useGetLimits();
  const currentFirst = models.data?.[0];
  const [initialModel, setInitialModel] = useState<ModelOut>();
  if (initialModel === undefined && currentFirst !== undefined) setInitialModel(currentFirst);
  const firstModel = initialModel ?? currentFirst;
  const launch = useRun(
    props.projectId,
    props.datasetId,
    JSON.stringify([models.data, limits.data?.run]),
  );
  if (launch.recoveredId !== null) {
    return <Navigate to={"/orgs/" + org.id + "/experiments/" + launch.recoveredId} replace />;
  }
  return (
    <Card className="flex flex-col gap-4 p-4">
      <div className="flex flex-col gap-1">
        <h2 id="run-heading" className="text-title">
          Run a prompt
        </h2>
        <p className="text-label text-muted-foreground">
          Each selected model runs every selected version on all rows.
        </p>
      </div>
      {launch.pendingId !== null && <RecoverRun run={launch} />}
      {firstModel !== undefined ? (
        <Form
          {...props}
          first={firstModel}
          models={models.data ?? []}
          limitsQuery={limits}
          launch={launch}
        />
      ) : models.isPending ? (
        <p aria-busy="true" className="flex items-center gap-2 text-label text-muted-foreground">
          <Spinner />
          Loading models…
        </p>
      ) : models.isError ? (
        <Alert variant="destructive">
          <span>{errorMessage(models.error)}</span>
          <Button variant="secondary" size="sm" onClick={() => void models.refetch()}>
            Try again
          </Button>
        </Alert>
      ) : (
        <p className="text-muted-foreground">{RUN_MESSAGES.no_models}</p>
      )}
      {models.isRefetchError && models.data[0] && (
        <Alert role="status">The model catalog may be out of date.</Alert>
      )}
    </Card>
  );
}

function Form({
  datasetName,
  datasetId,
  rows,
  columns,
  first,
  models,
  limitsQuery,
  launch,
  projectId,
}: Props & {
  first: ModelOut;
  models: ModelOut[];
  limitsQuery: ReturnType<typeof useGetLimits<LimitsOut>>;
  launch: ReturnType<typeof useRun>;
}) {
  const limits = limitsQuery.data;
  const [name, setName] = useState(datasetName + " run");
  const [checks, setChecks] = useState<Check[]>([]);
  const [checkAttempted, setCheckAttempted] = useState(false);
  const [picked, setPicked] = useState<ModelOut[]>(first.provider === "fake" ? [first] : []);
  const [tokens, setTokens] = useState(
    String(Math.min(DEFAULT_MAX_OUTPUT_TOKENS, first.max_output_tokens)),
  );
  const [problems, setProblems] = useState<ReturnType<typeof check>>({});
  const confirmation = useRef<HTMLInputElement>(null);
  const clear = (editorOnly = false) => {
    setProblems({});
    if (editorOnly) return;
    if (confirmation.current) confirmation.current.checked = false;
    launch.changed();
  };
  const versions = useVersions(projectId, clear);
  const { template, system, source } = versions;
  const modelsNow = picked.map((p) => models.find((m) => keyOf(m) === keyOf(p)));
  const missing = picked.filter((_, i) => !modelsNow[i]);
  const maxOutput = Math.min(
    ...modelsNow.map((m) => m?.max_output_tokens ?? Infinity),
    limits?.run.max_output_tokens_cap ?? first.max_output_tokens,
  );
  const priced = picked[0]?.provider !== "fake";
  const locked = launch.busy || versions.busy !== null || launch.pendingId !== null;
  const versionCount = versions.needsSave && versions.canQuick ? 1 : versions.selected.length;
  const cells = versionCount * picked.length;
  const calls = cells * rows;
  const run = limits?.run;
  const oversized =
    run && (cells > run.max_cells_per_experiment || calls > run.max_calls_per_experiment);
  const quote = launch.quote?.estimate;
  const inputs = launchInputs(versions, launch.quote?.body.prompt_version_ids);
  const blocked = inputs.some((item) => typeof item.status !== "boolean");
  const needsConfirmation = inputs.some((item) => item.status === true);
  const verified = () => {
    if (locked || blocked) return false;
    if (!needsConfirmation || confirmation.current?.checked) return true;
    confirmation.current?.focus({ preventScroll: true });
    confirmation.current?.scrollIntoView({ block: "center" });
    return false;
  };
  const label = name.normalize("NFC").trim();
  const criteriaProblems = checkProblems(
    checks,
    versions.needsSave
      ? templateVariables(template)
      : versions.selected.flatMap((v) => v.variables),
    columns,
    run,
  );
  const modelKeys = picked.map(({ model, provider }) => ({ model, provider }));
  const sizes = requestSizes(
    {
      dataset_id: datasetId,
      models: modelKeys,
      prompt_version_ids: versions.needsSave
        ? ["00000000-0000-0000-0000-000000000000"]
        : versions.selected.map((v) => v.id),
      max_output_tokens: Number(tokens),
      ...(checks.length ? { checks } : {}),
    },
    label,
    priced,
  );
  const tooLarge = run && Math.max(sizes.estimate, sizes.launch) > run.experiment_body_max_bytes;
  const checksBlocked = checks.length > (run?.max_checks_per_experiment ?? 0);
  const choose = (entry: ModelOut) => {
    if (locked) return;
    clear();
    const selected = picked.some((m) => keyOf(m) === keyOf(entry));
    const next = selected
      ? picked.filter((m) => keyOf(m) !== keyOf(entry))
      : [...picked.filter((m) => m.provider === entry.provider), entry];
    setPicked(next);
    const max = Math.min(...next.map((m) => m.max_output_tokens));
    if (Number(tokens) > max) setTokens(String(max));
  };
  const validate = (save: boolean) => {
    const issues = check({ name, template, system, columns, tokens, maxOutput, limits });
    if (save) delete issues.tokens;
    else if (!versions.needsSave) {
      delete issues.template;
      delete issues.system;
      const missing = versions.selected.flatMap((item) =>
        item.variables.filter((v) => !columns.includes(v)),
      );
      if (missing.length) issues.template = RUN_MESSAGES.columns_missing([...new Set(missing)]);
    }
    setProblems(issues);
    return !Object.keys(issues).length;
  };
  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (locked || !canSubmit) return;
    setCheckAttempted(true);
    if (!validate(false) || criteriaProblems.some(Boolean)) return;
    if ((versions.needsSave && !versions.canQuick) || !versionCount) return;
    const input = {
      name: label,
      models: modelKeys,
      checks,
      versions: () => versions.ids(label),
      maxOutputTokens: Number(tokens),
    };
    if (priced) launch.estimate(input);
    else if (verified()) launch.fake(input);
  };
  const save = (append: boolean) => {
    if (!locked && validate(true)) versions.save(label, append);
  };
  const serverField = fieldOfServerError(launch.error);
  const availabilityError =
    launch.error instanceof ApiError &&
    ["budget_insufficient", "provider_key_unavailable"].includes(launch.error.code);
  const canSubmit =
    !!picked.length &&
    !missing.length &&
    !oversized &&
    !tooLarge &&
    !checksBlocked &&
    launch.check !== "different_launch" &&
    versionCount > 0 &&
    (!versions.needsSave || versions.canQuick) &&
    (priced || !blocked);
  const promptInputs = launch.pendingId === null && (
    <PromptInputs
      key={JSON.stringify([
        launch.quote?.body.id,
        inputs.map(({ id, status, variables }) => [id, status, variables]),
      ])}
      items={inputs}
      locked={locked}
      confirmation={!blocked && needsConfirmation && (!priced || quote) ? confirmation : null}
    />
  );
  return (
    <form
      noValidate
      aria-labelledby="run-heading"
      onSubmit={submit}
      aria-busy={launch.busy || versions.busy !== null}
      className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]"
    >
      <div className="flex w-full min-w-0 flex-col gap-4">
        <Field label="Name" error={problems.name} hint="New prompts use the run name.">
          {(c) => (
            <Input
              {...c}
              readOnly={locked}
              value={name}
              onChange={(e) => {
                clear();
                setName(e.target.value);
              }}
            />
          )}
        </Field>
        <fieldset className="flex min-w-0 flex-col gap-1">
          <legend className="mb-1 text-label font-medium">Models · {picked.length} selected</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {[...models, ...missing].map((entry) => (
              <Checkbox
                key={keyOf(entry)}
                className="min-w-0 [&>input]:shrink-0"
                label={
                  <span className="font-data wrap-anywhere">
                    {entry.provider} / {entry.model}
                    {missing.includes(entry) && " · Unavailable, uncheck to remove"}
                  </span>
                }
                disabled={locked}
                checked={picked.some((m) => keyOf(m) === keyOf(entry))}
                onChange={() => {
                  choose(entry);
                }}
              />
            ))}
          </div>
          {models.some((m) => m.provider === "fake") &&
            models.some((m) => m.provider !== "fake") && (
              <p className="text-label text-muted-foreground">
                Selecting a Groq model clears the local model and vice versa.
              </p>
            )}
          {!!missing.length && (
            <Alert variant="destructive">
              This model is no longer available. Choose another model.
            </Alert>
          )}
        </fieldset>
        <VersionPicker versions={versions} locked={locked} columns={columns} />
        <div className="flex flex-col gap-3 border-t pt-3">
          <div className="flex flex-wrap items-center justify-between gap-1">
            <h3 className="text-label font-medium wrap-anywhere">
              {source ? versionLabel(source) : "New prompt"}
              {versions.dirty && " · Unsaved"}
            </h3>
            {(source || versions.dirty) && (
              <ReplaceDraft
                editor={versions.editor}
                dirty={versions.dirty}
                disabled={locked}
                action={versions.reset}
              >
                Clear editor
              </ReplaceDraft>
            )}
          </div>
          <Field
            label="Prompt"
            className="min-w-0 wrap-anywhere"
            hint={<PromptHint columns={columns} checks={checks} template={template} />}
            error={
              problems.template ??
              (serverField?.field === "template" ? serverField.text : undefined)
            }
          >
            {(c) => (
              <Textarea
                {...c}
                ref={versions.editor}
                rows={3}
                readOnly={locked}
                value={template}
                onChange={(e) => {
                  versions.edit("template", e.target.value);
                }}
              />
            )}
          </Field>
          <Field
            label="System message (optional)"
            hint="This text stays the same for every row. Double braces are always sent as text here."
            error={problems.system}
          >
            {(c) => (
              <Textarea
                {...c}
                rows={2}
                readOnly={locked}
                value={system}
                onChange={(e) => {
                  versions.edit("system", e.target.value);
                }}
              />
            )}
          </Field>
          <div className="flex flex-wrap gap-2">
            {source?.can_append && (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                busy={versions.busy === "append"}
                disabled={
                  (locked && versions.busy !== "append") || !versions.dirty || versions.ambiguous
                }
                onClick={() => {
                  save(true);
                }}
              >
                Save v{source.latest_version + 1}
              </Button>
            )}
            <Button
              type="button"
              size="sm"
              variant="secondary"
              busy={versions.busy === "create"}
              disabled={(locked && versions.busy !== "create") || versions.ambiguous}
              onClick={() => {
                save(false);
              }}
            >
              {source ? "Save as new prompt" : "Save prompt"}
            </Button>
          </div>
          {versions.problem && <Alert variant="destructive">{versions.problem}</Alert>}
          {versions.dirty && !versions.canQuick && (
            <p role="status" className="text-label text-muted-foreground">
              Save the edits or clear the editor before running the selected versions.
            </p>
          )}
          {source && !versions.dirty && (
            <p role="status" className="text-label text-muted-foreground">
              {versions.selected.some((v) => v.id === source.id)
                ? "This version is selected."
                : "Select this version above to include it."}{" "}
              Saved versions stay unchanged.
            </p>
          )}
        </div>
        <Field
          label="Max output tokens"
          hint={"Up to " + String(maxOutput) + " per row for all selected models."}
          error={
            problems.tokens ?? (serverField?.field === "tokens" ? serverField.text : undefined)
          }
          className="max-w-72"
        >
          {(c) => (
            <Input
              {...c}
              readOnly={locked}
              inputMode="numeric"
              value={tokens}
              onChange={(e) => {
                clear();
                setTokens(e.target.value);
              }}
            />
          )}
        </Field>
      </div>
      <div className="flex min-w-0 flex-col gap-4">
        <div className="flex flex-col gap-1 rounded-md bg-muted p-4">
          <p className="font-data text-title">
            {picked.length} models × {versionCount} versions × {rows} rows
          </p>
          <p className="text-label">
            {cells} cells · {calls} {priced ? "base calls" : "local runs · $0.00"}
          </p>
          {run && (
            <p className="text-label text-muted-foreground">
              Experiment limits of {run.max_cells_per_experiment} cells and{" "}
              {run.max_calls_per_experiment} authorizations
            </p>
          )}
        </div>

        {limitsQuery.isPending && (
          <p role="status" className="text-label text-muted-foreground">
            Loading check limits…
          </p>
        )}
        {limitsQuery.isError && (
          <Alert variant="destructive" className="flex-wrap">
            <span>
              {run ? "Check limits may be out of date." : "Quality checks are unavailable."}{" "}
              {errorMessage(limitsQuery.error)}
            </span>
            <Button
              variant="secondary"
              size="sm"
              busy={limitsQuery.isFetching}
              onClick={() => void limitsQuery.refetch()}
            >
              Retry limits
            </Button>
          </Alert>
        )}
        {run && (run.max_checks_per_experiment > 0 || checks.length > 0) && (
          <CheckEditor
            checks={checks}
            columns={columns}
            locked={locked}
            limits={run}
            problems={checkAttempted ? criteriaProblems : []}
            onChange={(next) => {
              if (!locked) {
                clear();
                setChecks(next);
              }
            }}
          />
        )}
        {checksBlocked && (
          <Alert variant="destructive">
            The check limit changed. Remove extra checks or reload the form.
          </Alert>
        )}
        {tooLarge && (
          <Alert variant="destructive">
            Shorten the run name or schemas. Each request can use {run.experiment_body_max_bytes}{" "}
            UTF-8 bytes.
            {priced && <> Estimate uses {sizes.estimate} bytes.</>} Launch uses {sizes.launch}{" "}
            bytes.
          </Alert>
        )}
        {oversized && (
          <Alert variant="destructive">
            Reduce the selection to at most {run.max_cells_per_experiment} cells and{" "}
            {run.max_calls_per_experiment} base calls.
          </Alert>
        )}
        {launch.error !== null &&
          serverField === null &&
          !availabilityError &&
          launch.pendingId === null && (
            <Alert variant="destructive">{runErrorMessage(launch.error)}</Alert>
          )}
        {launch.pendingId === null && launch.check !== null && (
          <Alert role="status" variant={launch.check === "checking" ? "info" : "destructive"}>
            {RUN_MESSAGES[launch.check]}
          </Alert>
        )}
        {!quote && promptInputs}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="submit"
            busy={launch.busy}
            disabled={
              launch.pendingId !== null || (!launch.busy && versions.busy !== null) || !canSubmit
            }
            variant={quote ? "secondary" : "primary"}
          >
            {priced ? (quote ? "Refresh estimate" : "Get estimate") : "Run"}
          </Button>
          {versions.needsSave && versions.canQuick && (
            <span className="text-label text-muted-foreground">
              Also saves this prompt as version 1.
            </span>
          )}
        </div>
        {priced && picked.length > 0 && (
          <EstimatePanel
            quote={quote}
            checks={launch.quote?.body.checks ?? []}
            busy={locked}
            versions={versions.selected}
            error={launch.error}
            inputs={promptInputs}
            inputsBlocked={blocked}
            onLaunch={() => {
              if (verified()) launch.launch();
            }}
          />
        )}
      </div>
    </form>
  );
}

function RecoverRun({ run }: { run: ReturnType<typeof useRun> }) {
  const org = useOrg();
  const title = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!run.busy) title.current?.focus();
  }, [run.busy]);
  return (
    <Alert role="status" className="flex-col items-start">
      <strong ref={title} tabIndex={-1}>
        Checking a launch
      </strong>
      <p>
        {run.busy || run.recovered.isFetching
          ? "Checking whether this run started…"
          : run.mismatch
            ? RUN_MESSAGES.different_launch
            : run.inspectionId
              ? "A run with this ID was found. The original settings could not be verified."
              : "Run not confirmed yet. Check again before starting a new run."}
      </p>
      {run.inspectionId && (
        <Link
          className="text-primary-text underline underline-offset-2"
          to={"/orgs/" + org.id + "/experiments/" + run.inspectionId}
        >
          Open saved run
        </Link>
      )}
      {run.check === "session_unavailable" && <p>{RUN_MESSAGES.session_unavailable}</p>}
      {run.error instanceof ApiError && run.error.status < 500 && <p>{errorMessage(run.error)}</p>}
      <div className="flex flex-wrap gap-2">
        {!run.mismatch && !run.inspectionId && (
          <Button
            variant="secondary"
            busy={run.busy || run.recovered.isFetching}
            onClick={run.checkAgain}
          >
            Check again
          </Button>
        )}
        {run.canReplay && (
          <Button
            variant="secondary"
            busy={run.busy || run.recovered.isFetching}
            onClick={run.retry}
          >
            Retry original launch
          </Button>
        )}
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button disabled={run.busy} variant="ghost">
              Leave recovery…
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent
            title="Leave run recovery?"
            description="The run may already have started. Keep its link if you want to check it later."
          >
            <AlertDialogFooter>
              <AlertDialogCancel />
              <AlertDialogDestructive onClick={run.dismiss}>Leave recovery</AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </Alert>
  );
}

function keyOf(model: ModelOut): string {
  return JSON.stringify([model.provider, model.model]);
}

function check({
  name,
  system,
  template,
  tokens,
  maxOutput,
  columns,
  limits,
}: {
  name: string;
  system: string;
  template: string;
  tokens: string;
  maxOutput: number;
  columns: string[];
  limits: LimitsOut | undefined;
}) {
  const found: Partial<Record<"name" | "system" | "template" | "tokens", string>> = {};
  const nameProblem = textProblem(name, limits?.names.dataset_name, { required: true });
  if (nameProblem === "empty") found.name = RUN_MESSAGES.name_required;
  if (nameProblem === "too_long") found.name = RUN_MESSAGES.name_too_long;
  const maxBytes = limits?.run.prompt_text_max_bytes;
  if (maxBytes !== undefined && utf8Bytes(system) > maxBytes)
    found.system = RUN_MESSAGES.text_too_long;
  const missing = templateVariables(template).filter((v) => !columns.includes(v));
  if (template.trim() === "") found.template = RUN_MESSAGES.template_required;
  else if (maxBytes !== undefined && utf8Bytes(template) > maxBytes) {
    found.template = RUN_MESSAGES.text_too_long;
  } else if (missing.length > 0) found.template = RUN_MESSAGES.columns_missing(missing);
  const value = Number(tokens);
  if (!/^\d+$/.test(tokens.trim()) || value < 1 || value > maxOutput) {
    found.tokens = RUN_MESSAGES.tokens_invalid(maxOutput);
  }
  return found;
}

/** A refusal that belongs to one field: shown there instead of above the button. */
function fieldOfServerError(error: unknown): { field: "template" | "tokens"; text: string } | null {
  if (!(error instanceof ApiError)) return null;
  if (error.code === "prompt_column_missing") {
    return { field: "template", text: errorMessage(error) };
  }
  if (error.code === "invalid_prompt") {
    return {
      field: "template",
      text:
        (error.reason !== undefined ? INVALID_PROMPT[error.reason] : undefined) ??
        errorMessage(error),
    };
  }
  if (error.code === "max_output_tokens_too_large")
    return { field: "tokens", text: errorMessage(error) };
  return null;
}

function runErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === "conflict") return RUN_MESSAGES.conflict;
  return errorMessage(error);
}
