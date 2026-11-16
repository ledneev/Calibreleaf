import { focusManager, type QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getGetSessionUrl,
  onUnauthenticated,
  type SessionOut,
  type UnauthenticatedReason,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { StrictMode } from "react";
import { createMemoryRouter, type RouteObject, RouterProvider } from "react-router";
import { createQueryClient } from "@/shared/api/query-client";
import { server } from "@/test/msw-server";

// Helpers for tests that render a route tree with the real query client and MSW: sessions,
// users, navigation records and cache inspection. Feature harnesses add their own pages.

export const USER_A = { id: "aaaaaaaa-0000-0000-0000-000000000001", email: "alice@example.com" };
export const USER_B = { id: "bbbbbbbb-0000-0000-0000-000000000002", email: "bob@example.com" };

export const sessionOf = (user: typeof USER_A, token: string): SessionOut => ({
  user,
  organizations: [],
  csrf_token: token,
  reauthentication_remaining_seconds: 600,
});

export const ok = (user: typeof USER_A, token: string) => () =>
  HttpResponse.json(sessionOf(user, token));
export const status = (code: number, errorCode: string) => () =>
  HttpResponse.json({ error: { code: errorCode } }, { status: code });
export const unauthenticated = status(401, "not_authenticated");

/** Answers GET /session from a list (the last answer repeats) and counts the calls. */
export function sessionEndpoint(responses: (() => Response)[]) {
  let calls = 0;
  server.use(
    http.get(getGetSessionUrl(), () => {
      calls += 1;
      const respond = responses[Math.min(calls - 1, responses.length - 1)];
      if (!respond) throw new Error("sessionEndpoint needs at least one response");
      return respond();
    }),
  );
  return { calls: () => calls };
}

export function renderRoutes(
  path: string,
  tree: RouteObject[],
  { strict = false }: { strict?: boolean } = {},
) {
  const queryClient = createQueryClient();
  const router = createMemoryRouter(tree, { initialEntries: [path] });
  // One entry per completed navigation: a second <Navigate> would show up here.
  const navigations: string[] = [];
  let lastKey = router.state.location.key;
  router.subscribe((state) => {
    if (state.location.key === lastKey) return;
    lastKey = state.location.key;
    navigations.push(state.location.pathname + state.location.search);
  });
  const app = (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
  const { unmount } = render(strict ? <StrictMode>{app}</StrictMode> : app);
  const address = () => router.state.location.pathname + router.state.location.search;
  return { router, queryClient, navigations, address, unmount };
}

export function recordEvents() {
  const events: UnauthenticatedReason[] = [];
  onUnauthenticated((reason) => events.push(reason));
  return events;
}

/**
 * Every entry of both caches as text: query keys and data, mutation keys, variables and data.
 * All of them, not a list of known keys, so data under a key no test thought of is caught too.
 */
export function cacheEntries(queryClient: QueryClient): string[] {
  const queries = queryClient
    .getQueryCache()
    .getAll()
    .map((query) => JSON.stringify(["query", query.queryKey, query.state.data]));
  const mutations = queryClient
    .getMutationCache()
    .getAll()
    .map((mutation) =>
      JSON.stringify([
        "mutation",
        mutation.options.mutationKey,
        mutation.state.variables,
        mutation.state.data,
      ]),
    );
  return [...queries, ...mutations];
}

/** Entries of either cache that name the user (id or e-mail). */
export function cacheMentions(queryClient: QueryClient, user: typeof USER_A): string[] {
  return cacheEntries(queryClient).filter(
    (entry) => entry.includes(user.id) || entry.includes(user.email),
  );
}

export function cacheMentionsUserA(queryClient: QueryClient): string[] {
  return cacheMentions(queryClient, USER_A);
}

/** A query only user A could have loaded. */
export function seedForeignQuery(queryClient: QueryClient): void {
  queryClient.setQueryData([`/api/orgs/${USER_A.id}/projects`], [{ created_by: USER_A.id }]);
}

/** Makes the loaded session stale and brings the tab back into focus. */
export function returnToTabLater(): void {
  vi.setSystemTime(Date.now() + 31_000);
  focusManager.setFocused(false);
  focusManager.setFocused(true);
}

/** Lets pending requests and renders settle, to check that nothing else happens. */
export async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 50));
}

/** Signs out the way a user does: the account menu at the foot of the sidebar, then Sign out. */
export async function signOutFromMenu(): Promise<void> {
  await userEvent.click(await screen.findByRole("button", { name: /^Account: / }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Sign out" }));
}
