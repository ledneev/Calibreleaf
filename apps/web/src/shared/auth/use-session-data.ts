import { type SessionOut, useGetSession } from "api-client";

/**
 * The session for controls under the session guard (the account menu, the organization
 * switcher): read from the cache, never fetched by them. RequireSession is the one observer that
 * asks GET /session. A second fetching observer would, after a sign-out's clear(), rebuild the
 * query when it re-renders and ask once more while the old page is still on screen during the
 * transition to sign-in.
 */
export function useSessionData(): SessionOut | undefined {
  return useGetSession({ query: { enabled: false } }).data;
}
