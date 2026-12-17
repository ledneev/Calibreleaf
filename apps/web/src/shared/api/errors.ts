import { ApiError, IdentityChanged, ReauthenticationCancelled } from "api-client";

// The single place where API errors become user-facing text (ADR-0006, API layer). The server's
// own text is never shown. Texts carry no server limits or windows: those are read from the API.

/** Message for each code in packages/api-client/error-codes.json, plus the client-side ones. */
export const MESSAGES = {
  budget_insufficient: "The available organization budget is too low.",
  experiments_running: "Stop the active runs before deleting this item.",
  storage_quota_exceeded: "The run would exceed the organization’s output storage quota.",
  request_exceeds_tpm: "The output limit exceeds the model’s tokens per minute.",
  invalid_check: "Review the checks. Remove duplicates and choose separate answer columns.",
  invalid_expected_value: "Every row needs a nonblank text value in each expected column.",
  check_column_missing: "An expected column is missing. Choose a column from this dataset.",
  invalid_schema: "Review the JSON schema and its keyword values.",
  schema_too_large: "The schema exceeds the size or nesting limit. Shorten or simplify it.",
  schema_keyword_not_allowed: "Remove unsupported schema keywords and references.",
  run_cap_exceeded: "The input or dataset exceeds the run limits.",
  provider_key_unavailable: "An approved provider key is required.",
  already_member: "This person is already a member of the organization.",
  body_timeout: "The upload took too long and was stopped. Check your connection and try again.",
  conflict: "This conflicts with a recent change. Reload the page and try again.",
  cross_site_request:
    "The request was blocked because it did not come from this site. Reload the page and try again.",
  csrf_invalid: "Your session needs to be refreshed. Reload the page and try again.",
  dataset_in_use:
    "Runs use this dataset, so it cannot be deleted. Results of those runs would be lost.",
  email_taken: "An account with this e-mail already exists. Sign in instead.",
  forbidden: "Your role does not allow this. Ask an admin of the organization.",
  hashing_busy: "The server is busy.",
  invalid_credentials: "The e-mail or password is incorrect.",
  invalid_dataset: "The dataset could not be read. Check the file format and try again.",
  invalid_prompt: "The prompt could not be saved. Check its text and try again.",
  invalid_provider_key: "Enter a valid Groq API key and try again.",
  invitation_email_mismatch: "This invitation was sent to a different e-mail address.",
  last_owner: "The organization needs at least one owner. Make someone else an owner first.",
  max_output_tokens_too_large: "The output limit is too high for this model. Choose a lower one.",
  model_unavailable: "This model is not available here. Choose another one.",
  name_taken: "This name is already used here. Choose another one.",
  not_authenticated: "Your session has ended. Sign in again.",
  not_found: "This item does not exist or you do not have access to it.",
  payload_too_large: "The file is too large to upload.",
  project_has_foreign_datasets:
    "This project holds datasets of other members, so you cannot delete it. Ask an admin.",
  project_has_foreign_runs:
    "This project holds runs or prompts of other members, so you cannot delete it. Ask an admin.",
  prompt_column_missing:
    "The prompt uses a column the dataset does not have. Check the names between the braces.",
  provider_key_authorization_changed:
    "Your access changed before the key could be saved. Reload the page and start again.",
  provider_key_check_failed: "Groq returned an unexpected response. Try again later.",
  provider_key_checks_busy: "Too many Groq key checks are in progress. Try again later.",
  provider_key_conflict: "The provider key changed. Review the current key before trying again.",
  provider_key_reauth_expired:
    "The password confirmation expired before the key could be saved. Start again.",
  provider_key_rejected: "Groq rejected this API key. Check it and try again.",
  rate_limited: "Too many attempts.",
  reauthentication_required: "Confirm your password to continue.",
  unexpected_redirect: "Groq redirected the key check. Try again later.",
  uploads_busy: "The server is busy with other uploads.",
  weak_password: "Choose a stronger password.",
  // Client-side codes: a pydantic 422, an unparsable error, no response at all.
  validation_error: "Some fields are not valid. Check them and try again.",
  unknown: "Something went wrong. Try again.",
  network: "Could not reach the server. Check your connection and try again.",
  reauthentication_cancelled: "The action was cancelled because the password was not confirmed.",
  identity_changed: "You signed in as another user in a different tab. Sign in again here.",
  // A page that must not be reloaded (the invitation page loses its token): no reload advice.
  session_changed:
    "The account signed in here changed in another tab. Check the account shown on this page and try again.",
  // Pages with nothing to show. An organization the user is not a member of looks the same as
  // one that does not exist (the API answers 404 for both).
  organization_not_found:
    "This organization does not exist or you are not a member of it. Check the link or pick another organization.",
  page_not_found: "This page does not exist. Check the link or go back to your organizations.",
  dataset_not_found:
    "This dataset does not exist or was deleted. Check the link or pick a dataset from its project.",
  experiment_not_found:
    "This run does not exist or was deleted with its project. Check the link or start a run from a dataset.",
  project_not_found:
    "This project does not exist or was deleted. Check the link or pick a project from the list.",
  // An unknown, used, revoked or expired token look the same (the API answers 404 for all).
  invitation_invalid:
    "This invitation link is not valid any more. Open the original link again, or ask for a new invitation.",
} as const satisfies Record<string, string>;

/**
 * `422 weak_password` with its `reason` (security/passwords.py). No numbers: the limits come from
 * the API and are shown in the field's hint (shared/lib/password.ts). An unknown reason falls back
 * to the code's own text.
 */
export const WEAK_PASSWORD_MESSAGES = {
  too_short: "This password is too short. Use a longer one.",
  too_long: "This password is too long. Use a shorter one.",
  too_common: "This password is too common. Choose one that is harder to guess.",
} as const satisfies Record<string, string>;

/** Own keys only: a code such as "constructor" must not reach Object.prototype. */
export function messageForCode(code: string): string {
  return Object.hasOwn(MESSAGES, code) ? MESSAGES[code as keyof typeof MESSAGES] : MESSAGES.unknown;
}

const EXPECTED_ERRORS = {
  missing: "An expected column is missing from some rows. Fill every row or choose another column.",
  null: "An expected column contains null. Use nonblank text in every row.",
  blank: "An expected answer is blank. Use nonblank text in every row.",
  boolean: "An expected answer is a boolean. Use text in every row.",
  number: "An expected answer is a number. Use text in every row.",
  combining_limit:
    "An expected answer has too many consecutive combining marks. Simplify the text.",
};

/** "Try again" with a rough time, never an exact number of seconds. */
export function retryAfterText(seconds: number | undefined): string {
  if (seconds === undefined) return "Try again later.";
  if (seconds <= 10) return "Try again in a few seconds.";
  if (seconds <= 90) return "Try again in about a minute.";
  if (seconds <= 600) return "Try again in a few minutes.";
  return "Try again later.";
}

const RETRY_LATER_CODES = new Set(["hashing_busy", "rate_limited", "uploads_busy"]);

export function errorMessage(error: unknown): string {
  if (error instanceof ReauthenticationCancelled) return MESSAGES.reauthentication_cancelled;
  if (error instanceof IdentityChanged) return MESSAGES.identity_changed;
  if (error instanceof ApiError) {
    if (
      error.code === "invalid_expected_value" &&
      error.reason &&
      Object.hasOwn(EXPECTED_ERRORS, error.reason)
    )
      return EXPECTED_ERRORS[error.reason as keyof typeof EXPECTED_ERRORS];
    if (error.code === "invalid_check" && error.reason === "prompt_variable")
      return "A prompt uses an expected column. Choose a separate column or change the prompt.";
    if (error.code === "weak_password" && error.reason !== undefined) {
      if (Object.hasOwn(WEAK_PASSWORD_MESSAGES, error.reason)) {
        return WEAK_PASSWORD_MESSAGES[error.reason as keyof typeof WEAK_PASSWORD_MESSAGES];
      }
    }
    if (RETRY_LATER_CODES.has(error.code)) {
      return `${messageForCode(error.code)} ${retryAfterText(error.retryAfterSeconds)}`;
    }
    if (error.status === 429 || error.status === 503) {
      return `${MESSAGES.hashing_busy} ${retryAfterText(error.retryAfterSeconds)}`;
    }
    return messageForCode(error.code);
  }
  // fetch rejects with a TypeError when there is no response at all.
  if (error instanceof TypeError) return MESSAGES.network;
  return MESSAGES.unknown;
}

/**
 * Codes each invitation request can answer (routers/invitations.py, services/invitations.py,
 * the auth and CSRF dependencies, the Fetch Metadata middleware). `reauthentication_required`
 * is handled by the fetch wrapper (the dialog, then a repeat); its cancellation is
 * ReauthenticationCancelled.
 */
export const INVITATION_CREATE_CODES = [
  "already_member",
  "forbidden",
  "not_found",
  "validation_error",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
  "reauthentication_required",
] as const;
export const INVITATION_REVOKE_CODES = [
  "forbidden",
  "not_found",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;

/** Texts where the general one would mislead in the invitation context. */
export const INVITATION_MESSAGES = {
  create_forbidden:
    "Your role cannot invite, or a pending invitation for this e-mail has a role above yours.",
  revoke_forbidden: "Your role cannot revoke this invitation.",
  revoke_not_found:
    "This invitation is no longer pending: it was accepted, revoked or has expired.",
  // No answer at all: the server may have created the invitation, but its link is unknown.
  unconfirmed:
    "We could not confirm that the invitation was created. Check the list below; if it is there, revoke it and invite again.",
  // The answer came, but its link is not a link the invitation page would accept.
  unreadable_link:
    "The invitation was created, but its link could not be read. Revoke it in the list below and invite again.",
} as const satisfies Record<string, string>;

export function invitationErrorMessage(action: "create" | "revoke", error: unknown): string {
  if (error instanceof TypeError) {
    return action === "create" ? INVITATION_MESSAGES.unconfirmed : MESSAGES.network;
  }
  if (error instanceof ApiError) {
    if (action === "create" && error.code === "forbidden")
      return INVITATION_MESSAGES.create_forbidden;
    if (action === "revoke" && error.code === "forbidden")
      return INVITATION_MESSAGES.revoke_forbidden;
    if (action === "revoke" && error.code === "not_found")
      return INVITATION_MESSAGES.revoke_not_found;
  }
  return errorMessage(error);
}

/**
 * The invitation link points to another origin than this page: the server builds it from
 * BENCHPRESS_ALLOWED_ORIGIN, which must be the public origin of the web app. The link is still
 * shown (the invitation exists and its link cannot be shown again). The origin is shown as text.
 */
export function invitationOriginWarning(origin: string): string {
  return `This link points to ${origin}, not to this site. It may not open for the invitee: ask whoever runs BenchPress to check BENCHPRESS_ALLOWED_ORIGIN.`;
}

/**
 * Codes creating a project can answer (routers/projects.py, services/projects.py, the member, CSRF
 * and session dependencies, the Fetch Metadata middleware). Any member may create one.
 */
export const PROJECT_CREATE_CODES = [
  "name_taken",
  "validation_error",
  "not_found",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;

/** Renaming and deleting: the author or an admin/owner (services/projects.py `can_modify`). */
export const PROJECT_UPDATE_CODES = [
  "name_taken",
  "forbidden",
  "not_found",
  "validation_error",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;
export const PROJECT_DELETE_CODES = [
  "project_has_foreign_datasets",
  "project_has_foreign_runs",
  "forbidden",
  "not_found",
  "validation_error",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;

export const PROJECT_MESSAGES = {
  name_required: "Enter a name.",
  name_too_long: "This name is too long. Use a shorter one.",
  description_too_long: "This description is too long. Use a shorter one.",
  name_taken: "A project with this name already exists in this organization. Choose another name.",
  forbidden: "Only the project's author or an admin of the organization can change or delete it.",
  not_found: "This project no longer exists. The list has been reloaded.",
  // No answer at all: the change may have happened. Repeating is safe: a duplicate name is
  // refused, a rename to the same name changes nothing, a second delete finds nothing.
  create_unconfirmed:
    "We could not confirm that the project was created. Check the list; if it is not there, try again.",
  update_unconfirmed:
    "We could not confirm that the project was changed. Check the list and try again if needed.",
  delete_unconfirmed:
    "We could not confirm that the project was deleted. Check the list and try again if needed.",
} as const satisfies Record<string, string>;

export function projectErrorMessage(
  action: "create" | "update" | "delete",
  error: unknown,
): string {
  if (error instanceof TypeError) return PROJECT_MESSAGES[`${action}_unconfirmed`];
  if (error instanceof ApiError) {
    if (error.code === "name_taken") return PROJECT_MESSAGES.name_taken;
    if (action !== "create" && error.code === "forbidden") return PROJECT_MESSAGES.forbidden;
    if (action !== "create" && error.code === "not_found") return PROJECT_MESSAGES.not_found;
  }
  return errorMessage(error);
}

/**
 * Codes a dataset upload can answer (routers/datasets.py upload_dataset and parse_upload,
 * services/datasets.py create, the member pre-check, upload slots, CSRF and session
 * dependencies, the Fetch Metadata middleware). `validation_error` is the dataset's name.
 */
export const DATASET_UPLOAD_CODES = [
  "invalid_dataset",
  "name_taken",
  "not_found",
  "validation_error",
  "payload_too_large",
  "body_timeout",
  "uploads_busy",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;

/**
 * `422 invalid_dataset` with its `reason`: every reason the server raises (routers/datasets.py,
 * services/datasets.py). No numbers: limits are shown from the API where needed.
 */
export const DATASET_REASON_MESSAGES = {
  not_json: "The file is not valid JSON.",
  too_deep: "The file is nested too deeply. Each item must be a flat object.",
  not_an_object: "The upload could not be read. Try again.",
  non_finite_number: "The file contains NaN or Infinity, which JSON does not allow.",
  items_not_a_list: "The file must hold a list of items.",
  no_items: "The file holds no items.",
  too_many_rows: "The file has too many items for one dataset. Split it into smaller files.",
  item_not_an_object: "Every item must be an object with named fields.",
  invalid_unicode: "The file contains characters that cannot be stored, such as a NUL character.",
  invalid_column_name:
    "A field name is empty, too long, or contains hidden characters. Rename it and try again.",
  too_many_columns: "The items have too many different field names for one dataset.",
  duplicate_column:
    "An item has two fields that differ only in spacing or Unicode form. Rename one of them.",
  nested_value: "Field values must be text, numbers, true, false or null, not lists or objects.",
  value_too_long: "A text value is too long. Shorten it and try again.",
} as const satisfies Record<string, string>;

export const DATASET_MESSAGES = {
  file_required: "Choose a JSON or JSONL file.",
  file_too_large: "The file is too large to upload. Split it into smaller files.",
  not_json_line: (line: number) => `Line ${String(line)} is not valid JSON.`,
  name_required: "Enter a name.",
  name_too_long: "This name is too long. Use a shorter one.",
  name_taken: "A dataset with this name already exists in this project. Choose another name.",
  project_gone: "This project no longer exists. Go back to the projects list.",
  // Cancelled or no answer: the dataset may have been saved (decision Р-3-1). Repeating is safe:
  // a second upload under the same name is refused.
  unconfirmed:
    "The upload was stopped before we heard back. It may have been saved: check the list before uploading again.",
} as const;

export function datasetUploadErrorMessage(error: unknown): string {
  if (error instanceof TypeError || isAbort(error)) return DATASET_MESSAGES.unconfirmed;
  if (error instanceof ApiError) {
    if (error.code === "invalid_dataset" && error.reason !== undefined) {
      if (Object.hasOwn(DATASET_REASON_MESSAGES, error.reason)) {
        return DATASET_REASON_MESSAGES[error.reason as keyof typeof DATASET_REASON_MESSAGES];
      }
    }
    if (error.code === "name_taken") return DATASET_MESSAGES.name_taken;
    if (error.code === "not_found") return DATASET_MESSAGES.project_gone;
  }
  return errorMessage(error);
}

/** Deleting a dataset: the author or an admin/owner (services/datasets.py delete, R13). */
export const DATASET_DELETE_CODES = [
  "dataset_in_use",
  "forbidden",
  "not_found",
  "validation_error",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;

export const DATASET_DELETE_MESSAGES = {
  forbidden: "Only the dataset's author or an admin of the organization can delete it.",
  not_found: "This dataset no longer exists.",
  unconfirmed:
    "We could not confirm that the dataset was deleted. Check the project's list and try again if needed.",
} as const satisfies Record<string, string>;

export function datasetDeleteErrorMessage(error: unknown): string {
  if (error instanceof TypeError) return DATASET_DELETE_MESSAGES.unconfirmed;
  if (error instanceof ApiError && error.code === "forbidden") {
    return DATASET_DELETE_MESSAGES.forbidden;
  }
  if (error instanceof ApiError && error.code === "not_found") {
    return DATASET_DELETE_MESSAGES.not_found;
  }
  return errorMessage(error);
}

/** A fetch stopped by its AbortSignal rejects with a DOMException named AbortError. */
export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/**
 * Codes the account requests can answer (routers/auth.py: change_password, revoke_session,
 * revoke_other_sessions; services/auth.py change_password; the session, CSRF and re-authentication
 * dependencies; the Fetch Metadata middleware). None of them answers `forbidden`.
 */
export const PASSWORD_CHANGE_CODES = [
  "weak_password",
  "validation_error",
  "reauthentication_required",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
  "hashing_busy",
] as const;
export const SESSION_REVOKE_CODES = [
  "not_found",
  "validation_error",
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;
export const SESSION_REVOKE_OTHERS_CODES = [
  "csrf_invalid",
  "cross_site_request",
  "not_authenticated",
] as const;

export const ACCOUNT_MESSAGES = {
  // A session of someone else is a 404 too, but the page lists only the user's own.
  session_not_found: "This session has already ended.",
  passwords_differ: "The passwords do not match.",
  password_changed: "Password changed. Your other sessions were signed out.",
} as const satisfies Record<string, string>;

export function accountErrorMessage(
  action: "password" | "revoke" | "revoke_others",
  error: unknown,
): string {
  if (action === "revoke" && error instanceof ApiError && error.code === "not_found") {
    return ACCOUNT_MESSAGES.session_not_found;
  }
  return errorMessage(error);
}
