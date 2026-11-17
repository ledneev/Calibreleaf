import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getGetSessionQueryKey,
  getListSessionsQueryKey,
  getLoginUrl,
  getListSessionsUrl,
  getLogoutUrl,
  getRevokeSessionUrl,
  listSessions,
  revokeSession,
  type SessionInfo,
  type UnauthenticatedReason,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { server } from "@/test/msw-server";
import { peekSessionEnd, recordSessionEnd } from "@/shared/auth/session-end";
import {
  cacheEntries,
  cacheMentions,
  ok,
  recordEvents,
  renderRoutes,
  sessionEndpoint,
  sessionOf,
  settle,
  signOutFromMenu,
  status,
  unauthenticated,
  USER_A,
  USER_B,
} from "./test-harness";

const PASSWORD = "correct horse battery staple";

/** Answers POST /login from a list (the last answer repeats); records bodies and CSRF headers. */
function loginEndpoint(responses: (() => Response | Promise<Response>)[]) {
  const bodies: unknown[] = [];
  server.use(
    http.post(getLoginUrl(), async ({ request }) => {
      bodies.push(await request.json());
      const respond = responses[Math.min(bodies.length - 1, responses.length - 1)];
      if (!respond) throw new Error("loginEndpoint needs at least one response");
      return respond();
    }),
  );
  return { bodies };
}

function logoutEndpoint(responses: (() => Response)[]) {
  const tokens: (string | null)[] = [];
  server.use(
    http.post(getLogoutUrl(), ({ request }) => {
      tokens.push(request.headers.get("X-CSRF-Token"));
      const respond = responses[Math.min(tokens.length - 1, responses.length - 1)];
      if (!respond) throw new Error("logoutEndpoint needs at least one response");
      return respond();
    }),
  );
  return { tokens };
}

const noContent = () => new HttpResponse(null, { status: 204 });

async function fillAndSubmit(email = USER_B.email, password = PASSWORD) {
  await userEvent.type(screen.getByLabelText("E-mail"), email);
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("sign-in form", () => {
  test("signs in and opens next with the session from the response", async () => {
    const session = sessionEndpoint([unauthenticated]);
    const login = loginEndpoint([ok(USER_B, "tok-b")]);
    const { address } = renderRoutes("/sign-in?next=%2Fprojects%3Fx%3D1");
    await fillAndSubmit();

    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    // The page under the guard reads the session put into the cache by the login (Д1).
    expect(screen.getByText(USER_B.email)).toBeInTheDocument();
    expect(address()).toBe("/projects?x=1");
    expect(login.bodies).toEqual([{ email: USER_B.email, password: PASSWORD }]);
    await settle();
    // Only the sign-in page's own guest request: the guard did not ask again after the login.
    expect(session.calls()).toBe(1);
  });

  test("goes to / without next", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([ok(USER_B, "tok-b")]);
    const { address } = renderRoutes("/sign-in");
    await fillAndSubmit();
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(address()).toBe("/");
  });

  test("a wrong password shows one generic text and stays", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([status(401, "invalid_credentials")]);
    const events = recordEvents();
    const { address } = renderRoutes("/sign-in");
    await fillAndSubmit();

    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);
    expect(address()).toBe("/sign-in");
    expect(events).toEqual([]);
  });

  test.each([
    [429, "rate_limited", "30", `${MESSAGES.rate_limited} Try again in about a minute.`],
    [503, "hashing_busy", "5", `${MESSAGES.hashing_busy} Try again in a few seconds.`],
  ])("a %i shows its text with the retry time", async (code, errorCode, retryAfter, text) => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([
      () =>
        HttpResponse.json(
          { error: { code: errorCode } },
          { status: code, headers: { "Retry-After": retryAfter } },
        ),
    ]);
    renderRoutes("/sign-in");
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  test("a network failure shows the network text", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([() => HttpResponse.error()]);
    renderRoutes("/sign-in");
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.network);
  });

  test("the button is busy while the request runs; a second submit sends nothing", async () => {
    sessionEndpoint([unauthenticated]);
    let release: () => void = () => undefined;
    const released = new Promise<void>((resolve) => {
      release = resolve;
    });
    const login = loginEndpoint([
      async () => {
        await released;
        return HttpResponse.json(sessionOf(USER_B, "tok-b"));
      },
    ]);
    renderRoutes("/sign-in");
    await fillAndSubmit();

    const button = await screen.findByRole("button", { name: "Sign in" });
    await waitFor(() => {
      expect(button).toHaveAttribute("aria-busy", "true");
    });
    // Busy, not disabled: it keeps focus (shared/ui/button). Clicking or pressing Enter again
    // sends nothing.
    expect(button).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(button);
    await userEvent.type(screen.getByLabelText("Password"), "{Enter}");
    expect(login.bodies).toHaveLength(1);
    release();
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
  });

  test("fields have labels, types and autocomplete for password managers", async () => {
    sessionEndpoint([unauthenticated]);
    renderRoutes("/sign-in");
    const email = await screen.findByLabelText("E-mail");
    const password = screen.getByLabelText("Password");
    expect(email).toHaveAttribute("type", "email");
    expect(email).toHaveAttribute("autocomplete", "username");
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    expect(email.closest("form")?.querySelectorAll("label")).toHaveLength(2);
  });

  test("keyboard: Tab goes e-mail, password, button; Enter in the password submits", async () => {
    sessionEndpoint([unauthenticated]);
    const login = loginEndpoint([ok(USER_B, "tok-b")]);
    renderRoutes("/sign-in");
    const email = await screen.findByLabelText("E-mail");

    await userEvent.click(email);
    await userEvent.tab();
    expect(screen.getByLabelText("Password")).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Sign in" })).toHaveFocus();

    await userEvent.type(email, USER_B.email);
    await userEvent.type(screen.getByLabelText("Password"), `${PASSWORD}{Enter}`);
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(login.bodies).toHaveLength(1);
  });
});

describe("sign-in over another user's cache", () => {
  test("nothing of user A is left after B signs in", async () => {
    // A's data, without any event or sign-out that would have cleared it. A cached session of A
    // is not seeded: with it the page would redirect (Р1) instead of showing the form.
    sessionEndpoint([unauthenticated]);
    loginEndpoint([ok(USER_B, "tok-b")]);
    const { queryClient } = renderRoutes("/sign-in");
    queryClient.setQueryData([`/api/orgs/${USER_A.id}/projects`], [{ created_by: USER_A.id }]);
    queryClient.setQueryData(getListSessionsQueryKey(), [{ id: "s-a", user: USER_A.email }]);
    // A settled mutation of A: its variables and result stay in the MutationCache.
    await queryClient
      .getMutationCache()
      .build(queryClient, {
        mutationKey: ["createProject"],
        mutationFn: (variables: { created_by: string }) => Promise.resolve(variables),
        gcTime: Infinity,
      })
      .execute({ created_by: USER_A.id });
    expect(cacheMentions(queryClient, USER_A)).toHaveLength(3);

    await fillAndSubmit();

    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(cacheMentions(queryClient, USER_A)).toEqual([]);
    expect(queryClient.getQueryData(getGetSessionQueryKey())).toEqual(sessionOf(USER_B, "tok-b"));
  });
});

describe("the password", () => {
  test("is not in the mutation cache while the form is still open; the error stays (Р10)", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([status(401, "invalid_credentials")]);
    const { queryClient } = renderRoutes("/sign-in");
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);

    await settle();
    // (a) the text survives the reset of the mutation state.
    expect(screen.getByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);
    expect(screen.getByLabelText("E-mail")).toBeInTheDocument();
    // (b) the password typed is in neither cache.
    expect(cacheEntries(queryClient).filter((entry) => entry.includes(PASSWORD))).toEqual([]);
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("is in neither cache once the form is gone after a failed attempt", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([status(401, "invalid_credentials")]);
    const { queryClient, unmount } = renderRoutes("/sign-in");
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);

    unmount();
    // gcTime 0: the settled mutation goes with its last observer, on the next tick.
    await settle();
    expect(cacheEntries(queryClient).filter((entry) => entry.includes(PASSWORD))).toEqual([]);
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });
});

describe("session-end notice", () => {
  test.each<[UnauthenticatedReason, string]>([
    ["session_expired", MESSAGES.not_authenticated],
    ["identity_changed", MESSAGES.identity_changed],
  ])("%s shows its fixed text as an alert, once", async (reason, text) => {
    sessionEndpoint([unauthenticated]);
    recordSessionEnd(reason);
    const first = renderRoutes("/sign-in");

    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(peekSessionEnd()).toBeNull();

    // Coming back to the page later: the reason was used up.
    first.unmount();
    renderRoutes("/sign-in");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("a guest without an event sees no notice", async () => {
    sessionEndpoint([unauthenticated]);
    renderRoutes("/sign-in?next=%2Fprojects");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("a value outside the enumeration shows nothing", async () => {
    sessionEndpoint([unauthenticated]);
    recordSessionEnd("toString" as UnauthenticatedReason);
    renderRoutes("/sign-in");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("the reason travels neither in the URL nor in next", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    recordSessionEnd("session_expired");
    const { address } = renderRoutes("/projects");
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.not_authenticated);
    expect(address()).toBe("/sign-in?next=%2Fprojects");
  });

  test("works in StrictMode: shown, and the store is empty after mount", async () => {
    sessionEndpoint([unauthenticated]);
    recordSessionEnd("identity_changed");
    renderRoutes("/sign-in", undefined, { strict: true });
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.identity_changed);
    expect(peekSessionEnd()).toBeNull();
  });

  test("identity_changed with a live session: the form stays until the user signs in", async () => {
    // The cookie now belongs to B, signed in from another tab.
    sessionEndpoint([ok(USER_B, "tok-b")]);
    loginEndpoint([ok(USER_A, "tok-a")]);
    recordSessionEnd("identity_changed");
    const { address } = renderRoutes("/sign-in");

    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.identity_changed);
    await settle();
    expect(address()).toBe("/sign-in");
    expect(screen.getByLabelText("E-mail")).toBeInTheDocument();

    await fillAndSubmit(USER_A.email);
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
  });

  test("stays after a failed attempt next to the error, both alerts; gone after sign-in", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([status(401, "invalid_credentials"), ok(USER_B, "tok-b")]);
    recordSessionEnd("session_expired");
    renderRoutes("/sign-in");
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.not_authenticated);

    await fillAndSubmit();
    // Both are live regions a screen reader announces (Р8, edit П3).
    await waitFor(() => {
      expect(screen.getAllByRole("alert").map((alert) => alert.textContent)).toEqual([
        MESSAGES.not_authenticated,
        MESSAGES.invalid_credentials,
      ]);
    });
    for (const alert of screen.getAllByRole("alert")) {
      expect(alert).toBeVisible();
      expect(alert.closest("[aria-hidden='true']")).toBeNull();
    }

    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(screen.queryByText(MESSAGES.not_authenticated)).not.toBeInTheDocument();
    expect(peekSessionEnd()).toBeNull();
  });

  test("a successful sign-in clears the store", async () => {
    sessionEndpoint([unauthenticated]);
    loginEndpoint([ok(USER_B, "tok-b")]);
    renderRoutes("/sign-in");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    // Recorded while the page is open (it does not re-read the store after mount).
    act(() => {
      recordSessionEnd("session_expired");
    });
    await fillAndSubmit();
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(peekSessionEnd()).toBeNull();
  });
});

describe("sign-out", () => {
  test("204: cache without A, sign-in page, which asks the session again", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    logoutEndpoint([noContent]);
    const { address, navigations, queryClient } = renderRoutes("/", routes);
    await signOutFromMenu();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe("/sign-in");
    await settle();
    expect(navigations).toEqual(["/sign-in"]);
    expect(cacheMentions(queryClient, USER_A)).toEqual([]);
    // No notice: the user chose to leave.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // The guard's load, then the sign-in page after clear() (Д1).
    expect(session.calls()).toBe(2);
  });

  test.each([
    ["503", () => HttpResponse.json({ error: { code: "unknown" } }, { status: 503 })],
    ["a network failure", () => HttpResponse.error()],
  ])("%s: the error is shown, session and token stay", async (_name, failure) => {
    // After the sign-out that finally works the cookie is gone: the sign-in page sees a guest.
    sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    const logout = logoutEndpoint([failure, noContent]);
    const { address, queryClient } = renderRoutes("/", routes);
    await signOutFromMenu();

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(address()).toBe("/");
    expect(queryClient.getQueryData(getGetSessionQueryKey())).toEqual(sessionOf(USER_A, "tok-a"));

    // The token is still held: the next unsafe request carries it.
    await signOutFromMenu();
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(address()).toBe("/sign-in");
    expect(logout.tokens).toEqual(["tok-a", "tok-a"]);
  });

  test("401: the session was gone; sign-in shows the notice, not a sign-out error", async () => {
    sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    logoutEndpoint([unauthenticated]);
    const events = recordEvents();
    const { address } = renderRoutes("/", routes);
    await signOutFromMenu();

    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.not_authenticated);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(events).toEqual(["session_expired"]);
    expect(address()).toBe("/sign-in?next=%2F");
  });
  test("401 without an event: the guard goes to sign-in with next, no notice (F6)", async () => {
    // This tab revoked its own session elsewhere (the account page of PR-2b-2): the wrapper erases
    // the token without an event, so the sign-out that follows gets a 401 nobody reports.
    const own = "5e550000-0000-4000-8000-000000000001";
    const session = sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    server.use(
      http.get(getListSessionsUrl(), () =>
        HttpResponse.json<SessionInfo[]>([
          {
            id: own,
            created_at: "2026-11-17T00:00:00Z",
            last_seen_at: "2026-11-17T00:00:00Z",
            user_agent: null,
            ip: null,
            current: true,
          },
        ]),
      ),
      http.delete(getRevokeSessionUrl(own), noContent),
    );
    const logout = logoutEndpoint([unauthenticated]);
    const events = recordEvents();
    const { address, navigations, queryClient } = renderRoutes("/", routes);
    await screen.findByRole("button", { name: /^Account: / });
    await act(async () => {
      await listSessions();
      await revokeSession(own);
    });

    await signOutFromMenu();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe("/sign-in?next=%2F");
    await settle();
    expect(navigations).toEqual(["/sign-in?next=%2F"]);
    expect(events).toEqual([]);
    // Neither a sign-out error nor a session-end notice: the user asked to leave.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(logout.tokens).toEqual([null]);
    expect(cacheMentions(queryClient, USER_A)).toEqual([]);
    // Load, the guard after clear(), the sign-in page.
    expect(session.calls()).toBe(3);
  });
});

describe("a next that names the sign-in page itself (security review F2)", () => {
  // The browser link /sign-in?next=/%73ign-in reaches the page as next "/sign-in"; the
  // double-encoded forms reach it as "/%73ign-in" and "/%53IGN-IN", which the router also
  // opens as the sign-in page.
  test.each(["?next=/%73ign-in", "?next=%2F%2573ign-in", "?next=%2F%2553IGN-IN"])(
    "/sign-in%s: after sign-in the user is on /, the password is gone",
    async (search) => {
      sessionEndpoint([unauthenticated]);
      loginEndpoint([ok(USER_B, "tok-b")]);
      const { address, queryClient } = renderRoutes(`/sign-in${search}`);
      await fillAndSubmit();

      expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
      expect(address()).toBe("/");
      // No form left on screen, nothing typed in either cache.
      expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
      await settle();
      expect(cacheEntries(queryClient).filter((entry) => entry.includes(PASSWORD))).toEqual([]);
      expect(queryClient.getMutationCache().getAll()).toEqual([]);
    },
  );
});
