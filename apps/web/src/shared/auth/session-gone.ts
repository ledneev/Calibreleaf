import { hashKey, type QueryClient, type QueryKey } from "@tanstack/react-query";
import { ApiError, getGetSessionQueryKey } from "api-client";
import { mutationObserverCount } from "@/shared/api/mutation-observers";

/**
 * A `401` means the session was already gone, so an error of signing out (or of revoking this
 * tab's own session) is not shown (F9): the guard shows sign-in, with its notice after an event.
 */
export function isSessionAlreadyGone(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

/**
 * Drops every cached answer without removing a query a mounted component observes (ADR-0006,
 * "The organization guard"; PR-2b-1 security review L3). A removed query that is still observed
 * is rebuilt on its observer's next render and fetched again; so unobserved queries are removed
 * and observed ones are reset: their data is gone at once, the observer is notified, nothing is
 * fetched, and the cache drops them after their component unmounts. `except` keeps one query
 * untouched (the caller resets it itself).
 */
export function emptyCache(queryClient: QueryClient, { except }: { except?: QueryKey } = {}): void {
  const kept = except === undefined ? null : hashKey(except);
  const cache = queryClient.getQueryCache();
  for (const query of cache.getAll()) {
    if (query.queryHash === kept) continue;
    if (query.getObserversCount() === 0) cache.remove(query);
    else query.reset();
  }
  // Mutations (security review INFO-4): a finished one nobody observes goes, its variables and
  // data with it, whatever gcTime its hook set. A pending one stays (removing it would not stop
  // its request), and so does one a mounted component observes. Only for a client that counts
  // observers (createQueryClient); `remove` is typed but marked internal in query-core.
  const mutations = queryClient.getMutationCache();
  for (const mutation of mutations.getAll()) {
    if (mutation.state.status === "pending") continue;
    if (mutationObserverCount(queryClient, mutation) === 0) mutations.remove(mutation);
  }
}

/**
 * Empties the cache and makes the guard ask `GET /session` again; its `401` sends the user to
 * sign-in with `next`, so the guard stays the one place that leaves a page for sign-in when a
 * session ends (Р-2b-10). `clear()` alone would not do: removing a query notifies no observer,
 * so the guard would not render again. Resetting the session query does notify it.
 */
export function forgetSessionAndAskAgain(queryClient: QueryClient): void {
  emptyCache(queryClient, { except: getGetSessionQueryKey() });
  void queryClient.resetQueries({ queryKey: getGetSessionQueryKey(), exact: true });
}
