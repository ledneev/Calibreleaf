import { ApiError, IdentityChanged, ReauthenticationCancelled } from "api-client";
import codesFile from "../../../../../packages/api-client/error-codes.json?raw";
import {
  errorMessage,
  MESSAGES,
  messageForCode,
  retryAfterText,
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
