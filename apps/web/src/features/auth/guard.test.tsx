import { focusManager, type QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getGetSessionUrl,
  getSession,
  onUnauthenticated,
  type SessionOut,
  type UnauthenticatedReason,
  useGetSession,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { createMemoryRouter, type RouteObject, RouterProvider } from "react-router";
import { appRoutes, routes } from "@/router";
import { createQueryClient } from "@/shared/api/query-client";
import { MESSAGES } from "@/shared/api/errors";
import { server } from "@/test/msw-server";
import { peekSessionEnd, recordSessionEnd } from "./session-end";

// The real route tree (root layout with SessionEvents, /sign-in, RequireSession) with test pages
// that read the session through the generated hook, as real pages will (Д1).

const USER_A = { id: "aaaaaaaa-0000-0000-0000-000000000001", email: "alice@example.com" };
const USER_B = { id: "bbbbbbbb-0000-0000-0000-000000000002", email: "bob@example.com" };

const sessionOf = (user: typeof USER_A, token: string): SessionOut => ({
  user,
  organizations: [],
  csrf_token: token,
  reauthentication_remaining_seconds: 600,
});

const ok = (user: typeof USER_A, token: string) => () => HttpResponse.json(sessionOf(user, token));
const status = (code: number, errorCode: string) => () =>
  HttpResponse.json({ error: { code: errorCode } }, { status: code });
const unauthenticated = status(401, "not_authenticated");

/** Answers GET /session from a list (the last answer repeats) and counts the calls. */
function sessionEndpoint(responses: (() => Response)[]) {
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

function ProjectsPage() {
  const session = useGetSession();
  return (
    <main>
      <h1>Projects</h1>
      <p>{session.data?.user.email}</p>
    </main>
  );
}

function HomePage() {
  return <h1>Home</h1>;
}

const testPages: RouteObject[] = [
  { path: "/", Component: HomePage },
  { path: "/projects", Component: ProjectsPage },
];

function renderRoutes(path: string, tree: RouteObject[] = appRoutes(testPages)) {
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
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  const address = () => router.state.location.pathname + router.state.location.search;
  return { router, queryClient, navigations, address };
}

function recordEvents() {
  const events: UnauthenticatedReason[] = [];
  onUnauthenticated((reason) => events.push(reason));
  return events;
}

/** Anything of user A left in the cache: a key or a value that names A's id or e-mail. */
function cacheMentionsUserA(queryClient: QueryClient): string[] {
  return queryClient
    .getQueryCache()
    .getAll()
    .map((query) => JSON.stringify([query.queryKey, query.state.data]))
    .filter((entry) => entry.includes(USER_A.id) || entry.includes(USER_A.email));
}

/** A query only user A could have loaded. */
function seedForeignQuery(queryClient: QueryClient): void {
  queryClient.setQueryData([`/api/orgs/${USER_A.id}/projects`], [{ created_by: USER_A.id }]);
}

/** Makes the loaded session stale and brings the tab back into focus. */
function returnToTabLater(): void {
  vi.setSystemTime(Date.now() + 31_000);
  focusManager.setFocused(false);
  focusManager.setFocused(true);
}

/** Lets pending requests and renders settle, to check that nothing else happens. */
async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 50));
}

describe("guest", () => {
  test("a protected page sends a guest to sign-in with next, once, without an event", async () => {
    const session = sessionEndpoint([unauthenticated]);
    const events = recordEvents();
    const { address, navigations } = renderRoutes("/projects?x=1");

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe("/sign-in?next=%2Fprojects%3Fx%3D1");
    await settle();
    expect(navigations).toEqual(["/sign-in?next=%2Fprojects%3Fx%3D1"]);
    expect(events).toEqual([]);
    expect(peekSessionEnd()).toBeNull();
    // The guard's request and the sign-in page's own one; no loop.
    expect(session.calls()).toBe(2);
  });

  test("a guest on /sign-in stays there", async () => {
    const session = sessionEndpoint([unauthenticated]);
    const { address, navigations } = renderRoutes("/sign-in");

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(address()).toBe("/sign-in");
    expect(navigations).toEqual([]);
    expect(session.calls()).toBe(1);
  });

  test("the app's own routes guard / too", async () => {
    sessionEndpoint([unauthenticated]);
    const { address } = renderRoutes("/", routes);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe("/sign-in?next=%2F");
  });
});

describe("session ends while a page is open", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("expiry on returning to the tab: cache cleared, reason recorded, one transition", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    const events = recordEvents();
    const { address, navigations, queryClient } = renderRoutes("/projects?x=1");
    expect(await screen.findByText(USER_A.email)).toBeInTheDocument();
    seedForeignQuery(queryClient);

    returnToTabLater();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(events).toEqual(["session_expired"]);
    expect(peekSessionEnd()).toBe("session_expired");
    expect(address()).toBe("/sign-in?next=%2Fprojects%3Fx%3D1");
    await settle();
    // The event and the 401 of the same request: one replace, not two transitions.
    expect(navigations).toEqual(["/sign-in?next=%2Fprojects%3Fx%3D1"]);
    expect(cacheMentionsUserA(queryClient)).toEqual([]);
    // Load, the refetch on focus, then /sign-in asks again after clear() (Д1).
    expect(session.calls()).toBe(3);
  });

  test("another user behind the cookie: sign-in without next, nothing of A left", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a"), ok(USER_B, "tok-b")]);
    const events = recordEvents();
    const { address, navigations, queryClient } = renderRoutes("/projects?x=1");
    expect(await screen.findByText(USER_A.email)).toBeInTheDocument();
    seedForeignQuery(queryClient);

    returnToTabLater();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(events).toEqual(["identity_changed"]);
    expect(peekSessionEnd()).toBe("identity_changed");
    expect(address()).toBe("/sign-in");
    await waitFor(() => {
      expect(session.calls()).toBe(3);
    });
    await settle();
    // B's live session does not take the page away while the reason is there (Р1).
    expect(address()).toBe("/sign-in");
    expect(navigations).toEqual(["/sign-in"]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(cacheMentionsUserA(queryClient)).toEqual([]);
  });
});

describe("events on a public route", () => {
  test("clear the cache but record no reason", async () => {
    // A token is held (A signed in), then the sign-in page's own request finds the session gone.
    sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    await getSession();
    const events = recordEvents();
    const { address, queryClient } = renderRoutes("/sign-in");
    seedForeignQuery(queryClient);

    await waitFor(() => {
      expect(events).toEqual(["session_expired"]);
    });
    expect(cacheMentionsUserA(queryClient)).toEqual([]);
    expect(peekSessionEnd()).toBeNull();
    await settle();
    expect(address()).toBe("/sign-in");
  });
});

describe("session errors", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("a 5xx shows an error with retry and no transition; retry loads the page", async () => {
    const session = sessionEndpoint([
      status(503, "unknown"),
      status(503, "unknown"),
      ok(USER_A, "tok-a"),
    ]);
    const { address, navigations } = renderRoutes("/projects");

    // One automatic retry after a 5xx (shouldRetryQuery), about a second apart.
    const alert = await screen.findByRole("alert", {}, { timeout: 3000 });
    expect(alert).toHaveTextContent(MESSAGES.hashing_busy);
    expect(address()).toBe("/projects");
    expect(navigations).toEqual([]);
    expect(session.calls()).toBe(2);

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(USER_A.email)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("a network failure shows the network message", async () => {
    server.use(http.get(getGetSessionUrl(), () => HttpResponse.error()));
    renderRoutes("/projects");
    expect(await screen.findByRole("alert", {}, { timeout: 3000 })).toHaveTextContent(
      MESSAGES.network,
    );
  });

  test("a page that throws shows a fixed message, not the error's text", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    function Broken(): never {
      throw new Error("secret detail of the failure");
    }
    renderRoutes("/broken", appRoutes([{ path: "/broken", Component: Broken }]));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(MESSAGES.unknown);
    expect(alert).not.toHaveTextContent("secret detail");
    expect(screen.getByRole("button", { name: "Reload the page" })).toBeInTheDocument();
  });
});

describe("/sign-in with a live session", () => {
  test("goes to next when nothing was recorded", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    const { address, navigations } = renderRoutes("/sign-in?next=%2Fprojects%3Fx%3D1");
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(address()).toBe("/projects?x=1");
    expect(navigations).toEqual(["/projects?x=1"]);
  });

  test("goes to / without next, and for a next on another origin", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    const { address } = renderRoutes("/sign-in?next=%2F%2Fevil.example%2Fx");
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(address()).toBe("/");
  });

  test("stays while a reason is recorded", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a")]);
    recordSessionEnd("identity_changed");
    const { address } = renderRoutes("/sign-in?next=%2Fprojects");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await waitFor(() => {
      expect(session.calls()).toBe(1);
    });
    await settle();
    expect(address()).toBe("/sign-in?next=%2Fprojects");
  });

  test("a recorded reason sends a protected page to sign-in without asking the session", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a")]);
    recordSessionEnd("session_expired");
    const { address } = renderRoutes("/projects");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe("/sign-in?next=%2Fprojects");
    await settle();
    // Only the sign-in page asked; the guard went by the reason.
    expect(session.calls()).toBe(1);
  });
});
