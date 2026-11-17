import { hashKey, type QueryClient, type QueryKey } from "@tanstack/react-query";
import { ApiError } from "api-client";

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
}
