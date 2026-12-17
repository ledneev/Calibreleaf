/** Texts of the run form and the run page (UI copy, ADR-0006). */

export const RUN_MESSAGES = {
  name_required: "Enter a name for the run.",
  name_too_long: "This name is too long. Use a shorter one.",
  template_required: "Enter the prompt.",
  text_too_long: "This text is too long. Shorten it.",
  tokens_invalid: (max: number) => `Enter a whole number from 1 to ${String(max)}.`,
  columns_missing: (names: string[]) =>
    `Not columns of this dataset: ${names.map((n) => `{{${n}}}`).join(", ")}.`,
  no_models: "No models available. Running prompts is not set up on this server yet.",
  different_launch:
    "This run ID belongs to a different launch. Check history or change the configuration to start a new run.",
  session_unavailable:
    "Could not verify the session. Check your connection and retry the original launch.",
  unreached: "Could not reach the server. Check your connection and press Run again.",
  checking: "No answer yet. Checking whether the run started…",
  not_created: "The run was not started. Press Run to try again.",
  unconfirmed:
    "We could not confirm whether the run started. Press Run again: if it started, you will be taken to it.",
  conflict: "The estimate or run details changed. Review a new estimate before launching.",
} as const;

export const EXPERIMENT_MESSAGES = {
  waiting: "Queued, waiting for a worker to start it.",
  cancelled_before_start: "Cancelled before it started: no row was run.",
  no_rows: "No rows yet.",
  forbidden: "Only the run's author or an admin of the organization can stop it.",
  not_found: "This run no longer exists.",
  cancel_unconfirmed:
    "We could not confirm that the run was stopped. Check the status before trying again.",
  status_stale: "Could not refresh the run. The displayed status may be out of date.",
} as const;
