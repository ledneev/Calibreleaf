import type { QueryClient } from "@tanstack/react-query";
import { getGetSessionQueryKey, type SessionOut } from "api-client";
import { recordReauthWindow } from "@/shared/auth/reauth-deadline";
import { clearSessionEnd } from "@/shared/auth/session-end";

/**
 * A new session from a sign-in response (`POST /api/auth/login`, and `accept-new` of an
 * invitation): a cache with nothing of anyone else, then the fresh session, so the next page
 * renders from the response without asking again (F4 of PR-2a-2). The cache may still hold
 * another user's data: an expiry nobody noticed, a sign-in on top of a guest page that read
 * something. Also starts the re-authentication window and drops a recorded session-end reason.
 *
 * Call it only from a callback given to `mutate()` (docs/frontend-rules.md, F3): a hook-level
 * callback still runs after the component is gone and would write into a newer cache.
 */
export function adoptSession(queryClient: QueryClient, session: SessionOut): void {
  queryClient.clear();
  queryClient.setQueryData(getGetSessionQueryKey(), session);
  recordReauthWindow(session.reauthentication_remaining_seconds);
  clearSessionEnd();
}
