import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getListSessionsUrl,
  getLogoutUrl,
  getRevokeSessionUrl,
  listSessions,
  type MyOrganization,
  revokeSession,
  type SessionInfo,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { THEME_STORAGE_KEY } from "@/shared/theme/theme";
import {
  accountPageEndpoints,
  cacheMentionsUserA,
  renderRoutes,
  sessionEndpoint,
  sessionOf,
  settle,
  accountTrigger,
  signOutFromMenu,
  status,
  unauthenticated,
  USER_A,
  projectsPageEndpoints,
} from "@/test/harness";
import { server } from "@/test/msw-server";

const ACME: MyOrganization = {
  id: "0a000000-0000-4000-8000-00000000000a",
  name: "Acme",
  role: "admin",
};
const BETA: MyOrganization = {
  id: "0b000000-0000-4000-8000-00000000000b",
  name: "Beta",
  role: "member",
};

beforeEach(() => {
  // The account page (/account) asks for its sessions and the limits.
  accountPageEndpoints();
});

function signedIn(...organizations: MyOrganization[]) {
  sessionEndpoint([
    () => HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations }),
  ]);
}

/** GET /api/orgs/{id}: found for the listed ones, 404 otherwise; counts the calls per id. */
function orgEndpoint(...orgs: MyOrganization[]) {
  const calls: string[] = [];
  projectsPageEndpoints();
  server.use(
    // The members page lists the members of the organization it opens.
    http.get("/api/orgs/:orgId/members", () => HttpResponse.json([])),
    http.get("/api/orgs/:orgId/invitations", () => HttpResponse.json([])),
    http.get("/api/orgs/:orgId", ({ params }) => {
      const org = orgs.find((o) => o.id === params.orgId);
      calls.push(String(params.orgId));
      return org ? HttpResponse.json(org) : status(404, "not_found")();
    }),
  );
  return { calls: (id: string) => calls.filter((c) => c === id).length };
}

const sidebar = () => screen.findByRole("complementary");

describe("the full shell of an organization", () => {
  test("navigation of the organization, the current page marked", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);

    const nav = await screen.findByRole("navigation", { name: "Main" });
    const projects = within(nav).getByRole("link", { name: "Projects" });
    const members = within(nav).getByRole("link", { name: "Members" });
    expect(projects).toHaveAttribute("aria-current", "page");
    expect(members).not.toHaveAttribute("aria-current");
    expect(members).toHaveAttribute("href", `/orgs/${ACME.id}/members`);

    await userEvent.click(members);
    expect(await screen.findByRole("heading", { name: "Members" })).toBeInTheDocument();
    expect(members).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByRole("main")).toHaveLength(1);
  });

  test("no navigation while the membership is not confirmed, or on not found (Р-2b-9)", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    renderRoutes(`/orgs/${BETA.id}/projects`, routes);
    expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
    expect(within(await sidebar()).getByRole("button", { name: /^Account: / })).toBeInTheDocument();
  });

  test("after sign-out nothing on the old page asks the API again", async () => {
    // The switcher, the navigation and the account menu only read the guards' queries. A
    // fetching observer among them would rebuild its query after clear() while the old page is
    // still on screen during the transition, and ask once more.
    const session = sessionEndpoint([
      () => HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations: [ACME] }),
      unauthenticated,
    ]);
    const orgs = orgEndpoint(ACME);
    server.use(http.post(getLogoutUrl(), () => new HttpResponse(null, { status: 204 })));
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });

    await signOutFromMenu();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(orgs.calls(ACME.id)).toBe(1);
    // The guard's load and the sign-in page's own request.
    expect(session.calls()).toBe(2);
  });

  test.each([["/account"], [`/orgs/${ACME.id}/projects`]])(
    "sign-out from the menu on %s removes no query a mounted component observes",
    async (path) => {
      const session = sessionEndpoint([
        () =>
          HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations: [ACME] }),
        unauthenticated,
      ]);
      orgEndpoint(ACME);
      server.use(http.post(getLogoutUrl(), () => new HttpResponse(null, { status: 204 })));
      const { queryClient } = renderRoutes(path, routes);
      await accountTrigger();
      await settle();
      // Every query removed from now on, with how many components still observed it then.
      const removed: { key: string; observers: number }[] = [];
      queryClient.getQueryCache().subscribe((event) => {
        if (event.type === "removed") {
          removed.push({
            key: JSON.stringify(event.query.queryKey),
            observers: event.query.getObserversCount(),
          });
        }
      });

      await signOutFromMenu();

      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
      await settle();
      expect(removed.filter((r) => r.observers > 0)).toEqual([]);
      expect(cacheMentionsUserA(queryClient)).toEqual([]);
      // The guard's load and the sign-in page's own request, as after revoking this session.
      expect(session.calls()).toBe(2);
    },
  );
});

describe("the organization switcher", () => {
  test("lists the session's organizations with roles, checks the current one, switches", async () => {
    signedIn(ACME, BETA);
    orgEndpoint(ACME, BETA);
    const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    const trigger = await within(await sidebar()).findByRole("button", { name: /Acme/ });
    trigger.focus();
    await userEvent.keyboard("{Enter}");

    const acme = screen.getByRole("menuitemradio", { name: /Acme/ });
    const beta = screen.getByRole("menuitemradio", { name: /Beta/ });
    expect(acme).toHaveAttribute("aria-checked", "true");
    expect(acme).toHaveTextContent("Admin");
    expect(beta).toHaveAttribute("aria-checked", "false");
    expect(beta).toHaveTextContent("Member");

    await userEvent.keyboard("{ArrowDown}");
    expect(beta).toHaveFocus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      expect(address()).toBe(`/orgs/${BETA.id}/projects`);
    });
    expect(await within(screen.getByRole("main")).findByText("Beta")).toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  test("Escape closes it without switching", async () => {
    signedIn(ACME, BETA);
    orgEndpoint(ACME, BETA);
    const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    const trigger = await within(await sidebar()).findByRole("button", { name: /Acme/ });
    await userEvent.click(trigger);
    await userEvent.keyboard("{ArrowDown}{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
    expect(address()).toBe(`/orgs/${ACME.id}/projects`);
  });
});

describe("the reduced shell", () => {
  test.each(["/account", "/nowhere"])(
    "%s: switcher and account menu, no navigation",
    async (path) => {
      signedIn(ACME);
      renderRoutes(path, routes);
      expect(
        await within(await sidebar()).findByRole("button", { name: "Organizations" }),
      ).toBeInTheDocument();
      expect(
        within(await sidebar()).getByRole("button", { name: /^Account: / }),
      ).toBeInTheDocument();
      expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
      expect(screen.getAllByRole("main")).toHaveLength(1);
    },
  );
});

describe("the account menu", () => {
  test("the e-mail as text and name, Account, theme and sign-out from the keyboard", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    const trigger = await within(await sidebar()).findByRole("button", {
      name: `Account: ${USER_A.email}`,
    });
    expect(trigger).toHaveTextContent(USER_A.email);
    expect(trigger).toHaveTextContent("AL");

    trigger.focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("menuitem", { name: "Account" })).toHaveFocus();
    expect(screen.getByRole("menuitemradio", { name: "System" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    // Account, then the three themes: Dark is the fourth item.
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}{Enter}");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(trigger).toHaveFocus();

    await userEvent.keyboard("{Enter}");
    await userEvent.click(screen.getByRole("menuitem", { name: "Account" }));
    await waitFor(() => {
      expect(address()).toBe("/account");
    });
    expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();
  });

  test("a failed sign-out is shown under the menu, the page stays", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    server.use(http.post(getLogoutUrl(), () => status(503, "unknown")()));
    const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await userEvent.click(
      await within(await sidebar()).findByRole("button", { name: /^Account: / }),
    );
    await userEvent.click(screen.getByRole("menuitem", { name: "Sign out" }));

    expect(await within(await sidebar()).findByRole("alert")).toHaveTextContent(
      MESSAGES.hashing_busy,
    );
    expect(address()).toBe(`/orgs/${ACME.id}/projects`);
  });
});

describe("sign-out answered 401 without an event, on a page of an organization", () => {
  test("goes to sign-in with next; the organization is not asked again", async () => {
    // This tab revoked its own session elsewhere: the wrapper erased the token without an event,
    // so the sign-out gets a 401 nobody reports (F6). The organization's query is observed by the
    // mounted guard while the cache is emptied (PR-2b-1 security review L3).
    const own = "5e550000-0000-4000-8000-000000000001";
    const session = sessionEndpoint([
      () => HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations: [ACME] }),
      unauthenticated,
    ]);
    const orgs = orgEndpoint(ACME);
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
      http.delete(getRevokeSessionUrl(own), () => new HttpResponse(null, { status: 204 })),
      http.post(getLogoutUrl(), unauthenticated),
    );
    const { address, queryClient } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    await act(async () => {
      await listSessions();
      await revokeSession(own);
    });
    // Every query removed from now on, with how many components still observed it then.
    const removed: { key: string; observers: number }[] = [];
    queryClient.getQueryCache().subscribe((event) => {
      if (event.type === "removed") {
        removed.push({
          key: JSON.stringify(event.query.queryKey),
          observers: event.query.getObserversCount(),
        });
      }
    });

    await signOutFromMenu();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe(`/sign-in?next=${encodeURIComponent(`/orgs/${ACME.id}/projects`)}`);
    await settle();
    expect(orgs.calls(ACME.id)).toBe(1);
    // Load, the guard after the reset, the sign-in page.
    expect(session.calls()).toBe(3);
    // Nothing a mounted page observed was removed (it would be rebuilt and asked again); the
    // organization's data is gone all the same.
    expect(removed.filter((r) => r.observers > 0)).toEqual([]);
    expect(queryClient.getQueryData([`/api/orgs/${ACME.id}`])).toBeUndefined();
  });
});

describe("sign-out from /account (PR-2b-1 security review L2)", () => {
  test("asks GET /session no more than the guard and the sign-in page do", async () => {
    const session = sessionEndpoint([
      () => HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations: [ACME] }),
      unauthenticated,
    ]);
    server.use(http.post(getLogoutUrl(), () => new HttpResponse(null, { status: 204 })));
    renderRoutes("/account", routes);
    expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();

    await signOutFromMenu();

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    await settle();
    expect(session.calls()).toBe(2);
  });
});

describe("the way back from a page outside any organization", () => {
  async function openAccountFromMenu() {
    await userEvent.click(await accountTrigger());
    await userEvent.click(await screen.findByRole("menuitem", { name: "Account" }));
    expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();
  }

  test("opened from the second of two organizations: a link back to that one", async () => {
    signedIn(ACME, BETA);
    orgEndpoint(ACME, BETA);
    const { address } = renderRoutes(`/orgs/${BETA.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });

    await openAccountFromMenu();
    const back = screen.getByRole("link", { name: "← Back to Beta" });
    expect(back).toHaveAttribute("href", `/orgs/${BETA.id}/projects`);
    expect(screen.queryByRole("link", { name: "← Back to Acme" })).toBeNull();

    await userEvent.click(back);
    expect(await screen.findByRole("navigation", { name: "Main" })).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${BETA.id}/projects`);
  });

  test.each([
    ["/account opened directly", "/account"],
    ["an unknown address", "/no-such-page"],
  ])("%s: the organization is unknown, the link goes to /", async (_name, path) => {
    signedIn(ACME, BETA);
    orgEndpoint(ACME, BETA);
    renderRoutes(path, routes);
    const back = await screen.findByRole("link", { name: "← Back to your organizations" });
    expect(back).toHaveAttribute("href", "/");
  });

  test("an organization the session no longer lists is not linked to", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    const { router } = renderRoutes("/", routes);
    await screen.findByRole("navigation", { name: "Main" });
    await act(async () => {
      await router.navigate("/account", { state: { cameFromOrg: BETA.id } });
    });
    expect(
      await screen.findByRole("link", { name: "← Back to your organizations" }),
    ).toHaveAttribute("href", "/");
  });
});

describe("sign-out while it is on its way (security review LOW-1, the same class)", () => {
  test("the account menu does not open again; one POST /logout", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    let release: () => void = () => undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    let logouts = 0;
    server.use(
      http.post(getLogoutUrl(), async () => {
        logouts += 1;
        await pending;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    const user = userEvent.setup();
    const trigger = await accountTrigger();
    await user.click(trigger);
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));
    await waitFor(() => {
      expect(trigger).toHaveAttribute("aria-busy", "true");
      expect(screen.queryByRole("menu")).toBeNull();
    });

    await user.pointer({ keys: "[MouseLeft>]", target: trigger });
    expect(screen.queryByRole("menu")).toBeNull();
    await user.pointer({ keys: "[/MouseLeft]", target: trigger });
    trigger.focus();
    for (const key of ["{Enter}", " ", "{ArrowDown}", "{ArrowUp}"]) {
      await user.keyboard(key);
      expect(screen.queryByRole("menu")).toBeNull();
    }
    expect(logouts).toBe(1);

    release();
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(logouts).toBe(1);
  });
});

test("sign-out leaves no finished mutation's data behind, even one without gcTime 0 or reset() (INFO-4)", async () => {
  sessionEndpoint([
    () => HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations: [ACME] }),
    unauthenticated,
  ]);
  orgEndpoint(ACME);
  server.use(http.post(getLogoutUrl(), () => new HttpResponse(null, { status: 204 })));
  const { queryClient } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
  await screen.findByRole("navigation", { name: "Main" });
  // What a future hook that forgot gcTime 0 and reset() would leave: the user's data, kept.
  const forgotten = queryClient.getMutationCache().build(queryClient, {
    mutationFn: () => Promise.resolve({ email: USER_A.email }),
    gcTime: 300_000,
  });
  await act(async () => {
    await forgotten.execute(undefined);
  });
  expect(cacheMentionsUserA(queryClient).some((e) => e.startsWith('["mutation"'))).toBe(true);

  await signOutFromMenu();

  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  expect(cacheMentionsUserA(queryClient)).toEqual([]);
});

describe("below lg: the top bar and the navigation sheet (mobile design 3d)", () => {
  const banner = () => screen.findByRole("banner");
  const openSheet = async () => {
    await userEvent.click(within(await banner()).getByRole("button", { name: "Open navigation" }));
    return screen.findByRole("dialog", { name: "Navigation" });
  };

  test("the page's title, and the sheet with the switcher, navigation and who is signed in", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    expect(await within(await banner()).findByText("Projects")).toBeInTheDocument();
    expect(
      within(await banner()).getByRole("button", { name: `Account: ${USER_A.email}` }),
    ).toBeInTheDocument();

    const sheet = await openSheet();
    expect(within(sheet).getByRole("button", { name: "Acme" })).toBeInTheDocument();
    const nav = within(sheet).getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Members" })).toBeInTheDocument();
    expect(within(sheet).getByText(USER_A.email)).toBeInTheDocument();
  });

  test("the account row in the sheet opens the account menu, as in the sidebar", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    const sheet = await openSheet();
    await userEvent.click(within(sheet).getByRole("button", { name: `Account: ${USER_A.email}` }));
    expect(await screen.findByRole("menuitemradio", { name: "Dark" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("menuitem", { name: "Account" }));
    await waitFor(() => {
      expect(address()).toBe("/account");
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
    });
  });

  test("Escape closes the sheet and focus returns to the menu button", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    await openSheet();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
    });
    expect(within(await banner()).getByRole("button", { name: "Open navigation" })).toHaveFocus();
  });

  test.each(["Members", "Projects"])(
    "a link closes the sheet, also the one to the page already open (%s)",
    async (name) => {
      signedIn(ACME);
      orgEndpoint(ACME);
      const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
      await screen.findByRole("navigation", { name: "Main" });
      const sheet = await openSheet();
      await userEvent.click(within(sheet).getByRole("link", { name }));
      await waitFor(() => {
        expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
      });
      expect(address()).toBe(`/orgs/${ACME.id}/${name.toLowerCase()}`);
    },
  );

  test("the sheet closes once the screen becomes lg or wider", async () => {
    // jsdom has no matchMedia: a query list whose answer the test changes.
    const listeners = new Set<() => void>();
    const wide = {
      matches: false,
      addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
    };
    const matchMedia = vi.fn((query: string) => {
      expect(query).toBe("(min-width: 64rem)");
      return wide;
    });
    vi.stubGlobal("matchMedia", matchMedia);
    try {
      signedIn(ACME);
      orgEndpoint(ACME);
      renderRoutes(`/orgs/${ACME.id}/projects`, routes);
      await screen.findByRole("navigation", { name: "Main" });
      await openSheet();
      expect(listeners.size).toBe(1);

      wide.matches = true;
      act(() => {
        for (const listener of listeners) listener();
      });
      await waitFor(() => {
        expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
      });
      expect(listeners.size).toBe(0);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  test("choosing another organization in the sheet closes it", async () => {
    signedIn(ACME, BETA);
    orgEndpoint(ACME, BETA);
    const { address } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    const sheet = await openSheet();
    await userEvent.click(within(sheet).getByRole("button", { name: "Acme" }));
    await userEvent.click(await screen.findByRole("menuitemradio", { name: /Beta/ }));
    await waitFor(() => {
      expect(address()).toBe(`/orgs/${BETA.id}/projects`);
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
    });
  });

  test("no title over an organization that is not found", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    renderRoutes(`/orgs/${BETA.id}/projects`, routes);
    expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();
    expect(within(await banner()).queryByText("Projects")).toBeNull();
  });

  test("a sign-out from the avatar on its way keeps the sidebar's menu closed too; one POST", async () => {
    signedIn(ACME);
    orgEndpoint(ACME);
    let release: () => void = () => undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    let logouts = 0;
    server.use(
      http.post(getLogoutUrl(), async () => {
        logouts += 1;
        await pending;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    await screen.findByRole("navigation", { name: "Main" });
    const user = userEvent.setup();
    await user.click(within(await banner()).getByRole("button", { name: /^Account: / }));
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    const other = await accountTrigger();
    await waitFor(() => {
      expect(other).toHaveAttribute("aria-busy", "true");
    });
    await user.click(other);
    expect(screen.queryByRole("menu")).toBeNull();
    other.focus();
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(logouts).toBe(1);

    release();
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(logouts).toBe(1);
  });
});
