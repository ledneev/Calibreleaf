import { ApiError, getGetSessionQueryKey } from "api-client";
import { QueryClient } from "@tanstack/react-query";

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
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetryQuery },
      // Mutations are never retried by the cache: the fetch wrapper alone decides when a
      // repeated write is safe.
      mutations: { retry: 0 },
    },
  });
  // refetchOnWindowFocus stays on (library default): coming back to the tab reloads the session
  // and its re-authentication deadline, which may have stalled while the computer slept.
  queryClient.setQueryDefaults(getGetSessionQueryKey(), { staleTime: SESSION_STALE_TIME_MS });
  return queryClient;
}
