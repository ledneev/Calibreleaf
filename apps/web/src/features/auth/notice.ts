import { MESSAGES } from "@/shared/api/errors";

/**
 * The sign-in page's notice for a recorded reason: a fixed text per value, no names, e-mails or
 * numbers (decision Р6). Anything else, including no reason, shows no notice.
 */
export function sessionEndNotice(reason: string | null): string | null {
  switch (reason) {
    case "identity_changed":
      return MESSAGES.identity_changed;
    case "session_expired":
      return MESSAGES.not_authenticated;
    default:
      return null;
  }
}
