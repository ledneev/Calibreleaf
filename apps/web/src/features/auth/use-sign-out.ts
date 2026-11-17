import { hashKey, type QueryClient, useQueryClient } from "@tanstack/react-query";
import { ApiError, getGetSessionQueryKey, useLogout } from "api-client";
import { useNavigate } from "react-router";
import { SIGN_IN_PATH } from "./routes";
import { peekSessionEnd } from "./session-end";

/**
 * `POST /api/auth/logout` from the account controls. The wrapper erases the token without an
 * event, so the cache is cleared here (I6). A failed sign-out (5xx, 429, network) changes
 * nothing: the token and the cache stay and the error is shown.
 *
 * The callbacks go to `mutate()`, not to the hook (plan review M4): another screen (the
 * invitation page) signs out without leaving its page, and a callback given to `mutate()` does
 * not run once the component is gone (docs/frontend-rules.md).
 */
export function useSignOut() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const logout = useLogout({ mutation: { gcTime: 0 } });
  const signOut = () => {
    logout.mutate(undefined, {
      onSuccess: () => {
        queryClient.clear();
        void navigate(SIGN_IN_PATH, { replace: true });
      },
      onError: (error) => {
        // A 401 the wrapper reported has cleared the cache and recorded a reason: the guard
        // goes to sign-in with its notice. The listener runs inside the request, before this
        // callback, so the store already holds that reason. The wrapper reports none without a
        // token or for an older generation (F6), and the page would stay as it is.
        if (isSessionAlreadyGone(error) && peekSessionEnd() === null) {
          forgetSessionAndAskAgain(queryClient);
        }
      },
    });
  };
  return { signOut, isPending: logout.isPending, isError: logout.isError, error: logout.error };
}

/**
 * Drops every cached answer and makes the guard ask `GET /session` again; its `401` sends the
 * user to sign-in with `next`, so the guard stays the one place that leaves a page for sign-in
 * when a session ends (Р-2b-10). `clear()` alone would not do: removing a query notifies no
 * observer, so the guard would not render again. Resetting the session query does notify it.
 */
function forgetSessionAndAskAgain(queryClient: QueryClient): void {
  const sessionHash = hashKey(getGetSessionQueryKey());
  const cache = queryClient.getQueryCache();
  for (const query of cache.getAll()) {
    if (query.queryHash === sessionHash) continue;
    // A query a mounted page observes is never removed (ADR-0006, "The organization guard";
    // PR-2b-1 security review L3): its observer would rebuild it on the next render and ask
    // again. It is reset instead: the data is gone at once, the observer is notified, nothing is
    // fetched, and the cache drops it after the page unmounts. Unobserved queries go now.
    if (query.getObserversCount() === 0) cache.remove(query);
    else query.reset();
  }
  void queryClient.resetQueries({ queryKey: getGetSessionQueryKey(), exact: true });
}

/**
 * A `401` means the session was already gone, so the sign-out error itself is not shown (F9):
 * either the guard shows sign-in with its notice, or (no event, F6) it goes there after clear().
 */
export function isSessionAlreadyGone(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
