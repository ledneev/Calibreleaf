import { ApiError, type LimitsOut, type ModelOut, useGetLimits, useListModels } from "api-client";
import { type SyntheticEvent, useState } from "react";
import { useNavigate } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { textProblem } from "@/shared/lib/text-limit";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Card } from "@/shared/ui/card";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Spinner } from "@/shared/ui/spinner";
import { Textarea } from "@/shared/ui/textarea";
import { templateVariables, utf8Bytes } from "./template";
import { RUN_MESSAGES } from "./messages";
import { useRun } from "./use-run";

/** The form's starting output limit: a presentation default, never above the model's limit. */
const DEFAULT_MAX_OUTPUT_TOKENS = 256;

const INVALID_PROMPT: Record<string, string> = {
  too_large: RUN_MESSAGES.text_too_long,
  empty_template: RUN_MESSAGES.template_required,
  invalid_unicode: "The prompt contains characters that cannot be stored. Remove them.",
};

type Props = { projectId: string; datasetId: string; datasetName: string; columns: string[] };

/**
 * Run a prompt over the rows of a dataset with one model (stage 2, one cell). Shown on the
 * dataset page through a slot from the router, so the features stay apart (ADR-0006).
 */
export function RunForm(props: Props) {
  const models = useListModels();
  const limits = useGetLimits();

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
      {models.data === undefined ? (
        models.isPending ? (
          <div
            aria-busy="true"
            className="flex items-center gap-2 text-label text-muted-foreground"
          >
            <Spinner />
            <span>Loading models…</span>
          </div>
        ) : (
          <Alert variant="destructive">
            <span>{errorMessage(models.error)}</span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                void models.refetch();
              }}
            >
              Try again
            </Button>
          </Alert>
        )
      ) : models.data[0] === undefined ? (
        <p className="text-muted-foreground">{RUN_MESSAGES.no_models}</p>
      ) : (
        <Form {...props} first={models.data[0]} models={models.data} limits={limits.data} />
      )}
    </Card>
  );
}

function Form({
  projectId,
  datasetId,
  datasetName,
  columns,
  first,
  models,
  limits,
}: Props & { first: ModelOut; models: ModelOut[]; limits: LimitsOut | undefined }) {
  const org = useOrg();
  const navigate = useNavigate();
  const launch = useRun(org.id, projectId, datasetId);
  const [name, setName] = useState(`${datasetName} run`);
  const [system, setSystem] = useState("");
  const [template, setTemplate] = useState("");
  const [modelKey, setModelKey] = useState(keyOf(first));
  const model = models.find((m) => keyOf(m) === modelKey) ?? first;
  const [tokens, setTokens] = useState(
    String(Math.min(DEFAULT_MAX_OUTPUT_TOKENS, model.max_output_tokens)),
  );
  const [problems, setProblems] = useState<
    Partial<Record<"name" | "system" | "template" | "tokens", string>>
  >({});

  // Any change is another launch: a new id, a new prompt version (use-run.ts). While a Run is
  // on its way, or its outcome is being checked, the form keeps what was sent: the fields are
  // read-only, not disabled, so focus stays where it is (ADR-0006, "Busy controls").
  const edit =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      if (launch.busy) return;
      set(value);
      setProblems({});
      launch.changed();
    };

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    if (launch.busy) return;
    const found = check({ name, system, template, tokens, model, columns, limits });
    setProblems(found);
    if (Object.keys(found).length > 0) return;
    launch.run(
      {
        name: name.normalize("NFC").trim(),
        system,
        userTemplate: template,
        provider: model.provider,
        model: model.model,
        maxOutputTokens: Number(tokens),
      },
      (experiment) => {
        void navigate(`/orgs/${org.id}/experiments/${experiment.id}`);
      },
    );
  };

  const serverField = fieldOfServerError(launch.error);
  const hintColumns = columns.length > 0 ? columns.map((c) => `{{${c}}}`).join(", ") : "none";
  return (
    <form
      noValidate
      aria-labelledby="run-heading"
      onSubmit={submit}
      className="flex flex-col gap-4"
    >
      <div aria-busy={launch.busy || undefined} className="flex min-w-0 flex-col gap-4">
        <Field label="Name" error={problems.name}>
          {(c) => (
            <Input
              readOnly={launch.busy}
              value={name}
              onChange={(e) => {
                edit(setName)(e.target.value);
              }}
              {...c}
            />
          )}
        </Field>
        <Field
          label="System message (optional)"
          hint="Sent as is, before the prompt."
          error={problems.system}
        >
          {(c) => (
            <Textarea
              readOnly={launch.busy}
              rows={2}
              value={system}
              onChange={(e) => {
                edit(setSystem)(e.target.value);
              }}
              {...c}
            />
          )}
        </Field>
        <Field
          label="Prompt"
          hint={`Write {{column}} for a value of the row. Columns: ${hintColumns}.`}
          error={
            problems.template ?? (serverField?.field === "template" ? serverField.text : undefined)
          }
        >
          {(c) => (
            <Textarea
              readOnly={launch.busy}
              rows={4}
              value={template}
              onChange={(e) => {
                edit(setTemplate)(e.target.value);
              }}
              {...c}
            />
          )}
        </Field>
        <div className="flex flex-col gap-1.5">
          {/* The group is named by its aria-label; this is the visible caption. */}
          <span aria-hidden="true" className="text-label font-medium">
            Model
          </span>
          <SegmentedControl
            label="Model"
            options={models.map((m) => ({ value: keyOf(m), label: `${m.provider} / ${m.model}` }))}
            value={modelKey}
            onValueChange={edit(setModelKey)}
            className="self-start"
          />
        </div>
        <Field
          label="Max output tokens"
          hint={`At most ${String(model.max_output_tokens)} for this model.`}
          error={
            problems.tokens ?? (serverField?.field === "tokens" ? serverField.text : undefined)
          }
          className="max-w-60"
        >
          {(c) => (
            <Input
              readOnly={launch.busy}
              inputMode="numeric"
              value={tokens}
              onChange={(e) => {
                edit(setTokens)(e.target.value);
              }}
              {...c}
            />
          )}
        </Field>
      </div>

      {launch.error !== null && serverField === null && (
        <Alert variant="destructive">{runErrorMessage(launch.error)}</Alert>
      )}
      {launch.check !== null && (
        <Alert variant={launch.check === "checking" ? "info" : "destructive"} role="status">
          {RUN_MESSAGES[launch.check]}
        </Alert>
      )}
      <Button type="submit" busy={launch.busy} className="self-start">
        Run
      </Button>
    </form>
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
