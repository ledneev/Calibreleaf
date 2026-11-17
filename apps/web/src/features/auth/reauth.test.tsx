import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createProject,
  getCreateProjectUrl,
  getGetSessionQueryKey,
  getListSessionsUrl,
  getLoginUrl,
  getLogoutUrl,
  getReauthenticateUrl,
  getRevokeSessionUrl,
  getSession,
  listSessions,
  login,
  logout,
  revokeSession,
  type SessionInfo,
  setReauthenticationHandler,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { useEffect, useState } from "react";
import { createMemoryRouter, type RouteObject, RouterProvider } from "react-router";
import { appRoutes } from "@/router";
import { createQueryClient } from "@/shared/api/query-client";
import { MESSAGES } from "@/shared/api/errors";
import { needsReauthSoon } from "@/shared/auth/reauth-deadline";
import { server } from "@/test/msw-server";
import {
  cacheEntries,
  ok,
  renderRoutes,
  sessionEndpoint,
  sessionOf,
  settle,
  status,
  unauthenticated,
  USER_A,
  USER_B,
} from "./test-harness";
import { ReauthDialog } from "./ReauthDialog";
import { HomePage, SensitivePage, TEST_ORG } from "./test-pages";

const PASSWORD = "correct horse battery staple";

const project = () =>
  HttpResponse.json(
    {
      id: "22222222-2222-2222-2222-222222222222",
      name: "P",
      description: "",
      created_by: USER_A.id,
      created_at: "2026-11-16T00:00:00Z",
    },
    { status: 201 },
  );
const reauthRequired = status(403, "reauthentication_required");
const noContent = () => new HttpResponse(null, { status: 204 });

/** A list of answers (the last repeats) with a call counter and the request bodies. */
function endpoint(
  method: "get" | "post",
  url: string,
  responses: (() => Response)[],
): { calls: () => number; bodies: string[] } {
  const bodies: string[] = [];
  server.use(
    http[method](url, async ({ request }) => {
      bodies.push(await request.text());
      const respond = responses[Math.min(bodies.length - 1, responses.length - 1)];
      if (!respond) throw new Error("endpoint needs at least one response");
      return respond();
    }),
  );
  return { calls: () => bodies.length, bodies };
}

/** The sensitive page under the real guard; the first create needs re-authentication. */
function setup({
  strict = false,
  reauth = [noContent],
  creates = [reauthRequired, project],
}: { strict?: boolean; reauth?: (() => Response)[]; creates?: (() => Response)[] } = {}) {
  const session = sessionEndpoint([ok(USER_A, "tok-a")]);
  const create = endpoint("post", getCreateProjectUrl(TEST_ORG), creates);
  const confirm = endpoint("post", getReauthenticateUrl(), reauth);
  const outcomes: string[] = [];
  const tree = appRoutes([
    { path: "/", Component: HomePage },
    {
      path: "/sensitive",
      element: (
        <SensitivePage
          onOutcome={(outcome) => {
            outcomes.push(outcome);
          }}
        />
      ),
    },
  ]);
  const rendered = renderRoutes("/sensitive", tree, { strict });
  return { ...rendered, session, create, confirm, outcomes };
}

async function openDialog() {
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));
  return screen.findByRole("dialog", { name: "Confirm your password" });
}

async function submitPassword(password: string) {
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
}

describe("closing the dialog", () => {
  test.each([
    ["Escape", () => userEvent.keyboard("{Escape}")],
    ["the × button", () => userEvent.click(screen.getByRole("button", { name: "Close" }))],
    ["Cancel", () => userEvent.click(screen.getByRole("button", { name: "Cancel" }))],
  ])("%s cancels: the request rejects and is not repeated", async (_name, close) => {
    const { create, confirm, outcomes } = setup();
    await openDialog();

    await close();

    await waitFor(() => {
      expect(outcomes).toEqual(["ReauthenticationCancelled"]);
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(create.calls()).toBe(1);
    expect(confirm.calls()).toBe(0);
  });

  test("a click outside keeps the dialog open (Р3)", async () => {
    const { outcomes } = setup();
    await openDialog();
    // The page under a modal has pointer-events: none; the pointer still lands outside.
    await userEvent.setup({ pointerEventsCheck: 0 }).click(document.body);
    await settle();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(outcomes).toEqual([]);
  });

  // No Trigger: Radix alone would put focus on <body>. The control focused when the handler
  // was called (document.activeElement) gets it back, whichever way the dialog closes.
  test.each([
    ["Escape", () => userEvent.keyboard("{Escape}")],
    ["the × button", () => userEvent.click(screen.getByRole("button", { name: "Close" }))],
    ["Cancel", () => userEvent.click(screen.getByRole("button", { name: "Cancel" }))],
    ["success", () => submitPassword(PASSWORD)],
  ])("focus goes back to the control that asked, after %s", async (_name, close) => {
    const { outcomes } = setup();
    await openDialog();
    expect(screen.getByLabelText("Password")).toHaveFocus();
    await close();
    await waitFor(() => {
      expect(outcomes).toHaveLength(1);
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Run" })).toHaveFocus();
    });
  });
});

describe("the session ends while the dialog waits (Р2)", () => {
  test.each([
    [
      "expiry (a 401 of another request)",
      async () => {
        server.use(http.get(getListSessionsUrl(), unauthenticated));
        await listSessions().catch(() => undefined);
      },
      "ApiError",
    ],
    [
      "identity change (the session answers for another user)",
      async () => {
        sessionEndpoint([ok(USER_B, "tok-b")]);
        await getSession().catch(() => undefined);
      },
      "ApiError",
    ],
    [
      "the handler goes away (leaving the protected routes)",
      async (router: { navigate: (to: string) => Promise<void> }) => {
        sessionEndpoint([unauthenticated]);
        await router.navigate("/sign-in");
      },
      "ReauthenticationCancelled",
    ],
  ])("%s: dialog closed, password not sent, request rejected", async (_name, end, rejected) => {
    const { create, confirm, outcomes, router } = setup();
    await openDialog();
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);

    await act(async () => {
      await end(router);
    });

    await waitFor(() => {
      expect(outcomes).toEqual([rejected]);
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(confirm.calls()).toBe(0);
    expect(create.calls()).toBe(1);
  });
});

describe("confirming the password", () => {
  test("a wrong password keeps the dialog open with a text", async () => {
    const { confirm, outcomes } = setup({ reauth: [status(401, "invalid_credentials")] });
    await openDialog();
    await submitPassword("wrong");

    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(confirm.calls()).toBe(1);
    expect(outcomes).toEqual([]);
    // The user stays signed in.
    expect(screen.getByRole("heading", { name: "Sensitive", hidden: true })).toBeInTheDocument();
  });

  test("success: the request is repeated exactly once and the session reloaded", async () => {
    const { create, confirm, outcomes, session } = setup();
    await openDialog();
    await submitPassword(PASSWORD);

    await waitFor(() => {
      expect(outcomes).toEqual(["done"]);
    });
    expect(confirm.bodies).toEqual([JSON.stringify({ password: PASSWORD })]);
    expect(create.calls()).toBe(2);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // invalidateQueries: the remaining window is fetched again.
    await waitFor(() => {
      expect(session.calls()).toBe(2);
    });
  });

  test("a 401 on re-authenticate: the session expired, sign-in with the notice (Д2)", async () => {
    const { outcomes, address } = setup({ reauth: [unauthenticated] });
    sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    await openDialog();
    await submitPassword(PASSWORD);

    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.not_authenticated);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(address()).toBe("/sign-in?next=%2Fsensitive");
    expect(outcomes).toEqual(["ApiError"]);
  });

  test("re-renders while waiting do not cancel the wait (#17 R-L3), in StrictMode", async () => {
    const { create, confirm, outcomes, queryClient } = setup({
      strict: true,
      reauth: [status(401, "invalid_credentials"), noContent],
    });
    await openDialog();

    await submitPassword("wrong");
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);
    // The guard above the dialog re-renders with a changed session.
    act(() => {
      queryClient.setQueryData(getGetSessionQueryKey(), {
        ...sessionOf(USER_A, "tok-a"),
        reauthentication_remaining_seconds: 0,
      });
    });
    await userEvent.clear(screen.getByLabelText("Password"));
    await submitPassword(PASSWORD);

    await waitFor(() => {
      expect(outcomes).toEqual(["done"]);
    });
    expect(confirm.calls()).toBe(2);
    expect(create.calls()).toBe(2);
  });
});

describe("negative control (Р5, F5)", () => {
  // The registration the dialog must not use: an inline handler with [handler] as the effect's
  // dependency. The same re-render that the real dialog survives cancels this one's wait, so
  // the scenario above does catch an unstable handler.
  function UnstableDialog() {
    const [open, setOpen] = useState(false);
    // Lint catches this mistake too (exhaustive-deps is an error since commit 7a); the control
    // needs it on purpose.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- deliberately unstable handler
    const handler = () =>
      new Promise<void>(() => {
        setOpen(true);
      });
    useEffect(() => setReauthenticationHandler(handler), [handler]);
    return open ? <p>Unstable dialog open</p> : null;
  }

  test("an unstable handler cancels its own wait on the next render", async () => {
    endpoint("post", getCreateProjectUrl(TEST_ORG), [reauthRequired, project]);
    const outcomes: string[] = [];
    const routes: RouteObject[] = [
      {
        path: "/",
        element: (
          <>
            <SensitivePage
              onOutcome={(outcome) => {
                outcomes.push(outcome);
              }}
            />
            <UnstableDialog />
          </>
        ),
      },
    ];
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={createMemoryRouter(routes)} />
      </QueryClientProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Run" }));

    expect(await screen.findByText("Unstable dialog open")).toBeInTheDocument();
    await waitFor(() => {
      expect(outcomes).toEqual(["ReauthenticationCancelled"]);
    });
  });
});

describe("the re-authentication deadline (F13)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("is counted from the session response, on performance.now()", async () => {
    const now = vi.spyOn(performance, "now").mockReturnValue(1_000);
    setup();
    expect(await screen.findByRole("heading", { name: "Sensitive" })).toBeInTheDocument();
    // sessionOf() sends 600 seconds; the deadline is 30 seconds earlier.
    now.mockReturnValue(1_000 + 569_999);
    expect(needsReauthSoon()).toBe(false);
    now.mockReturnValue(1_000 + 570_000);
    expect(needsReauthSoon()).toBe(true);
  });

  test("is counted from the sign-in response too", async () => {
    vi.spyOn(performance, "now").mockReturnValue(1_000);
    sessionEndpoint([unauthenticated]);
    server.use(
      http.post(getLoginUrl(), () =>
        HttpResponse.json({ ...sessionOf(USER_A, "tok-a"), reauthentication_remaining_seconds: 0 }),
      ),
    );
    renderRoutes("/sign-in");
    await userEvent.type(await screen.findByLabelText("E-mail"), USER_A.email);
    await userEvent.type(screen.getByLabelText("Password"), `${PASSWORD}{Enter}`);
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(needsReauthSoon()).toBe(true);
  });
});

describe("the password in the dialog (Р10)", () => {
  test("a wrong password leaves neither cache holding it; the error stays", async () => {
    const { queryClient } = setup({ reauth: [status(401, "invalid_credentials")] });
    await openDialog();
    await submitPassword("wrong-pass-123");
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);

    await settle();
    // (a) the text survives the reset; the dialog is still open.
    expect(screen.getByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // (b) nothing typed is in either cache.
    expect(cacheEntries(queryClient).filter((entry) => entry.includes("wrong-pass-123"))).toEqual(
      [],
    );
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("opening the dialog again shows an empty field and no old error", async () => {
    const { outcomes } = setup({
      reauth: [status(401, "invalid_credentials")],
      creates: [reauthRequired],
    });
    await openDialog();
    await submitPassword("wrong-pass-123");
    expect(await screen.findByRole("alert")).toHaveTextContent(MESSAGES.invalid_credentials);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(outcomes).toEqual(["ReauthenticationCancelled"]);
    });

    // (c) a second sensitive action opens it afresh.
    await openDialog();
    expect(screen.getByLabelText("Password")).toHaveValue("");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the dialog's own subscription (Р2), without the guard", () => {
  // Under the guard a session end also unmounts the dialog; here it stays mounted, so only its
  // own onUnauthenticated listener can close it.
  test.each([
    [
      "expiry",
      async () => {
        server.use(http.get(getListSessionsUrl(), unauthenticated));
        await listSessions().catch(() => undefined);
      },
    ],
    [
      "identity change",
      async () => {
        sessionEndpoint([ok(USER_B, "tok-b")]);
        await getSession().catch(() => undefined);
      },
    ],
  ])("%s closes the open dialog", async (_name, end) => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    await getSession();
    const confirm = endpoint("post", getReauthenticateUrl(), [noContent]);
    endpoint("post", getCreateProjectUrl(TEST_ORG), [reauthRequired, project]);
    const outcomes: string[] = [];
    const routes: RouteObject[] = [
      {
        path: "/",
        element: (
          <>
            <SensitivePage
              onOutcome={(outcome) => {
                outcomes.push(outcome);
              }}
            />
            <ReauthDialog />
          </>
        ),
      },
    ];
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={createMemoryRouter(routes)} />
      </QueryClientProvider>,
    );
    await openDialog();
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);

    await act(async () => {
      await end();
    });

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(outcomes).toEqual(["ApiError"]);
    expect(confirm.calls()).toBe(0);
    // The page stays here (no guard), so focus goes back to the control that asked.
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Run" })).toHaveFocus();
    });
  });
});

describe("the wrapper gives up the wait without an event (F4), without the guard", () => {
  // Under the guard these ends also unmount the dialog; here it stays mounted, so only the
  // wrapper's cancel signal can close it. Before F4 the dialog stayed open and a confirm would
  // have sent the password for a wait that no longer existed.
  const OWN = "5e550000-0000-4000-8000-000000000001";

  function renderPageWithDialog() {
    const outcomes: string[] = [];
    const routes: RouteObject[] = [
      {
        path: "/",
        element: (
          <>
            <SensitivePage
              onOutcome={(outcome) => {
                outcomes.push(outcome);
              }}
            />
            <ReauthDialog />
          </>
        ),
      },
    ];
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={createMemoryRouter(routes)} />
      </QueryClientProvider>,
    );
    return outcomes;
  }

  test.each([
    [
      "a sign-in in this tab",
      async () => {
        server.use(http.post(getLoginUrl(), ok(USER_B, "tok-b")));
        await login({ email: USER_B.email, password: PASSWORD });
      },
    ],
    [
      "a sign-out (204)",
      async () => {
        server.use(http.post(getLogoutUrl(), noContent));
        await logout();
      },
    ],
    [
      "revoking this tab's own session",
      async () => {
        server.use(
          http.get(getListSessionsUrl(), () =>
            HttpResponse.json<SessionInfo[]>([
              {
                id: OWN,
                created_at: "2026-11-17T00:00:00Z",
                last_seen_at: "2026-11-17T00:00:00Z",
                user_agent: null,
                ip: null,
                current: true,
              },
            ]),
          ),
          http.delete(getRevokeSessionUrl(OWN), noContent),
        );
        await listSessions();
        await revokeSession(OWN);
      },
    ],
    [
      "another handler taking over",
      () => {
        setReauthenticationHandler(() => new Promise<void>(() => undefined));
        return Promise.resolve();
      },
    ],
  ])("%s closes the open dialog without sending the password", async (_name, end) => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    await getSession();
    const confirm = endpoint("post", getReauthenticateUrl(), [noContent]);
    endpoint("post", getCreateProjectUrl(TEST_ORG), [reauthRequired, project]);
    const outcomes = renderPageWithDialog();
    await openDialog();
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);

    await act(async () => {
      await end();
    });

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(outcomes).toEqual(["ReauthenticationCancelled"]);
    expect(confirm.calls()).toBe(0);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Run" })).toHaveFocus();
    });
  });

  test("one aborted request stops waiting; the dialog stays open for the others", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    await getSession();
    const confirm = endpoint("post", getReauthenticateUrl(), [noContent]);
    const create = endpoint("post", getCreateProjectUrl(TEST_ORG), [
      reauthRequired,
      reauthRequired,
      project,
    ]);
    renderPageWithDialog();
    const first = new AbortController();
    const settled: string[] = [];
    let a: Promise<unknown> = Promise.resolve();
    let b: Promise<unknown> = Promise.resolve();
    await act(async () => {
      a = createProject(TEST_ORG, { name: "A" }, { signal: first.signal }).then(
        () => settled.push("a done"),
        (error: unknown) => settled.push(`a ${(error as Error).name}`),
      );
      b = createProject(TEST_ORG, { name: "B" }).then(
        () => settled.push("b done"),
        (error: unknown) => settled.push(`b ${(error as Error).name}`),
      );
      await Promise.resolve();
    });
    const dialog = await screen.findByRole("dialog", { name: "Confirm your password" });

    await act(async () => {
      first.abort();
      await a;
    });
    expect(settled).toEqual(["a AbortError"]);
    expect(dialog).toBeInTheDocument();

    await submitPassword(PASSWORD);
    await act(async () => {
      await b;
    });
    expect(settled).toEqual(["a AbortError", "b done"]);
    expect(confirm.calls()).toBe(1);
    expect(create.calls()).toBe(3);
  });
});

describe("double submit (a second password POST would burn a rate-limit attempt)", () => {
  test("a second click and Enter while the password is checked send nothing more", async () => {
    let release: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      release = resolve;
    });
    let confirms = 0;
    const { create } = setup();
    server.use(
      http.post(getReauthenticateUrl(), async () => {
        confirms += 1;
        await answered;
        return noContent();
      }),
    );
    const user = userEvent.setup();
    const dialog = await openDialog();
    await user.type(within(dialog).getByLabelText("Password"), PASSWORD);
    const confirm = within(dialog).getByRole("button", { name: "Confirm" });
    await user.click(confirm);
    await waitFor(() => {
      expect(confirm).toHaveAttribute("aria-busy", "true");
    });

    await user.click(confirm);
    await user.type(within(dialog).getByLabelText("Password"), "{Enter}");
    await settle();
    expect(confirms).toBe(1);

    release();
    await waitFor(() => {
      expect(create.calls()).toBe(2);
    });
    expect(confirms).toBe(1);
  });
});
