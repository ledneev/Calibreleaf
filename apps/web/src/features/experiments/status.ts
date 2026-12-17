import {
  type CellOut,
  type CheckResultOutDetailCode,
  type ResultOutEvaluationState,
  CellOutErrorCode,
  ExperimentOutStatus,
  ResultOutErrorCode,
  ResultOutStatus,
} from "api-client";

type BadgeVariant = "pass" | "failed" | "neutral";

/** How often a page polls while the run can still change (ADR-0006, ADR-0008 section 10). */
export const POLL_MS = 2000;

/** Statuses after which nothing changes any more. */
const TERMINAL: ReadonlySet<ExperimentOutStatus> = new Set([
  ExperimentOutStatus.cancelled,
  ExperimentOutStatus.completed,
  ExperimentOutStatus.completed_with_errors,
  ExperimentOutStatus.failed,
]);

export function isTerminal(status: ExperimentOutStatus | undefined): boolean {
  return status !== undefined && TERMINAL.has(status);
}

/** A run that a cancel can still stop. */
export function isStoppable(status: ExperimentOutStatus): boolean {
  return status === ExperimentOutStatus.queued || status === ExperimentOutStatus.running;
}

export const EXPERIMENT_STATUS: Record<
  ExperimentOutStatus,
  { label: string; variant: BadgeVariant }
> = {
  draft: { label: "Draft", variant: "neutral" },
  queued: { label: "Queued", variant: "neutral" },
  running: { label: "Running", variant: "neutral" },
  cancelling: { label: "Stopping", variant: "neutral" },
  cancelled: { label: "Cancelled", variant: "neutral" },
  completed: { label: "Completed", variant: "pass" },
  completed_with_errors: { label: "Completed with errors", variant: "failed" },
  failed: { label: "Failed", variant: "failed" },
};

export const EVALUATION = {
  passed: "Checks passed",
  failed: "Checks failed",
  not_evaluated: "Not evaluated",
} satisfies Record<NonNullable<ResultOutEvaluationState>, string>;

export const CHECK_DETAIL = {
  exact_mismatch: "The normalized answer differs from the expected text.",
  not_contained: "The expected text was missing or had different case or spacing.",
  empty_output: "The provider returned an empty answer.",
  json_invalid: "The entire answer must be a single valid JSON value within the parser limits.",
  json_too_large: "The answer exceeds the JSON byte limit.",
  schema_mismatch: "The JSON value does not match the saved schema.",
  evaluation_limit: "The answer reached an evaluation limit. This row is excluded from coverage.",
  evaluator_error: "The evaluator could not finish this check. This row is excluded from coverage.",
} satisfies Record<NonNullable<CheckResultOutDetailCode>, string>;

export const RESULT_STATUS: Record<ResultOutStatus, { label: string; variant: BadgeVariant }> = {
  pending: { label: "Pending", variant: "neutral" },
  running: { label: "Running", variant: "neutral" },
  succeeded: { label: "Succeeded", variant: "pass" },
  failed: { label: "Failed", variant: "failed" },
  unknown: { label: "Unknown", variant: "failed" },
  cancelled: { label: "Cancelled", variant: "neutral" },
  not_run: { label: "Not run", variant: "neutral" },
};

/** Why a row failed (ADR-0008 section 6). Every code the API can store has a text. */
export const RESULT_ERROR: Record<NonNullable<ResultOutErrorCode>, string> = {
  retry_exhausted: "The row reached its retry limit.",
  provider_unreachable: "The worker could not connect to the provider.",
  outcome_unknown: "The provider outcome is unknown.",
  request_rejected: "The provider rejected the request.",
  provider_response_invalid: "The provider returned an invalid response.",
  provider_key_rejected: "The provider rejected the key.",
  model_unavailable: "The model is unavailable.",
  unexpected_redirect: "The provider returned a redirect.",
  invalid_request: "The request could not be sent.",
  provider_capacity: "The provider reported a capacity limit.",
  [ResultOutErrorCode.provider_unavailable]: "The provider was unavailable.",
  [ResultOutErrorCode.rate_limited]: "The provider reported a rate limit.",
  [ResultOutErrorCode.request_refused_by_provider]:
    "The provider refused this request, probably because it is too large.",
};

/** Why a configuration stopped (ADR-0008 sections 5 and 6). */
export const CELL_ERROR: Record<NonNullable<CellOutErrorCode>, string> = {
  budget_exhausted: "The result exceeded the reserved estimate.",
  cap_exhausted: "Authorization or token limit reached. Remaining rows were not run.",
  provider_key_unavailable: "The provider key is unavailable.",
  rate_limit_daily_exhausted: "The provider reported a daily limit.",
  [CellOutErrorCode.job_attempts_exhausted]:
    "This configuration was interrupted too many times. Rows still open were not run.",
  [CellOutErrorCode.model_unavailable]: "The model is not available. Rows still open were not run.",
  [CellOutErrorCode.provider_limit_wait_too_long]:
    "The provider asked to wait longer than allowed, possibly its daily limit. Rows still open were not run.",
  [CellOutErrorCode.request_refused_by_provider]:
    "The provider refused several rows in a row, so this configuration stopped. Rows still open were not run.",
};

/** Explains an unknown row without a code: the request may have reached the provider. */
export const UNKNOWN_ROW =
  "The outcome is unknown: the request may have been processed. It is not retried on its own.";

export function cellLabel(cell: CellOut) {
  return cell.model + " · " + cell.prompt_name + " v" + String(cell.version);
}
