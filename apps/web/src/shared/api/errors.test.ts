import { ApiError, IdentityChanged, ReauthenticationCancelled } from "api-client";
import codesFile from "../../../../../packages/api-client/error-codes.json?raw";
import {
  ACCOUNT_MESSAGES,
  accountErrorMessage,
  DATASET_MESSAGES,
  DATASET_REASON_MESSAGES,
  DATASET_UPLOAD_CODES,
  datasetUploadErrorMessage,
  errorMessage,
  INVITATION_CREATE_CODES,
  INVITATION_MESSAGES,
  INVITATION_REVOKE_CODES,
  invitationErrorMessage,
  MESSAGES,
  messageForCode,
  PASSWORD_CHANGE_CODES,
  PROJECT_CREATE_CODES,
  PROJECT_DELETE_CODES,
  PROJECT_MESSAGES,
  PROJECT_UPDATE_CODES,
  projectErrorMessage,
  retryAfterText,
  SESSION_REVOKE_CODES,
  SESSION_REVOKE_OTHERS_CODES,
  WEAK_PASSWORD_MESSAGES,
} from "./errors";

const { codes } = JSON.parse(codesFile) as { codes: string[] };
const apiError = (status: number, code: string, retryAfterSeconds?: number) =>
  new ApiError({ status, code, retryAfterSeconds });

describe("error messages", () => {
  it("reads the codes file", () => {
    expect(codes.length).toBeGreaterThan(10);
  });

  it.each(codes)("has a message for %s", (code) => {
    expect(Object.hasOwn(MESSAGES, code)).toBe(true);
    expect(messageForCode(code)).not.toBe(MESSAGES.unknown);
  });

  it("has no numbers in any message", () => {
    for (const text of Object.values(MESSAGES)) expect(text).not.toMatch(/\d/);
  });

  it("falls back to the generic text for unknown codes, including prototype keys", () => {
    for (const code of ["no_such_code", "constructor", "__proto__", "toString"]) {
      expect(messageForCode(code)).toBe(MESSAGES.unknown);
    }
  });

  it("never shows the server's text", () => {
    const error = new ApiError({ status: 400, code: "weird", reason: "<b>server text</b>" });
    expect(errorMessage(error)).toBe(MESSAGES.unknown);
  });

  it("maps the client-side cases", () => {
    expect(errorMessage(apiError(422, "validation_error"))).toBe(MESSAGES.validation_error);
    expect(errorMessage(new TypeError("Failed to fetch"))).toBe(MESSAGES.network);
    expect(errorMessage(new ReauthenticationCancelled())).toBe(MESSAGES.reauthentication_cancelled);
    expect(errorMessage(new IdentityChanged())).toBe(MESSAGES.identity_changed);
    expect(errorMessage(new Error("x"))).toBe(MESSAGES.unknown);
  });

  it("adds a rough retry time to busy and rate-limit errors", () => {
    expect(errorMessage(apiError(429, "rate_limited", 300))).toBe(
      "Too many attempts. Try again in a few minutes.",
    );
    expect(errorMessage(apiError(503, "hashing_busy", 2))).toBe(
      "The server is busy. Try again in a few seconds.",
    );
    expect(errorMessage(apiError(503, "unknown"))).toBe("The server is busy. Try again later.");
  });

  it.each([
    [undefined, "Try again later."],
    [0, "Try again in a few seconds."],
    [10, "Try again in a few seconds."],
    [11, "Try again in about a minute."],
    [90, "Try again in about a minute."],
    [91, "Try again in a few minutes."],
    [600, "Try again in a few minutes."],
    [601, "Try again later."],
  ])("retry after %s seconds reads %s", (seconds, text) => {
    expect(retryAfterText(seconds)).toBe(text);
  });
});

describe("weak_password by reason", () => {
  const weak = (reason?: string) => new ApiError({ status: 422, code: "weak_password", reason });

  it.each(Object.entries(WEAK_PASSWORD_MESSAGES))("%s has its own text", (reason, text) => {
    expect(errorMessage(weak(reason))).toBe(text);
  });

  it("covers every reason the server sends (security/passwords.py)", () => {
    expect(Object.keys(WEAK_PASSWORD_MESSAGES).sort()).toEqual([
      "too_common",
      "too_long",
      "too_short",
    ]);
  });

  it.each([undefined, "too_weird", "constructor", "__proto__"])(
    "reason %j falls back to the code's text",
    (reason) => {
      expect(errorMessage(weak(reason))).toBe(MESSAGES.weak_password);
    },
  );

  it("has no numbers in any reason text", () => {
    for (const text of Object.values(WEAK_PASSWORD_MESSAGES)) expect(text).not.toMatch(/\d/);
  });

  it("a reason on another code changes nothing", () => {
    const other = new ApiError({ status: 422, code: "invalid_dataset", reason: "too_short" });
    expect(errorMessage(other)).toBe(MESSAGES.invalid_dataset);
  });
});

describe("invitation errors (none falls through to the generic text)", () => {
  it.each(INVITATION_CREATE_CODES)("create: %s", (code) => {
    const text = invitationErrorMessage("create", apiError(403, code));
    expect(text).not.toBe(MESSAGES.unknown);
    expect(text).not.toMatch(/\d/);
  });

  it.each(INVITATION_REVOKE_CODES)("revoke: %s", (code) => {
    const text = invitationErrorMessage("revoke", apiError(403, code));
    expect(text).not.toBe(MESSAGES.unknown);
  });

  it("the context texts where the general one would mislead", () => {
    expect(invitationErrorMessage("create", apiError(403, "forbidden"))).toBe(
      INVITATION_MESSAGES.create_forbidden,
    );
    expect(invitationErrorMessage("revoke", apiError(403, "forbidden"))).toBe(
      INVITATION_MESSAGES.revoke_forbidden,
    );
    expect(invitationErrorMessage("revoke", apiError(404, "not_found"))).toBe(
      INVITATION_MESSAGES.revoke_not_found,
    );
    expect(invitationErrorMessage("create", new TypeError("Failed to fetch"))).toBe(
      INVITATION_MESSAGES.unconfirmed,
    );
    expect(invitationErrorMessage("create", new ReauthenticationCancelled())).toBe(
      MESSAGES.reauthentication_cancelled,
    );
  });

  it("the code lists only hold codes the API knows (error-codes.json) or the client's own", () => {
    const known = new Set([...codes, "validation_error"]);
    for (const code of [...INVITATION_CREATE_CODES, ...INVITATION_REVOKE_CODES]) {
      expect(known.has(code)).toBe(true);
    }
  });
});

describe("project errors (none falls through to the generic text)", () => {
  it.each([
    ...PROJECT_CREATE_CODES.map((code) => ["create", code] as const),
    ...PROJECT_UPDATE_CODES.map((code) => ["update", code] as const),
    ...PROJECT_DELETE_CODES.map((code) => ["delete", code] as const),
  ])("%s: %s", (action, code) => {
    const text = projectErrorMessage(action, apiError(409, code));
    expect(text).not.toBe(MESSAGES.unknown);
    expect(text).not.toMatch(/\d/);
  });

  it("the context texts", () => {
    expect(projectErrorMessage("update", apiError(409, "name_taken"))).toBe(
      PROJECT_MESSAGES.name_taken,
    );
    expect(projectErrorMessage("delete", apiError(403, "forbidden"))).toBe(
      PROJECT_MESSAGES.forbidden,
    );
    expect(projectErrorMessage("update", apiError(404, "not_found"))).toBe(
      PROJECT_MESSAGES.not_found,
    );
    // Creating: a 404 is the organization, not the project.
    expect(projectErrorMessage("create", apiError(404, "not_found"))).toBe(MESSAGES.not_found);
    expect(projectErrorMessage("delete", apiError(409, "project_has_foreign_datasets"))).toBe(
      MESSAGES.project_has_foreign_datasets,
    );
    for (const action of ["create", "update", "delete"] as const) {
      expect(projectErrorMessage(action, new TypeError("Failed to fetch"))).toBe(
        PROJECT_MESSAGES[`${action}_unconfirmed`],
      );
    }
  });

  it("the code lists only hold codes the API knows or the client's own", () => {
    const known = new Set([...codes, "validation_error"]);
    for (const code of [
      ...PROJECT_CREATE_CODES,
      ...PROJECT_UPDATE_CODES,
      ...PROJECT_DELETE_CODES,
    ]) {
      expect(known.has(code)).toBe(true);
    }
  });
});

describe("account errors (none falls through to the generic text)", () => {
  it.each(PASSWORD_CHANGE_CODES)("password: %s", (code) => {
    expect(accountErrorMessage("password", apiError(422, code))).not.toBe(MESSAGES.unknown);
  });

  it.each(Object.keys(WEAK_PASSWORD_MESSAGES))("password: weak_password, %s", (reason) => {
    const error = new ApiError({ status: 422, code: "weak_password", reason });
    expect(accountErrorMessage("password", error)).toBe(
      WEAK_PASSWORD_MESSAGES[reason as keyof typeof WEAK_PASSWORD_MESSAGES],
    );
  });

  it.each(SESSION_REVOKE_CODES)("revoke: %s", (code) => {
    expect(accountErrorMessage("revoke", apiError(404, code))).not.toBe(MESSAGES.unknown);
  });

  it.each(SESSION_REVOKE_OTHERS_CODES)("revoke others: %s", (code) => {
    expect(accountErrorMessage("revoke_others", apiError(403, code))).not.toBe(MESSAGES.unknown);
  });

  it("a session that is gone says so; the server being busy says when to retry", () => {
    expect(accountErrorMessage("revoke", apiError(404, "not_found"))).toBe(
      ACCOUNT_MESSAGES.session_not_found,
    );
    expect(accountErrorMessage("password", apiError(503, "hashing_busy", 3))).toBe(
      "The server is busy. Try again in a few seconds.",
    );
  });

  it("the code lists only hold codes the API knows (error-codes.json) or the client's own", () => {
    const known = new Set([...codes, "validation_error"]);
    for (const code of [
      ...PASSWORD_CHANGE_CODES,
      ...SESSION_REVOKE_CODES,
      ...SESSION_REVOKE_OTHERS_CODES,
    ]) {
      expect(known.has(code)).toBe(true);
    }
  });
});

describe("dataset upload errors (none falls through to the generic text)", () => {
  // Every reason the server raises (routers/datasets.py, services/datasets.py): 14.
  const SERVER_REASONS = [
    "not_json",
    "too_deep",
    "not_an_object",
    "non_finite_number",
    "items_not_a_list",
    "no_items",
    "too_many_rows",
    "item_not_an_object",
    "invalid_unicode",
    "invalid_column_name",
    "too_many_columns",
    "duplicate_column",
    "nested_value",
    "value_too_long",
  ];

  it("has a text for exactly the server's reasons", () => {
    expect(Object.keys(DATASET_REASON_MESSAGES).sort()).toEqual([...SERVER_REASONS].sort());
  });

  it.each(SERVER_REASONS)("invalid_dataset, %s", (reason) => {
    const error = new ApiError({ status: 422, code: "invalid_dataset", reason });
    expect(datasetUploadErrorMessage(error)).toBe(
      DATASET_REASON_MESSAGES[reason as keyof typeof DATASET_REASON_MESSAGES],
    );
    expect(datasetUploadErrorMessage(error)).not.toMatch(/\d/);
  });

  it.each(DATASET_UPLOAD_CODES)("%s", (code) => {
    const text = datasetUploadErrorMessage(apiError(422, code));
    expect(text).not.toBe(MESSAGES.unknown);
  });

  it("an unknown reason falls back to the code's text", () => {
    const error = new ApiError({ status: 422, code: "invalid_dataset", reason: "new_rule" });
    expect(datasetUploadErrorMessage(error)).toBe(MESSAGES.invalid_dataset);
  });

  it("cancelled or no answer: the outcome is unknown", () => {
    expect(datasetUploadErrorMessage(new DOMException("x", "AbortError"))).toBe(
      DATASET_MESSAGES.unconfirmed,
    );
    expect(datasetUploadErrorMessage(new TypeError("Failed to fetch"))).toBe(
      DATASET_MESSAGES.unconfirmed,
    );
  });

  it("the code list only holds codes the API knows or the client's own", () => {
    const known = new Set([...codes, "validation_error"]);
    for (const code of DATASET_UPLOAD_CODES) expect(known.has(code)).toBe(true);
  });
});
