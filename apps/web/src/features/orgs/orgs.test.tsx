import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { getGetSessionQueryKey, type MyOrganization, type SessionOut } from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import {
  renderRoutes,
  returnToTabLater,
  sessionEndpoint,
  sessionOf,
  settle,
  status,
  unauthenticated,
  USER_A,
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

const withOrgs =
  (...organizations: MyOrganization[]) =>
  () =>
    HttpResponse.json<SessionOut>({ ...sessionOf(USER_A, "tok-a"), organizations });

/** Answers GET /api/orgs/{id} per organization from a list (the last answer repeats). */
function orgEndpoint(answers: Record<string, (() => Response)[]>) {
  const calls: string[] = [];
  server.use(
    http.get("/api/orgs/:orgId", ({ params }) => {
      const id = String(params.orgId);
      calls.push(id);
      const list = answers[id] ?? [status(404, "not_found")];
      const respond = list[Math.min(calls.filter((c) => c === id).length - 1, list.length - 1)];
      if (!respond) throw new Error("orgEndpoint needs at least one answer");
      return respond();
    }),
  );
  return { calls: (id?: string) => calls.filter((c) => id === undefined || c === id).length };
}

const found = (org: MyOrganization) => () => HttpResponse.json<MyOrganization>(org);

describe("/", () => {
  test("goes to the first organization's projects", async () => {
    sessionEndpoint([withOrgs(ACME, BETA)]);
    orgEndpoint({ [ACME.id]: [found(ACME)] });
    const { address, navigations } = renderRoutes("/", routes);

    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByText("Acme")).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${ACME.id}/projects`);
    await settle();
    expect(navigations).toEqual([`/orgs/${ACME.id}/projects`]);
  });

  test("without organizations: an empty state, and sign-out is still there", async () => {
    sessionEndpoint([withOrgs()]);
    renderRoutes("/", routes);

    expect(
      await screen.findByRole("heading", { name: "No organizations yet" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Account: / })).toBeInTheDocument();
    expect(screen.getByRole("main")).toBeInTheDocument();
  });

  test("waits for a session being fetched again instead of following the old list", async () => {
    // A member of Acme leaves it: the session is fetched again on the way to "/". The old list
    // must not send them back into Acme (plan review M6).
    sessionEndpoint([withOrgs(ACME), withOrgs()]);
    const orgs = orgEndpoint({ [ACME.id]: [found(ACME)] });
    const { router, queryClient, navigations } = renderRoutes(`/orgs/${ACME.id}/members`, routes);
    expect(await screen.findByRole("heading", { name: "Members" })).toBeInTheDocument();

    await act(async () => {
      void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
      await router.navigate("/");
    });

    expect(
      await screen.findByRole("heading", { name: "No organizations yet" }),
    ).toBeInTheDocument();
    await settle();
    expect(navigations).toEqual(["/"]);
    expect(orgs.calls()).toBe(1);
  });
});

describe("the membership guard", () => {
  test("an organization's index goes to its projects", async () => {
    sessionEndpoint([withOrgs(ACME)]);
    orgEndpoint({ [ACME.id]: [found(ACME)] });
    const { address } = renderRoutes(`/orgs/${ACME.id}`, routes);

    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${ACME.id}/projects`);
  });

  test.each([
    ["not a UUID", "acme"],
    ["upper case", ACME.id.toUpperCase()],
    ["dot segment", "%2e%2e"],
  ])("%s: not found without a request", async (_name, id) => {
    sessionEndpoint([withOrgs(ACME)]);
    const orgs = orgEndpoint({});
    renderRoutes(`/orgs/${id}/projects`, routes);

    expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();
    await settle();
    expect(orgs.calls()).toBe(0);
  });

  test("404 looks the same for a missing and a foreign organization", async () => {
    sessionEndpoint([withOrgs(ACME)]);
    orgEndpoint({});
    const foreign = renderRoutes(`/orgs/${BETA.id}/projects`, routes);
    const text = (await screen.findByText(MESSAGES.organization_not_found)).textContent;
    expect(screen.queryByRole("heading", { name: "Projects" })).toBeNull();
    foreign.unmount();

    renderRoutes("/orgs/0c000000-0000-4000-8000-00000000000c/projects", routes);
    expect((await screen.findByText(MESSAGES.organization_not_found)).textContent).toBe(text);
  });

  describe("with a clock", () => {
    beforeEach(() => {
      vi.useFakeTimers({ toFake: ["Date"] });
    });
    afterEach(() => {
      vi.useRealTimers();
    });

    test("a background 404 wins over cached data and asks no more", async () => {
      // Removed from Acme while the page was open: the refetch on focus answers 404.
      sessionEndpoint([withOrgs(ACME)]);
      const orgs = orgEndpoint({ [ACME.id]: [found(ACME), status(404, "not_found")] });
      const { router } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
      expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();

      returnToTabLater();

      expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();
      expect(screen.queryByRole("heading", { name: "Projects" })).toBeNull();
      await settle();
      expect(orgs.calls()).toBe(2);

      // A later render of the guard (here another page of the same organization) must not
      // rebuild the query and ask again, as removing a query it observes would (fact check of
      // plan v2, (a)).
      await act(async () => {
        await router.navigate(`/orgs/${ACME.id}/members`);
      });
      await settle();
      expect(orgs.calls()).toBe(2);
      expect(screen.queryByText("Loading…")).toBeNull();
      expect(screen.getByText(MESSAGES.organization_not_found)).toBeInTheDocument();
    });
  });

  test("another organization in the URL: asked again, nothing of the first shown", async () => {
    sessionEndpoint([withOrgs(ACME, BETA)]);
    orgEndpoint({ [ACME.id]: [found(ACME)] });
    // Added after orgEndpoint, so it answers first (MSW prefers the newest handler).
    let releaseBeta: () => void = () => undefined;
    const betaAnswered = new Promise<void>((resolve) => {
      releaseBeta = resolve;
    });
    server.use(
      http.get(`/api/orgs/${BETA.id}`, async () => {
        await betaAnswered;
        return HttpResponse.json<MyOrganization>(BETA);
      }),
    );
    const { router } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    expect(await screen.findByText("Acme")).toBeInTheDocument();

    await act(async () => {
      await router.navigate(`/orgs/${BETA.id}/projects`);
    });

    // While Beta loads, Acme's name and role are gone (no placeholder data, plan review L5).
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    expect(screen.queryByText("Acme")).toBeNull();
    releaseBeta();
    expect(await screen.findByText("Beta")).toBeInTheDocument();
  });

  test("an error without data: a message and a retry that loads the page", async () => {
    sessionEndpoint([withOrgs(ACME)]);
    const orgs = orgEndpoint({
      [ACME.id]: [status(503, "unknown"), status(503, "unknown"), found(ACME)],
    });
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);

    // One automatic retry after a 5xx, about a second apart.
    const alert = await screen.findByRole("alert", {}, { timeout: 3000 });
    expect(alert).toHaveTextContent(MESSAGES.hashing_busy);
    expect(orgs.calls()).toBe(2);
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
  });
});

describe("an unknown address", () => {
  test("a guest goes to sign-in and comes back to it", async () => {
    sessionEndpoint([unauthenticated]);
    const { address } = renderRoutes("/nowhere?x=1", routes);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(address()).toBe("/sign-in?next=%2Fnowhere%3Fx%3D1");
  });

  test.each(["/nowhere", `/orgs/${ACME.id}/settings`])(
    "a member sees not found at %s in the shell",
    async (path) => {
      sessionEndpoint([withOrgs(ACME)]);
      orgEndpoint({ [ACME.id]: [found(ACME)] });
      renderRoutes(path, routes);
      expect(await screen.findByText(MESSAGES.page_not_found)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /^Account: / })).toBeInTheDocument();
      await waitFor(() => {
        expect(screen.getAllByRole("main")).toHaveLength(1);
      });
    },
  );
});

describe("removed from an organization (PR-2b-1 security review L2)", () => {
  test("'Go to your organizations' does not lead back into it", async () => {
    // Removed from Acme while its page was open. The session is less than 30 s old, so it is
    // not stale; the server's list no longer has Acme.
    sessionEndpoint([withOrgs(ACME, BETA), withOrgs(BETA)]);
    orgEndpoint({
      [ACME.id]: [found(ACME), status(404, "not_found")],
      [BETA.id]: [found(BETA)],
    });
    const { address, queryClient } = renderRoutes(`/orgs/${ACME.id}/projects`, routes);
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: [`/api/orgs/${ACME.id}`] });
    });
    expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("link", { name: "Go to your organizations" }));

    await waitFor(() => {
      expect(address()).toBe(`/orgs/${BETA.id}/projects`);
    });
    expect(await within(screen.getByRole("main")).findByText("Beta")).toBeInTheDocument();
  });
});

describe("an answer for another organization (PR-2b-1 security review I4)", () => {
  test("is not found, and nothing of it reaches the page", async () => {
    sessionEndpoint([withOrgs(ACME, BETA)]);
    // The API answers for Acme's id with Beta.
    orgEndpoint({ [ACME.id]: [found(BETA)] });
    renderRoutes(`/orgs/${ACME.id}/projects`, routes);

    expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Projects" })).toBeNull();
    expect(within(screen.getByRole("main")).queryByText("Beta")).toBeNull();
    // The shell does not offer the navigation of an organization it could not confirm.
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });
});
