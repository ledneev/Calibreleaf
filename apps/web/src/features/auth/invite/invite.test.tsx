import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getAcceptInvitationNewAccountUrl,
  getAcceptInvitationUrl,
  getGetSessionQueryKey,
  getLoginUrl,
  getLogoutUrl,
  getPreviewInvitationUrl,
  type InvitationPreview,
  type MyOrganization,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { createBrowserRouter, RouterProvider } from "react-router";
import { routes } from "@/router";
import { createQueryClient } from "@/shared/api/query-client";
import { MESSAGES, WEAK_PASSWORD_MESSAGES } from "@/shared/api/errors";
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
  projectsPageEndpoints,
} from "@/test/harness";
import { server } from "@/test/msw-server";

const TOKEN = "tok3n-of-the-invitation";
const PASSWORD = "a long enough password";
const ORG: MyOrganization = {
  id: "0a000000-0000-4000-8000-00000000000a",
  name: "Acme",
  role: "member",
};
const PREVIEW: InvitationPreview = {
  organization: { id: ORG.id, name: ORG.name },
  role: "member",
  // Masked by the server (ADR-0004); the invitee types the full address.
  email: "i•••@example.com",
  password_policy: { min_length: 12, max_length: 128 },
};
const INVITEE = { id: "cccccccc-0000-0000-0000-000000000003", email: "invitee@example.com" };
const noContent = () => new HttpResponse(null, { status: 204 });

/** A list of answers (the last repeats) with the request bodies. */
function endpoint(url: string, answers: (() => Response | Promise<Response>)[]) {
  const bodies: string[] = [];
  server.use(
    http.post(url, async ({ request }) => {
      bodies.push(await request.text());
      const answer = answers[Math.min(bodies.length - 1, answers.length - 1)];
      if (!answer) throw new Error("endpoint needs an answer");
      return answer();
    }),
  );
  return { calls: () => bodies.length, bodies };
}

const previewOk = () => HttpResponse.json<InvitationPreview>(PREVIEW);
const sessionWithOrg = (user: typeof USER_A, token: string) => () =>
  HttpResponse.json<SessionOut>({ ...sessionOf(user, token), organizations: [ORG] });

/** The organization page after joining: its guard asks GET /api/orgs/{id}. */
function organizationPage() {
  projectsPageEndpoints();
  server.use(http.get(`/api/orgs/${ORG.id}`, () => HttpResponse.json<MyOrganization>(ORG)));
}

/** Every request the page sends, as "METHOD url". */
const requests: string[] = [];
function recordRequest({ request }: { request: Request }) {
  requests.push(`${request.method} ${request.url}`);
}
beforeEach(() => {
  requests.length = 0;
  server.events.on("request:start", recordRequest);
});
afterEach(() => {
  server.events.removeListener("request:start", recordRequest);
});

const intro = () => screen.findByText(PREVIEW.email, { exact: false });

describe("the token", () => {
  test("is read from the fragment, removed from the address and sent only in a POST body", async () => {
    sessionEndpoint([unauthenticated]);
    const preview = endpoint(getPreviewInvitationUrl(), [previewOk]);
    const { router } = renderRoutes(`/invite?x=1#token=${TOKEN}`, routes);

    expect(await intro()).toBeInTheDocument();
    // There was a fragment to remove, and it is gone; path and query stay.
    expect(router.state.location).toMatchObject({ pathname: "/invite", search: "?x=1", hash: "" });
    expect(preview.bodies).toEqual([JSON.stringify({ token: TOKEN })]);
    await settle();
    // Something was asked with GET (the session), and no request carried the token in its URL.
    expect(requests.some((r) => r.startsWith("GET "))).toBe(true);
    expect(requests.filter((r) => r.includes(TOKEN))).toEqual([]);
  });

  test("a browser router: the fragment leaves window.location without a new history entry", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    window.history.replaceState(null, "", `/invite?x=1#token=${TOKEN}`);
    const entries = window.history.length;
    expect(window.location.hash).toBe(`#token=${TOKEN}`);
    try {
      render(
        <QueryClientProvider client={createQueryClient()}>
          <RouterProvider router={createBrowserRouter(routes)} />
        </QueryClientProvider>,
      );
      expect(await intro()).toBeInTheDocument();
      await waitFor(() => {
        expect(window.location.hash).toBe("");
      });
      expect(window.location.search).toBe("?x=1");
      expect(window.history.length).toBe(entries);
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  test("one preview request in StrictMode", async () => {
    sessionEndpoint([unauthenticated]);
    const preview = endpoint(getPreviewInvitationUrl(), [previewOk]);
    renderRoutes(`/invite#token=${TOKEN}`, routes, { strict: true });
    expect(await intro()).toBeInTheDocument();
    await settle();
    expect(preview.calls()).toBe(1);
  });
});

describe("the preview", () => {
  test("no token: not valid, nothing asked", async () => {
    sessionEndpoint([unauthenticated]);
    const preview = endpoint(getPreviewInvitationUrl(), [previewOk]);
    renderRoutes("/invite", routes);
    expect(await screen.findByText(MESSAGES.invitation_invalid)).toBeInTheDocument();
    await settle();
    expect(preview.calls()).toBe(0);
  });

  test.each([
    ["far too long", "a".repeat(2000)],
    ["not the API's alphabet", "abc%3Cscript%3E"],
  ])("a token of another shape (%s): not valid, nothing sent (LOW-2)", async (_name, token) => {
    sessionEndpoint([unauthenticated]);
    const preview = endpoint(getPreviewInvitationUrl(), [previewOk]);
    renderRoutes(`/invite#token=${token}`, routes);
    expect(await screen.findByText(MESSAGES.invitation_invalid)).toBeInTheDocument();
    await settle();
    expect(preview.calls()).toBe(0);
  });

  test.each([
    ["404 (unknown, used, revoked, expired)", status(404, "not_found")],
    ["422 (a token the API cannot take)", status(422, "validation_error")],
  ])("%s: not valid", async (_name, answer) => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [answer]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    expect(await screen.findByText(MESSAGES.invitation_invalid)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to sign in" })).toHaveAttribute("href", "/sign-in");
  });

  test("5xx: an error and a retry that keeps the token", async () => {
    sessionEndpoint([unauthenticated]);
    const preview = endpoint(getPreviewInvitationUrl(), [status(503, "unknown"), previewOk]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await intro()).toBeInTheDocument();
    expect(preview.bodies).toEqual([
      JSON.stringify({ token: TOKEN }),
      JSON.stringify({ token: TOKEN }),
    ]);
  });
});

describe("the session on the page", () => {
  test("5xx or network on GET /session: an error, no form that creates an account", async () => {
    sessionEndpoint([status(503, "unknown"), status(503, "unknown"), unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    const retry = await screen.findByRole("button", { name: "Try again" }, { timeout: 3000 });
    expect(screen.queryByLabelText("E-mail")).toBeNull();
    await userEvent.click(retry);
    expect(await screen.findByLabelText("E-mail")).toBeInTheDocument();
  });

  test("another user answers GET /session: the page asks again and shows that user", async () => {
    sessionEndpoint([ok(USER_A, "tok-a"), ok(USER_B, "tok-b")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    const { queryClient } = renderRoutes(`/invite#token=${TOKEN}`, routes);
    expect(await screen.findByText(USER_A.email)).toBeInTheDocument();

    await act(async () => {
      await queryClient.refetchQueries({ queryKey: getGetSessionQueryKey() });
    });

    expect(await screen.findByText(USER_B.email)).toBeInTheDocument();
    expect(screen.queryByText(USER_A.email)).toBeNull();
  });
});

describe("signed in", () => {
  test("accept: the session is asked again and the organization opens", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a"), sessionWithOrg(USER_A, "tok-a")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    const accept = endpoint(getAcceptInvitationUrl(), [() => HttpResponse.json(ORG)]);
    organizationPage();
    const { address } = renderRoutes(`/invite#token=${TOKEN}`, routes);

    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));

    await waitFor(() => {
      expect(address()).toBe(`/orgs/${ORG.id}/projects`);
    });
    expect(accept.bodies).toEqual([JSON.stringify({ token: TOKEN })]);
    expect(session.calls()).toBeGreaterThanOrEqual(2);
  });

  test.each([
    ["invitation_email_mismatch", MESSAGES.invitation_email_mismatch],
    ["already_member", MESSAGES.already_member],
  ])("409 %s: a text, the page stays, nothing of the token cached", async (code, text) => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getAcceptInvitationUrl(), [status(409, code)]);
    const { queryClient } = renderRoutes(`/invite#token=${TOKEN}`, routes);

    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));

    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out to use another account" })).toBeVisible();
    await settle();
    // The page is still mounted (plan review M4).
    expect(cacheEntries(queryClient).filter((entry) => entry.includes(TOKEN))).toEqual([]);
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("sign out to use another account: guest forms, the same token, no sign-in page (H1)", async () => {
    const session = sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    const preview = endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getLogoutUrl(), [noContent]);
    const acceptNew = endpoint(getAcceptInvitationNewAccountUrl(), [
      sessionWithOrg(INVITEE, "tok-c"),
    ]);
    organizationPage();
    const { address } = renderRoutes(`/invite#token=${TOKEN}`, routes);

    await userEvent.click(
      await screen.findByRole("button", { name: "Sign out to use another account" }),
    );

    expect(await screen.findByLabelText("E-mail")).toBeInTheDocument();
    expect(address()).toBe("/invite");
    // Load, then once after the sign-out reset the session query; the preview is not asked again.
    expect(session.calls()).toBe(2);
    expect(preview.calls()).toBe(1);

    await userEvent.type(screen.getByLabelText("E-mail"), INVITEE.email);
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    await waitFor(() => {
      expect(address()).toBe(`/orgs/${ORG.id}/projects`);
    });
    expect(JSON.parse(acceptNew.bodies[0] ?? "{}")).toMatchObject({ token: TOKEN });
  });

  test("accept answers 401 (the session ended): the guest forms, with the token", async () => {
    sessionEndpoint([ok(USER_A, "tok-a"), unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getAcceptInvitationUrl(), [unauthenticated]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);

    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));

    expect(await screen.findByLabelText("E-mail")).toBeInTheDocument();
    expect(screen.getByText(MESSAGES.not_authenticated)).toBeInTheDocument();
  });

  test("another user signed in from another tab: the page shows them, no advice to reload (INFO-6)", async () => {
    // Accept is refused with csrf_invalid; the wrapper's refresh finds user B behind the cookie.
    // Reloading would lose the token: the fragment is gone.
    sessionEndpoint([ok(USER_A, "tok-a"), ok(USER_B, "tok-b")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    const accept = endpoint(getAcceptInvitationUrl(), [status(403, "csrf_invalid")]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);

    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));

    expect(await screen.findByText(MESSAGES.session_changed)).toBeInTheDocument();
    expect(await screen.findByText(USER_B.email)).toBeInTheDocument();
    expect(screen.queryByText(/reload/i)).toBeNull();
    expect(accept.calls()).toBe(1);
  });

  test("accept answers 404 (used or revoked meanwhile): not valid", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getAcceptInvitationUrl(), [status(404, "not_found")]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));
    expect(await screen.findByText(MESSAGES.invitation_invalid)).toBeInTheDocument();
  });
});

describe("a guest sets a password", () => {
  async function createAccount(email: string, password: string) {
    await userEvent.type(await screen.findByLabelText("E-mail"), email);
    await userEvent.type(screen.getByLabelText("Password"), password);
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
  }

  test("success: the new session, the organization, nothing secret cached", async () => {
    sessionEndpoint([unauthenticated, sessionWithOrg(INVITEE, "tok-c")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    const acceptNew = endpoint(getAcceptInvitationNewAccountUrl(), [
      sessionWithOrg(INVITEE, "tok-c"),
    ]);
    organizationPage();
    const { address, queryClient } = renderRoutes(`/invite#token=${TOKEN}`, routes);

    // The e-mail is typed (decision Р-2b-6); the hint carries the policy from the preview.
    expect(
      await screen.findByText("Use 12 to 128 characters. Very common passwords are not accepted."),
    ).toBeInTheDocument();
    await createAccount(INVITEE.email, PASSWORD);

    await waitFor(() => {
      expect(address()).toBe(`/orgs/${ORG.id}/projects`);
    });
    expect(JSON.parse(acceptNew.bodies[0] ?? "{}")).toEqual({
      token: TOKEN,
      email: INVITEE.email,
      password: PASSWORD,
    });
    await settle();
    const secret = cacheEntries(queryClient).filter(
      (entry) => entry.includes(TOKEN) || entry.includes(PASSWORD),
    );
    expect(secret).toEqual([]);
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("a password the policy refuses by length is not sent; code points count", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    const acceptNew = endpoint(getAcceptInvitationNewAccountUrl(), [status(409, "email_taken")]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    const emoji = String.fromCodePoint(0x1f600);

    // 11 emoji are 22 UTF-16 units but 11 characters: too short.
    await createAccount(INVITEE.email, emoji.repeat(11));
    expect(await screen.findByText(WEAK_PASSWORD_MESSAGES.too_short)).toBeInTheDocument();
    expect(acceptNew.calls()).toBe(0);
  });

  test("409 email_taken: the sign-in form, the e-mail kept", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getAcceptInvitationNewAccountUrl(), [status(409, "email_taken")]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);

    await createAccount(INVITEE.email, PASSWORD);

    expect(await screen.findByText(MESSAGES.email_taken)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Sign in and accept" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    expect(screen.getByLabelText("E-mail")).toHaveValue(INVITEE.email);
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  test.each([
    [
      "409 another e-mail",
      status(409, "invitation_email_mismatch"),
      MESSAGES.invitation_email_mismatch,
    ],
    [
      "422 too common",
      () =>
        HttpResponse.json(
          { error: { code: "weak_password", reason: "too_common" } },
          { status: 422 },
        ),
      WEAK_PASSWORD_MESSAGES.too_common,
    ],
    ["503 busy", status(503, "hashing_busy"), MESSAGES.hashing_busy],
  ])("%s: a text, still a guest", async (_name, answer, text) => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getAcceptInvitationNewAccountUrl(), [answer]);
    const { queryClient } = renderRoutes(`/invite#token=${TOKEN}`, routes);

    await createAccount("someone@example.com", PASSWORD);

    expect(await screen.findByText(text, { exact: false })).toBeInTheDocument();
    expect(screen.getByLabelText("E-mail")).toBeInTheDocument();
    await settle();
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("404: not valid", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getAcceptInvitationNewAccountUrl(), [status(404, "not_found")]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    await createAccount(INVITEE.email, PASSWORD);
    expect(await screen.findByText(MESSAGES.invitation_invalid)).toBeInTheDocument();
  });
});

describe("a guest signs in and accepts", () => {
  async function signInAndAccept() {
    await userEvent.click(await screen.findByRole("radio", { name: "Sign in and accept" }));
    await userEvent.type(screen.getByLabelText("E-mail"), INVITEE.email);
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Sign in and accept" }));
  }

  test("a wrong password: the text, still a guest, nothing accepted", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getLoginUrl(), [status(401, "invalid_credentials")]);
    const accept = endpoint(getAcceptInvitationUrl(), [() => HttpResponse.json(ORG)]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);

    await signInAndAccept();

    expect(await screen.findByText(MESSAGES.invalid_credentials)).toBeInTheDocument();
    expect(screen.getByLabelText("E-mail")).toBeInTheDocument();
    expect(accept.calls()).toBe(0);
  });

  test("signed in, then accepted: the organization opens", async () => {
    sessionEndpoint([unauthenticated, sessionWithOrg(INVITEE, "tok-c")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getLoginUrl(), [ok(INVITEE, "tok-c")]);
    const accept = endpoint(getAcceptInvitationUrl(), [() => HttpResponse.json(ORG)]);
    organizationPage();
    const { address, queryClient } = renderRoutes(`/invite#token=${TOKEN}`, routes);

    await signInAndAccept();

    await waitFor(() => {
      expect(address()).toBe(`/orgs/${ORG.id}/projects`);
    });
    expect(accept.bodies).toEqual([JSON.stringify({ token: TOKEN })]);
    await settle();
    expect(
      cacheEntries(queryClient).filter((e) => e.includes(TOKEN) || e.includes(PASSWORD)),
    ).toEqual([]);
  });

  test("signed in, but the invitation is for another e-mail: signed-in mode with the text", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    endpoint(getLoginUrl(), [ok(USER_A, "tok-a")]);
    endpoint(getAcceptInvitationUrl(), [status(409, "invitation_email_mismatch")]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);

    await signInAndAccept();

    expect(await screen.findByText(MESSAGES.invitation_email_mismatch)).toBeInTheDocument();
    expect(screen.getByText(USER_A.email)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out to use another account" })).toBeVisible();
  });
});

describe("a new invitation link in the same tab", () => {
  // Pasting a second link into the address bar of an open /invite page is a fragment-only
  // navigation: no reload, the same page component (found on the dev stack, not by jsdom tests).
  const TOKEN_B = "second-invitation-tok3n";
  const PREVIEW_B: InvitationPreview = {
    ...PREVIEW,
    organization: { id: "0b000000-0000-4000-8000-00000000000b", name: "Beta" },
    email: "o•••@example.com",
  };
  const INVITEE_B_EMAIL = "other@example.com";

  /** Answers the preview by the token in the body; records the tokens asked. */
  function previewByToken() {
    const asked: string[] = [];
    server.use(
      http.post(getPreviewInvitationUrl(), async ({ request }) => {
        const { token } = (await request.json()) as { token: string };
        asked.push(token);
        if (token === TOKEN) return previewOk();
        if (token === TOKEN_B) return HttpResponse.json<InvitationPreview>(PREVIEW_B);
        return status(404, "not_found")();
      }),
    );
    return asked;
  }

  test("#token=B while A is open: B is shown, asked with B, the fragment is gone", async () => {
    sessionEndpoint([unauthenticated]);
    const asked = previewByToken();
    const { router } = renderRoutes(`/invite#token=${TOKEN}`, routes);
    expect(await screen.findByText(PREVIEW.email, { exact: false })).toBeInTheDocument();

    await act(async () => {
      await router.navigate(`/invite#token=${TOKEN_B}`);
    });

    expect(await screen.findByText(PREVIEW_B.email, { exact: false })).toBeInTheDocument();
    expect(screen.queryByText(PREVIEW.email, { exact: false })).toBeNull();
    expect(asked).toEqual([TOKEN, TOKEN_B]);
    await waitFor(() => {
      expect(router.state.location.hash).toBe("");
    });
  });

  test.each(["", "#foo", "#token="])(
    "%j keeps the current token and the page (nothing asked, typed text stays)",
    async (hash) => {
      sessionEndpoint([unauthenticated]);
      const asked = previewByToken();
      const { router } = renderRoutes(`/invite#token=${TOKEN}`, routes);
      await userEvent.type(await screen.findByLabelText("E-mail"), "typed@example.com");

      await act(async () => {
        await router.navigate(`/invite${hash}`);
      });
      await settle();

      expect(screen.getByText(PREVIEW.email, { exact: false })).toBeInTheDocument();
      expect(screen.getByLabelText("E-mail")).toHaveValue("typed@example.com");
      expect(asked).toEqual([TOKEN]);
      expect(router.state.location.hash).toBe("");
    },
  );

  test("the same link again: the page stays, the fragment is removed", async () => {
    sessionEndpoint([unauthenticated]);
    const asked = previewByToken();
    const { router } = renderRoutes(`/invite#token=${TOKEN}`, routes);
    await userEvent.type(await screen.findByLabelText("E-mail"), "typed@example.com");

    await act(async () => {
      await router.navigate(`/invite#token=${TOKEN}`);
    });
    await settle();

    expect(screen.getByLabelText("E-mail")).toHaveValue("typed@example.com");
    expect(asked).toEqual([TOKEN]);
    expect(router.state.location.hash).toBe("");
  });

  test("a request of A still on its way when B opens: B's page, no trace of A cached", async () => {
    sessionEndpoint([unauthenticated, unauthenticated]);
    previewByToken();
    let releaseA: () => void = () => undefined;
    const aAnswered = new Promise<void>((resolve) => {
      releaseA = resolve;
    });
    const bodies: string[] = [];
    const userB = { id: "dddddddd-0000-0000-0000-000000000004", email: INVITEE_B_EMAIL };
    projectsPageEndpoints();
    server.use(
      http.post(getAcceptInvitationNewAccountUrl(), async ({ request }) => {
        const body = await request.text();
        bodies.push(body);
        if (body.includes(`"${TOKEN}"`)) {
          await aAnswered;
          return sessionWithOrg(INVITEE, "tok-a-new")();
        }
        return HttpResponse.json<SessionOut>({
          ...sessionOf(userB, "tok-b-new"),
          organizations: [],
        });
      }),
      http.get(`/api/orgs/${PREVIEW_B.organization.id}`, () =>
        HttpResponse.json<MyOrganization>({ ...ORG, ...PREVIEW_B.organization }),
      ),
    );
    const { router, queryClient, address } = renderRoutes(`/invite#token=${TOKEN}`, routes);
    await userEvent.type(await screen.findByLabelText("E-mail"), INVITEE.email);
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    await waitFor(() => {
      expect(bodies).toHaveLength(1);
    });

    await act(async () => {
      await router.navigate(`/invite#token=${TOKEN_B}`);
    });
    expect(await screen.findByText(PREVIEW_B.email, { exact: false })).toBeInTheDocument();
    await act(async () => {
      releaseA();
      await settle();
    });

    // Known gap (backlog, 2026-11-17): A's late answer created A's account on the server and the
    // wrapper took its session (the cookie is now A's invitee's), but A's page is gone, so nothing
    // adopted it: B's page still shows the guest forms. Pinned here so a change is noticed.
    expect(address()).toBe("/invite");
    expect(screen.queryByText("Signed in as", { exact: false })).toBeNull();
    expect(screen.getByLabelText("E-mail")).toBeInTheDocument();
    expect(
      cacheEntries(queryClient).filter((e) => e.includes(TOKEN) || e.includes(PASSWORD)),
    ).toEqual([]);
    expect(queryClient.getMutationCache().getAll()).toEqual([]);

    // The next request works: B's own account.
    await userEvent.clear(screen.getByLabelText("E-mail"));
    await userEvent.type(screen.getByLabelText("E-mail"), INVITEE_B_EMAIL);
    await userEvent.type(screen.getByLabelText("Password"), PASSWORD);
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    await waitFor(() => {
      expect(address()).toBe(`/orgs/${PREVIEW_B.organization.id}/projects`);
    });
    expect(JSON.parse(bodies.at(-1) ?? "{}")).toMatchObject({ token: TOKEN_B });
    await settle();
    expect(
      cacheEntries(queryClient).filter(
        (e) => e.includes(TOKEN) || e.includes(TOKEN_B) || e.includes(PASSWORD),
      ),
    ).toEqual([]);
  });

  test("a browser router: neither token stays in the address, the history state or a cache", async () => {
    sessionEndpoint([unauthenticated]);
    previewByToken();
    window.history.replaceState(null, "", `/invite#token=${TOKEN}`);
    const queryClient = createQueryClient();
    try {
      render(
        <QueryClientProvider client={queryClient}>
          <RouterProvider router={createBrowserRouter(routes)} />
        </QueryClientProvider>,
      );
      expect(await screen.findByText(PREVIEW.email, { exact: false })).toBeInTheDocument();
      await waitFor(() => {
        expect(window.location.hash).toBe("");
      });

      // What pasting the second link does: a fragment navigation of the document.
      await act(async () => {
        window.location.hash = `#token=${TOKEN_B}`;
        await settle();
      });

      expect(await screen.findByText(PREVIEW_B.email, { exact: false })).toBeInTheDocument();
      await waitFor(() => {
        expect(window.location.hash).toBe("");
      });
      const state = JSON.stringify(window.history.state);
      expect(state).not.toContain(TOKEN);
      expect(state).not.toContain(TOKEN_B);
      expect(window.location.href).not.toContain("token");
      expect(
        cacheEntries(queryClient).filter((e) => e.includes(TOKEN) || e.includes(TOKEN_B)),
      ).toEqual([]);
      expect(queryClient.getMutationCache().getAll()).toEqual([]);
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});

describe("double submit", () => {
  test("set a password: a second click and Enter create one account", async () => {
    sessionEndpoint([unauthenticated]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    let release: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      release = resolve;
    });
    const acceptNew = endpoint(getAcceptInvitationNewAccountUrl(), [
      async () => {
        await answered;
        return status(409, "email_taken")();
      },
    ]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("E-mail"), INVITEE.email);
    await user.type(screen.getByLabelText("Password"), PASSWORD);
    const submit = screen.getByRole("button", { name: "Create account and join" });
    await user.click(submit);
    await waitFor(() => {
      expect(submit).toHaveAttribute("aria-busy", "true");
    });

    await user.click(submit);
    await user.type(screen.getByLabelText("Password"), "{Enter}");
    await settle();
    expect(acceptNew.calls()).toBe(1);
    release();
    expect(await screen.findByText(MESSAGES.email_taken)).toBeInTheDocument();
    expect(acceptNew.calls()).toBe(1);
  });

  test("signed in: a double click on Accept while it is on its way sends one accept", async () => {
    sessionEndpoint([ok(USER_A, "tok-a")]);
    endpoint(getPreviewInvitationUrl(), [previewOk]);
    let release: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      release = resolve;
    });
    // An answer that arrives at once would end the request before the second click: that second
    // click is then a new attempt after an error, not a duplicate. Held back, it is a duplicate.
    const accept = endpoint(getAcceptInvitationUrl(), [
      async () => {
        await answered;
        return status(409, "already_member")();
      },
    ]);
    renderRoutes(`/invite#token=${TOKEN}`, routes);
    const user = userEvent.setup();
    await user.dblClick(await screen.findByRole("button", { name: "Accept invitation" }));
    await settle();
    expect(accept.calls()).toBe(1);
    release();
    expect(await screen.findByText(MESSAGES.already_member)).toBeInTheDocument();
    expect(accept.calls()).toBe(1);
  });
});
