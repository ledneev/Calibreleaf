import { ApiError, type LimitsOut, type ModelOut, useGetLimits, useListModels } from "api-client";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import { Navigate } from "react-router";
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
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Select } from "@/shared/ui/select";
import { Spinner } from "@/shared/ui/spinner";
import { Textarea } from "@/shared/ui/textarea";
import { EstimatePanel } from "./EstimatePanel";
import { templateVariables, utf8Bytes } from "./template";
import { RUN_MESSAGES } from "./messages";
import { useRun } from "./use-run";

const DEFAULT_MAX_OUTPUT_TOKENS = 256;
const INVALID_PROMPT: Record<string, string> = {
  too_large: RUN_MESSAGES.text_too_long,
  empty_template: RUN_MESSAGES.template_required,
  invalid_unicode: "The prompt contains characters that cannot be stored. Remove them.",
};

type Props = { projectId: string; datasetId: string; datasetName: string; columns: string[] };

export function RunForm(props: Props) {
  const org = useOrg();
  const user = useSessionData()?.user.id;
  return (
    <ScopedRunForm key={JSON.stringify([org.id, org.role, user, props.datasetId])} {...props} />
  );
}

function ScopedRunForm(props: Props) {
  const org = useOrg();
  const launch = useRun(props.projectId, props.datasetId);
  const models = useListModels();
  const limits = useGetLimits();
  const currentFirst = models.data?.[0];
  const [initialModel, setInitialModel] = useState<ModelOut>();
  if (initialModel === undefined && currentFirst !== undefined) setInitialModel(currentFirst);
  const firstModel = initialModel ?? currentFirst;
  const quoted = launch.quote?.body;
  if (
    quoted &&
    models.data &&
    !models.data.some(
      (model) =>
        model.provider === quoted.provider &&
        model.model === quoted.model &&
        model.max_output_tokens >= quoted.max_output_tokens,
    )
  ) {
    launch.retireEstimate();
  }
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
          Every row of this dataset is sent to the model with your prompt.
        </p>
      </div>
      {launch.pendingId !== null && <RecoverRun run={launch} />}
      {firstModel !== undefined ? (
        <Form
          {...props}
          first={firstModel}
          models={models.data ?? []}
          limits={limits.data}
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
  columns,
  first,
  models,
  limits,
  launch,
}: Props & {
  first: ModelOut;
  models: ModelOut[];
  limits: LimitsOut | undefined;
  launch: ReturnType<typeof useRun>;
}) {
  const [name, setName] = useState(datasetName + " run");
  const [system, setSystem] = useState("");
  const [template, setTemplate] = useState("");
  const [modelKey, setModelKey] = useState(keyOf(first));
  const [tokens, setTokens] = useState(
    String(Math.min(DEFAULT_MAX_OUTPUT_TOKENS, first.max_output_tokens)),
  );
  const [problems, setProblems] = useState<ReturnType<typeof check>>({});
  const model = models.find((entry) => keyOf(entry) === modelKey);
  const priced = model?.provider !== "fake";
  const locked = launch.busy || launch.pendingId !== null;
  const draft = {
    name: name.normalize("NFC").trim(),
    system,
    userTemplate: template,
    provider: model?.provider,
    model: model?.model,
    maxOutputTokens: Number(tokens),
  };
  const quote =
    model &&
    Number(tokens) <= model.max_output_tokens &&
    launch.quote?.snapshot === JSON.stringify(draft)
      ? launch.quote.estimate
      : undefined;

  const edit = (set: (value: string) => void, value: string) => {
    if (locked) return;
    set(value);
    setProblems({});
    launch.changed();
  };

  const chooseModel = (key: string) => {
    const next = models.find((entry) => keyOf(entry) === key);
    if (!locked && next) {
      edit(setModelKey, key);
      if (Number(tokens) > next.max_output_tokens) setTokens(String(next.max_output_tokens));
    }
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (locked || !model) return;
    const issues = check({ name, system, template, tokens, model, columns, limits });
    setProblems(issues);
    if (Object.keys(issues).length > 0) return;
    const input = { ...draft, provider: model.provider, model: model.model };
    if (priced) launch.estimate(input);
    else launch.fake(input);
  };

  const serverField = fieldOfServerError(launch.error);
  const availabilityError =
    launch.error instanceof ApiError &&
    ["budget_insufficient", "provider_key_unavailable"].includes(launch.error.code);
  const hintColumns =
    columns.length > 0 ? columns.map((column) => "{{" + column + "}}").join(", ") : "none";
  const systemField = (
    <Field
      label="System message (optional)"
      hint="Sent as is, before the prompt."
      error={problems.system}
    >
      {(c) => (
        <Textarea
          {...c}
          readOnly={locked}
          rows={2}
          value={system}
          onChange={(e) => {
            edit(setSystem, e.target.value);
          }}
        />
      )}
    </Field>
  );

  return (
    <div
      className={
        priced ? "grid items-start gap-4 xl:grid-cols-[minmax(0,min(55rem,55%))_minmax(0,1fr)]" : ""
      }
    >
      <form
        noValidate
        aria-labelledby="run-heading"
        onSubmit={submit}
        className="flex w-full min-w-0 max-w-220 flex-col gap-4"
      >
        <Field label="Name" error={problems.name}>
          {(c) => (
            <Input
              {...c}
              readOnly={locked}
              value={name}
              onChange={(e) => {
                edit(setName, e.target.value);
              }}
            />
          )}
        </Field>
        {!priced && systemField}
        <Field
          label="Prompt"
          hint={"Write {{column}} for a value of the row. Columns: " + hintColumns + "."}
          error={
            problems.template ?? (serverField?.field === "template" ? serverField.text : undefined)
          }
        >
          {(c) => (
            <Textarea
              {...c}
              readOnly={locked}
              rows={4}
              value={template}
              onChange={(e) => {
                edit(setTemplate, e.target.value);
              }}
            />
          )}
        </Field>
        {models.length === 1 && models[0]?.provider === "fake" ? (
          <div className="flex flex-col gap-1.5">
            <span aria-hidden="true" className="text-label font-medium">
              Model
            </span>
            <SegmentedControl
              label="Model"
              options={[{ value: keyOf(models[0]), label: "fake / fake" }]}
              value={modelKey}
              onValueChange={chooseModel}
              className="self-start"
            />
          </div>
        ) : (
          <Field
            label="Model"
            error={model ? undefined : "This model is no longer available. Choose another model."}
          >
            {(c) => (
              <Select
                {...c}
                value={modelKey}
                disabled={locked}
                onChange={(e) => {
                  chooseModel(e.target.value);
                }}
              >
                {!model && <option value={modelKey}>Unavailable model</option>}
                {models.map((entry) => (
                  <option key={keyOf(entry)} value={keyOf(entry)}>
                    {entry.provider} / {entry.model}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )}
        <Field
          label="Max output tokens"
          hint={
            model ? "At most " + String(model.max_output_tokens) + " for this model." : undefined
          }
          error={
            problems.tokens ?? (serverField?.field === "tokens" ? serverField.text : undefined)
          }
          className="max-w-60"
        >
          {(c) => (
            <Input
              {...c}
              readOnly={locked}
              inputMode="numeric"
              value={tokens}
              onChange={(e) => {
                edit(setTokens, e.target.value);
              }}
            />
          )}
        </Field>
        {priced && (
          <details>
            <summary className="min-h-11 w-fit cursor-pointer content-center text-primary-text lg:min-h-7">
              Advanced settings
            </summary>
            {systemField}
          </details>
        )}
        {launch.error !== null &&
          serverField === null &&
          !availabilityError &&
          launch.pendingId === null && (
            <Alert variant="destructive">{runErrorMessage(launch.error)}</Alert>
          )}
        {launch.check !== null && (
          <Alert role="status" variant={launch.check === "checking" ? "info" : "destructive"}>
            {RUN_MESSAGES[launch.check]}
          </Alert>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="submit"
            busy={launch.busy}
            disabled={launch.pendingId !== null || !model}
            variant={quote ? "secondary" : "primary"}
          >
            {priced ? (quote ? "Refresh estimate" : "Get estimate") : "Run"}
          </Button>
          {priced && (
            <p className="text-label text-muted-foreground">
              Saves this prompt version for the estimate.
            </p>
          )}
        </div>
      </form>
      {priced && (
        <EstimatePanel quote={quote} busy={locked} error={launch.error} onLaunch={launch.launch} />
      )}
    </div>
  );
}

function RecoverRun({ run }: { run: ReturnType<typeof useRun> }) {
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
          : "Run not confirmed yet. Check again before starting a new run."}
      </p>
      {run.error instanceof ApiError && run.error.status < 500 && <p>{errorMessage(run.error)}</p>}
      <div className="flex flex-wrap gap-2">
        <Button
          variant="secondary"
          busy={run.busy || run.recovered.isFetching}
          onClick={run.checkAgain}
        >
          Check again
        </Button>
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
  return `${model.provider}/${model.model}`;
}

function check({
  name,
  system,
  template,
  tokens,
  model,
  columns,
  limits,
}: {
  name: string;
  system: string;
  template: string;
  tokens: string;
  model: ModelOut;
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
  if (!/^\d+$/.test(tokens.trim()) || value < 1 || value > model.max_output_tokens) {
    found.tokens = RUN_MESSAGES.tokens_invalid(model.max_output_tokens);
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
