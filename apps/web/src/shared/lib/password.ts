import type { PasswordPolicy } from "api-client";

// A new password's length the way the server counts it: Unicode code points of the text as typed,
// not normalized and not trimmed (security/passwords.py, Python `len`; `PasswordPolicy` docs).
// `value.length` and the `minLength`/`maxLength` attributes count UTF-16 units instead, so an emoji
// would count twice: never use them for the policy (plan review M7).

export function passwordLength(value: string): number {
  // Code points on purpose, not graphemes (Intl.Segmenter): the server counts code points, so
  // "e" plus a combining accent is two characters for it too.
  return Array.from(value).length;
}

/** The server's `weak_password` reason this length would get, or null if the length is fine. */
export function lengthProblem(
  value: string,
  policy: PasswordPolicy,
): "too_short" | "too_long" | null {
  const length = passwordLength(value);
  if (length < policy.min_length) return "too_short";
  if (length > policy.max_length) return "too_long";
  return null;
}

/**
 * The hint under a new-password field. The numbers come from the API (`password_policy` of the
 * invitation preview, `GET /api/limits`), never from the code (ADR-0006, API layer). Common
 * passwords are refused by the server only; the hint says so without a list.
 */
export function passwordHint(policy: PasswordPolicy): string {
  return `Use ${String(policy.min_length)} to ${String(policy.max_length)} characters. Very common passwords are not accepted.`;
}
