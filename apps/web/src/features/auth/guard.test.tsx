import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { getGetSessionUrl, getListSessionsUrl, getSession, listSessions } from "api-client";
import { http, HttpResponse } from "msw/http";
import type { RouteObject } from "react-router";
import { RootLayout } from "@/RootLayout";
import { routes, appRoutes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { server } from "@/test/msw-server";
import { RequireSession } from "./RequireSession";
import { SignInPage } from "./SignInPage";
import { HomePage, ProjectsPage } from "./test-pages";
import { peekSessionEnd, recordSessionEnd } from "@/shared/auth/session-end";
import {
  cacheMentionsUserA,
  ok,
  recordEvents,
  renderRoutes,
  returnToTabLater,
  seedForeignQuery,
  sessionEndpoint,
  settle,
  status,
  unauthenticated,
  USER_A,
  USER_B,
} from "./test-harness";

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
    // The sign-in page took the recorded reason and shows it (the store is used up on mount).
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.not_authenticated);
    expect(peekSessionEnd()).toBeNull();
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
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.identity_changed);
    expect(peekSessionEnd()).toBeNull();
    expect(address()).toBe("/sign-in");
    await waitFor(() => {
      expect(session.calls()).toBe(3);
    });
    await settle();
    // B's live session does not take the page away while the reason is there (Р1).
    expect(address()).toBe("/sign-in");
    expect(navigations).toEqual(["/sign-in"]);
    // The notice only: no error screen of the guard.
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(cacheMentionsUserA(queryClient)).toEqual([]);
  });

  test("a 401 of another request re-renders the guard through the store alone", async () => {
    // Not GET /session: the guard's own query gets no update, only the recorded reason can move
    // it (the store's subscription, not a read of a snapshot at render time).
    sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    server.use(http.get(getListSessionsUrl(), unauthenticated));
    const { address } = renderRoutes("/projects");
    expect(await screen.findByText(USER_A.email)).toBeInTheDocument();

    await act(async () => {
      await listSessions().catch(() => undefined);
    });

    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.not_authenticated);
    expect(address()).toBe("/sign-in?next=%2Fprojects");
  });

  test("a failed background refetch with data keeps the page (decision Р7)", async () => {
    // Load, the refetch on focus and its one retry.
    const session = sessionEndpoint([
      ok(USER_A, "tok-a"),
      status(503, "unknown"),
      status(503, "unknown"),
    ]);
    const { address, navigations } = renderRoutes("/projects");
    expect(await screen.findByText(USER_A.email)).toBeInTheDocument();

    returnToTabLater();

    await waitFor(
      () => {
        expect(session.calls()).toBe(3);
      },
      { timeout: 3000 },
    );
    await settle();
    expect(screen.getByText(USER_A.email)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(address()).toBe("/projects");
    expect(navigations).toEqual([]);
  });
});

describe("events on a public route", () => {
  // "/%73ign-in" is the sign-in page for the router too (re-review I3 of PR-2a-2).
  test.each(["/sign-in", "/%73ign-in"])(
    "on %s: clear the cache but record no reason",
    async (path) => {
      // A token is held (A signed in), then the sign-in page's own request finds the session gone.
      sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
      await getSession();
      const events = recordEvents();
      const { address, queryClient } = renderRoutes(path);
      seedForeignQuery(queryClient);

      await waitFor(() => {
        expect(events).toEqual(["session_expired"]);
      });
      expect(cacheMentionsUserA(queryClient)).toEqual([]);
      expect(peekSessionEnd()).toBeNull();
      await settle();
      expect(address()).toBe(path);
    },
  );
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

describe("an event during a transition (decision Р9)", () => {
  // A lazy route keeps the old location until its code has loaded. SessionEvents goes by the
  // destination of the pending transition, not the page that is still on screen.
  function gate() {
    let open: () => void = () => undefined;
    const opened = new Promise<void>((resolve) => {
      open = resolve;
    });
    return { opened, open };
  }

  test.each([
    ["identity_changed", ok(USER_B, "tok-b"), "/sign-in", MESSAGES.identity_changed],
    ["session_expired", unauthenticated, "/sign-in?next=%2Fprojects", MESSAGES.not_authenticated],
  ] as const)(
    "%s while leaving /sign-in for a protected page: the reason is recorded",
    async (reason, answer, signIn, notice) => {
      // A signed in; /sign-in with a live session goes on to next, the lazy /projects.
      const session = sessionEndpoint([ok(USER_A, "tok-a"), ok(USER_A, "tok-a"), answer]);
      await getSession();
      const events = recordEvents();
      const { opened, open } = gate();
      const tree = appRoutes([
        {
          path: "/projects",
          lazy: async () => {
            await opened;
            return { Component: ProjectsPage };
          },
        },
      ]);
      const { address, queryClient } = renderRoutes("/sign-in?next=%2Fprojects", tree);
      await waitFor(() => {
        expect(session.calls()).toBe(2);
      });
      await settle();
      // Still on /sign-in: the transition waits for the lazy route.
      expect(address()).toBe("/sign-in?next=%2Fprojects");

      await act(async () => {
        await getSession().catch(() => undefined);
      });
      expect(events).toEqual([reason]);

      await act(async () => {
        open();
        await settle();
      });

      // The guard at /projects found the reason and sent the user to sign-in with the notice;
      // without it, after identity_changed the next user's page opened silently.
      expect(await screen.findByRole("alert")).toHaveTextContent(notice);
      expect(address()).toBe(signIn);
      expect(document.querySelector("main[aria-busy='true']")).toBeNull();
      expect(cacheMentionsUserA(queryClient)).toEqual([]);
    },
  );

  test.each([
    // B is signed in behind the cookie: /sign-in with a live session and no reason goes to /.
    ["identity_changed", ok(USER_B, "tok-b"), "/", "Home"],
    ["session_expired", unauthenticated, "/sign-in", "Sign in"],
  ] as const)(
    "%s while leaving a protected page for /sign-in: no reason is recorded",
    async (reason, answer, end, heading) => {
      sessionEndpoint([ok(USER_A, "tok-a"), answer]);
      const events = recordEvents();
      const { opened, open } = gate();
      // The real layout and guard, with a lazy sign-in page to hold the transition open.
      const tree: RouteObject[] = [
        {
          Component: RootLayout,
          children: [
            {
              path: "/sign-in",
              lazy: async () => {
                await opened;
                return { Component: SignInPage };
              },
            },
            {
              Component: RequireSession,
              children: [
                { path: "/", Component: HomePage },
                { path: "/projects", Component: ProjectsPage },
              ],
            },
          ],
        },
      ];
      const { address, router } = renderRoutes("/projects", tree);
      expect(await screen.findByText(USER_A.email)).toBeInTheDocument();

      await act(async () => {
        void router.navigate("/sign-in");
        await settle();
      });
      expect(address()).toBe("/projects");

      await act(async () => {
        await getSession().catch(() => undefined);
      });
      expect(events).toEqual([reason]);
      expect(peekSessionEnd()).toBeNull();

      await act(async () => {
        open();
        await settle();
      });
      expect(await screen.findByRole("heading", { name: heading })).toBeInTheDocument();
      expect(address()).toBe(end);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    },
  );
});
