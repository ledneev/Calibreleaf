import { ApiError, getGetSessionQueryKey, type SessionOut } from "api-client";
import { QueryCache, QueryClient, hashKey } from "@tanstack/react-query";
import { recordReauthWindow } from "@/shared/auth/reauth-deadline";
import { trackMutationObservers } from "./mutation-observers";

/** Queries are retried at most once. */
const MAX_QUERY_RETRIES = 1;

/** The session is refetched when it is older than this and the tab regains focus. */
export const SESSION_STALE_TIME_MS = 30_000;

/**
 * Retry a query only when a second attempt can help: a network failure (fetch rejects with a
 * TypeError) or a 5xx. A 4xx says the request itself is wrong or not allowed; the library
 * default (three retries on any error) would repeat it.
 */
export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (failureCount >= MAX_QUERY_RETRIES) return false;
  if (error instanceof ApiError) return error.status >= 500;
  return error instanceof TypeError;
}

export function createQueryClient(): QueryClient {
  const sessionHash = hashKey(getGetSessionQueryKey());
  const queryClient = new QueryClient({
    // Runs when a fetched response arrives: the moment the re-authentication window is counted
    // from. setQueryData (the sign-in response) does not come here; sign-in records it itself.
    queryCache: new QueryCache({
      onSuccess: (data, query) => {
        if (query.queryHash === sessionHash) {
          recordReauthWindow((data as SessionOut).reauthentication_remaining_seconds);
        }
      },
    }),
    defaultOptions: {
      queries: { retry: shouldRetryQuery },
      // Mutations are never retried by the cache: the fetch wrapper alone decides when a
      // repeated write is safe.
      // gcTime 0: a finished mutation nobody observes leaves the cache at the next tick, data and
      // variables with it (the documented option; the removal rule is from query-core's
      // Mutation.optionalRemove: no observer and not pending). A hook may still set a longer one.
      mutations: { retry: 0, gcTime: 0 },
    },
  });
  // refetchOnWindowFocus stays on (library default): coming back to the tab reloads the session
  // and its re-authentication deadline, which may have stalled while the computer slept.
  trackMutationObservers(queryClient);
  queryClient.setQueryDefaults(getGetSessionQueryKey(), { staleTime: SESSION_STALE_TIME_MS });
  return queryClient;
}
