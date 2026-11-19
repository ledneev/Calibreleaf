import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getReauthenticateUrl,
  type InvitationOut,
  type MyOrganization,
  type Role,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { INVITATION_MESSAGES, invitationOriginWarning, MESSAGES } from "@/shared/api/errors";
import { tokenFromHash } from "@/shared/auth/invite-link";
import { cacheEntries, renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PASSWORD = "correct horse battery staple";
const TOKEN = "Tok3n_of-the-invitation_link_0123456789ab";
const LINK = `http://localhost:5173/invite#token=${TOKEN}`;
const invitation = (
  id: string,
  email: string,
  role: Role,
  state: InvitationOut["status"] = "pending",
): InvitationOut => ({
  id,
  email,
  role,
  status: state,
  invited_by: USER_A.id,
  created_at: "2026-11-17T00:00:00Z",
  expires_at: "2026-11-24T00:00:00Z",
});
const OWNER_INVITE = invitation(
  "1a000000-0000-4000-8000-000000000001",
  "boss@example.com",
  "owner",
);
const MEMBER_INVITE = invitation(
  "1a000000-0000-4000-8000-000000000002",
  "new@example.com",
  "member",
);
const created =
  (link = LINK) =>
  () =>
    HttpResponse.json(
      {
        invitation: invitation(
          "1a000000-0000-4000-8000-000000000003",
          "invitee@example.com",
          "member",
        ),
        link,
      },
      { status: 201 },
    );

type Answer = () => Response | Promise<Response>;

function answers(list: Answer[]) {
  const calls: { path: string; body: string }[] = [];
  const next = async (request: Request) => {
    calls.push({ path: new URL(request.url).pathname, body: await request.text() });
    const answer = list[Math.min(calls.length - 1, list.length - 1)];
    if (!answer) throw new Error("needs an answer");
    return answer();
  };
  return { calls, next };
}

/** A promise to hold an answer back, and its release. */
function held() {
  let release: () => void = () => undefined;
  const until = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { until, release };
}

/** Every request, as "METHOD url". */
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

function setup({
  role,
  orgRoles = [role],
  invitations = [[OWNER_INVITE, MEMBER_INVITE]],
  create = [created()],
  revoke = [() => new HttpResponse(null, { status: 204 })],
}: {
  role: Role;
  orgRoles?: Role[];
  invitations?: (InvitationOut[] | number)[];
  create?: Answer[];
  revoke?: Answer[];
}) {
  const org = answers(
    orgRoles.map(
      (r) => () => HttpResponse.json<MyOrganization>({ id: ORG_ID, name: "Acme", role: r }),
    ),
  );
  const list = answers(
    invitations.map((answer) =>
      typeof answer === "number"
        ? status(answer, "forbidden")
        : () => HttpResponse.json<InvitationOut[]>(answer),
    ),
  );
  const creates = answers(create);
  const revokes = answers(revoke);
  const reauth = answers([() => new HttpResponse(null, { status: 204 })]);
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json<SessionOut>({
        ...sessionOf(USER_A, "tok-a"),
        organizations: [{ id: ORG_ID, name: "Acme", role }],
      }),
    ),
    http.get(`/api/orgs/${ORG_ID}`, ({ request }) => org.next(request)),
    http.get(`/api/orgs/${ORG_ID}/members`, () => HttpResponse.json([])),
    http.get(`/api/orgs/${ORG_ID}/invitations`, ({ request }) => list.next(request)),
    http.post(`/api/orgs/${ORG_ID}/invitations`, ({ request }) => creates.next(request)),
    http.delete(`/api/orgs/${ORG_ID}/invitations/:id`, ({ request }) => revokes.next(request)),
    http.post(getReauthenticateUrl(), ({ request }) => reauth.next(request)),
  );
  const rendered = renderRoutes(`/orgs/${ORG_ID}/members`, routes);
  return { ...rendered, org, list, creates, revokes, reauth };
}

async function openInvite(user = userEvent.setup()) {
  await user.click(await screen.findByRole("button", { name: "Invite…" }));
  const dialog = await screen.findByRole("dialog", { name: "Invite to the organization" });
  await user.type(within(dialog).getByLabelText("E-mail"), "invitee@example.com");
  return { dialog, user };
}

const linkField = () => screen.queryByRole("textbox", { name: "Invitation link" });

describe("who sees invitations", () => {
  test("a member: no section and no request for the list", async () => {
    setup({ role: "member" });
    expect(await screen.findByRole("heading", { name: "Members" })).toBeInTheDocument();
    await settle();
    expect(screen.queryByRole("heading", { name: "Invitations" })).toBeNull();
    expect(requests.filter((r) => r.includes("/invitations"))).toEqual([]);
  });

  test.each<Role>(["owner", "admin"])(
    "an %s invites without choosing a role: an invitation grants member only",
    async (role) => {
      setup({ role });
      const { dialog } = await openInvite();
      expect(within(dialog).queryByRole("radiogroup")).toBeNull();
      expect(within(dialog).getByText(/join as a member/)).toBeInTheDocument();
    },
  );

  test("an admin cannot revoke an owner invitation; the list shows the server's status", async () => {
    setup({
      role: "admin",
      invitations: [
        [
          OWNER_INVITE,
          MEMBER_INVITE,
          invitation(
            "1a000000-0000-4000-8000-000000000009",
            "old@example.com",
            "member",
            "expired",
          ),
        ],
      ],
    });
    expect(await screen.findByText(MEMBER_INVITE.email)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: `Revoke the invitation for ${OWNER_INVITE.email}` }),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: `Revoke the invitation for ${MEMBER_INVITE.email}` }),
    ).toBeInTheDocument();
    expect(screen.getByText("Expired")).toBeInTheDocument();
    // Below md the columns hide; the status is in the line under the e-mail, as text.
    expect(
      screen.getByText((text) => text.startsWith("Member · Expired · Expires ")),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Revoke the invitation for old@example.com" }),
    ).toBeNull();
  });
});

describe("creating an invitation", () => {
  test("the link once, as read-only text, then gone; never in a log, a URL or a cache", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((name) =>
      vi.spyOn(console, name),
    );
    try {
      const { creates, list, queryClient } = setup({ role: "owner" });
      const { dialog, user } = await openInvite();
      await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));

      const field = await screen.findByRole("textbox", { name: "Invitation link" });
      expect(field).toHaveValue(LINK);
      expect(field).toHaveAttribute("readonly");
      expect(screen.queryByRole("link", { name: /invite/ })).toBeNull();
      expect(screen.getAllByDisplayValue(LINK)).toHaveLength(1);
      expect(creates.calls[0]?.body).toBe(JSON.stringify({ email: "invitee@example.com" }));
      await waitFor(() => {
        expect(list.calls.length).toBeGreaterThanOrEqual(2);
      });
      // While the dialog shows it, the link lives in its state only: the mutation was reset
      // (with gcTime 0 it would otherwise stay in the cache, data and all, until the dialog goes).
      await settle();
      expect(cacheEntries(queryClient).filter((e) => e.includes(TOKEN))).toEqual([]);
      expect(queryClient.getMutationCache().getAll()).toEqual([]);
      // The link the dialog shows is one the invitation page accepts.
      expect(tokenFromHash(new URL((field as HTMLInputElement).value).hash)).toBe(TOKEN);

      await user.click(screen.getByRole("button", { name: "Done" }));
      await waitFor(() => {
        expect(screen.queryByRole("dialog")).toBeNull();
      });
      expect(document.body.innerHTML).not.toContain(TOKEN);
      await settle();
      expect(cacheEntries(queryClient).filter((e) => e.includes(TOKEN))).toEqual([]);
      expect(queryClient.getMutationCache().getAll()).toEqual([]);
      expect(requests.filter((r) => r.includes(TOKEN))).toEqual([]);
      for (const spy of spies) {
        expect(JSON.stringify(spy.mock.calls)).not.toContain(TOKEN);
      }
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  test("a double click and Enter create one invitation", async () => {
    const answer = held();
    const { creates } = setup({
      role: "owner",
      create: [
        async () => {
          await answer.until;
          return created()();
        },
      ],
    });
    const { dialog, user } = await openInvite();
    const submit = within(dialog).getByRole("button", { name: "Create invitation" });
    await user.dblClick(submit);
    await user.type(within(dialog).getByLabelText("E-mail"), "{Enter}");
    await settle();
    expect(creates.calls).toHaveLength(1);
    answer.release();
    expect(await screen.findByRole("textbox", { name: "Invitation link" })).toBeInTheDocument();
    expect(creates.calls).toHaveLength(1);
  });

  test("the dialog cannot be closed while the request is on its way; the link then shows", async () => {
    const answer = held();
    setup({
      role: "owner",
      create: [
        async () => {
          await answer.until;
          return created()();
        },
      ],
    });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    await waitFor(() => {
      expect(within(dialog).getByRole("button", { name: "Create invitation" })).toHaveAttribute(
        "aria-busy",
        "true",
      );
    });

    await user.keyboard("{Escape}");
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("dialog", { name: "Invite to the organization" })).toBeInTheDocument();

    answer.release();
    expect(await screen.findByRole("textbox", { name: "Invitation link" })).toHaveValue(LINK);
  });

  test("Cancel in the password dialog: the invite dialog is usable again, no link, nothing created", async () => {
    const { creates } = setup({
      role: "owner",
      create: [status(403, "reauthentication_required"), created()],
    });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    const reauth = await screen.findByRole("dialog", { name: "Confirm your password" });
    await user.click(within(reauth).getByRole("button", { name: "Cancel" }));

    expect(
      await within(dialog).findByText(MESSAGES.reauthentication_cancelled),
    ).toBeInTheDocument();
    const submit = within(dialog).getByRole("button", { name: "Create invitation" });
    expect(submit).not.toHaveAttribute("aria-busy");
    expect(linkField()).toBeNull();
    expect(creates.calls).toHaveLength(1);
    // Usable: Cancel closes it now.
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  test("after the password, the same body again, one re-authentication, one link", async () => {
    const { creates, reauth } = setup({
      role: "owner",
      create: [status(403, "reauthentication_required"), created()],
    });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    const reauthDialog = await screen.findByRole("dialog", { name: "Confirm your password" });
    await user.type(within(reauthDialog).getByLabelText("Password"), PASSWORD);
    await user.click(within(reauthDialog).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByRole("textbox", { name: "Invitation link" })).toHaveValue(LINK);
    expect(creates.calls.map((c) => c.body)).toEqual([
      JSON.stringify({ email: "invitee@example.com" }),
      JSON.stringify({ email: "invitee@example.com" }),
    ]);
    expect(reauth.calls).toHaveLength(1);
    expect(screen.getAllByDisplayValue(LINK)).toHaveLength(1);
  });

  test("no answer at all: no link, the list asked again, a text to check it", async () => {
    const { list } = setup({ role: "owner", create: [() => HttpResponse.error()] });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));

    expect(await within(dialog).findByText(INVITATION_MESSAGES.unconfirmed)).toBeInTheDocument();
    expect(linkField()).toBeNull();
    await waitFor(() => {
      expect(list.calls.length).toBeGreaterThanOrEqual(2);
    });
  });

  test.each([
    ["another path", "http://localhost:5173/elsewhere#token=x"],
    ["a javascript: link", `javascript:/invite#token=${TOKEN}`],
    ["a user name and password", `http://user:pw@localhost:5173/invite#token=${TOKEN}`],
  ])("a link the invitation page would not accept is not shown: %s", async (_name, link) => {
    setup({ role: "owner", create: [created(link)] });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    expect(
      await within(dialog).findByText(INVITATION_MESSAGES.unreadable_link),
    ).toBeInTheDocument();
    expect(linkField()).toBeNull();
  });

  test("demoted meanwhile (I2): forbidden, the section goes, the text stays on the page", async () => {
    const { org } = setup({
      role: "admin",
      orgRoles: ["admin", "member"],
      create: [status(403, "forbidden")],
    });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));

    expect(await screen.findByText(INVITATION_MESSAGES.create_forbidden)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Invitations" })).toBeNull();
    });
    expect(screen.getByText(INVITATION_MESSAGES.create_forbidden)).toBeInTheDocument();
    expect(org.calls.length).toBeGreaterThanOrEqual(2);
  });
});

describe("copying the link", () => {
  test("success says so", async () => {
    setup({ role: "owner" });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    await user.click(await screen.findByRole("button", { name: "Copy link" }));
    expect(await screen.findByText("Copied.")).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe(LINK);
  });

  test("a refused clipboard says to copy by hand, never 'Copied'", async () => {
    setup({ role: "owner" });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    await screen.findByRole("textbox", { name: "Invitation link" });
    const write = vi
      .spyOn(navigator.clipboard, "writeText")
      .mockRejectedValue(new DOMException("denied", "NotAllowedError"));
    try {
      await user.click(screen.getByRole("button", { name: "Copy link" }));
      expect(
        await screen.findByText("Could not copy. Select the link and copy it manually."),
      ).toBeInTheDocument();
      expect(screen.queryByText("Copied.")).toBeNull();
    } finally {
      write.mockRestore();
    }
  });
});

describe("revoking an invitation", () => {
  test("through a confirmation: DELETE, the list asked again", async () => {
    const { revokes, list } = setup({ role: "owner" });
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", {
        name: `Revoke the invitation for ${MEMBER_INVITE.email}`,
      }),
    );
    const confirm = await screen.findByRole("alertdialog", {
      name: `Revoke the invitation for ${MEMBER_INVITE.email}?`,
    });
    expect(revokes.calls).toHaveLength(0);
    await user.click(within(confirm).getByRole("button", { name: "Revoke invitation" }));

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(revokes.calls.map((c) => c.path)).toEqual([
      `/api/orgs/${ORG_ID}/invitations/${MEMBER_INVITE.id}`,
    ]);
    expect(list.calls.length).toBeGreaterThanOrEqual(2);
  });

  test("no longer pending: the text in the confirmation, the organization asked again", async () => {
    const { org } = setup({ role: "owner", revoke: [status(404, "not_found")] });
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", {
        name: `Revoke the invitation for ${MEMBER_INVITE.email}`,
      }),
    );
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Revoke invitation" }));
    expect(
      await within(confirm).findByText(INVITATION_MESSAGES.revoke_not_found),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(org.calls.length).toBeGreaterThanOrEqual(2);
    });
  });
});

test("the list answering 403 in the background makes the guard ask the organization again", async () => {
  const { org } = setup({ role: "admin", orgRoles: ["admin", "member"], invitations: [403] });
  await waitFor(() => {
    expect(org.calls.length).toBeGreaterThanOrEqual(2);
  });
  await waitFor(() => {
    expect(screen.queryByRole("heading", { name: "Invitations" })).toBeNull();
  });
});

describe("a link that points elsewhere (decision 2026-11-17, option 3)", () => {
  test("same origin as this page: the link, no warning", async () => {
    const here = `${window.location.origin}/invite#token=${TOKEN}`;
    setup({ role: "owner", create: [created(here)] });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByRole("textbox", { name: "Invitation link" })).toHaveValue(here);
    expect(screen.queryByText(/BENCHPRESS_ALLOWED_ORIGIN/)).toBeNull();
  });

  test("another origin: the link anyway, a warning naming it as text, Copy still works", async () => {
    expect(new URL(LINK).origin).not.toBe(window.location.origin);
    setup({ role: "owner", create: [created(LINK)] });
    const { dialog, user } = await openInvite();
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));

    expect(await screen.findByRole("textbox", { name: "Invitation link" })).toHaveValue(LINK);
    const warning = screen.getByText(invitationOriginWarning("http://localhost:5173"));
    expect(warning).toBeInTheDocument();
    expect(within(warning).queryByRole("link")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(await screen.findByText("Copied.")).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe(LINK);
  });
});

test("the dialog shows and copies the link rebuilt from origin and token (extra fragment parameters dropped), and still warns about another origin", async () => {
  const raw = `  HTTP://LOCALHOST:5173/a/../invite#x=1&token=${TOKEN}&y=%3Cb%3E  `;
  setup({ role: "owner", create: [created(raw)] });
  const { dialog, user } = await openInvite();
  await user.click(within(dialog).getByRole("button", { name: "Create invitation" }));
  expect(await screen.findByRole("textbox", { name: "Invitation link" })).toHaveValue(LINK);
  expect(screen.getByText(invitationOriginWarning("http://localhost:5173"))).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Copy link" }));
  expect(await navigator.clipboard.readText()).toBe(LINK);
});

test("revoke: the confirmation stays open while the request is on its way; the refusal is shown in it", async () => {
  let release: () => void = () => undefined;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  setup({
    role: "owner",
    revoke: [
      async () => {
        await pending;
        return status(404, "not_found")();
      },
    ],
  });
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: `Revoke the invitation for ${MEMBER_INVITE.email}` }),
  );
  const confirm = await screen.findByRole("alertdialog");
  await user.click(within(confirm).getByRole("button", { name: "Revoke invitation" }));
  await waitFor(() => {
    expect(within(confirm).getByRole("button", { name: "Revoke invitation" })).toHaveAttribute(
      "aria-busy",
      "true",
    );
  });
  const cancel = within(confirm).getByRole("button", { name: "Cancel" });
  expect(cancel).toHaveAttribute("aria-disabled", "true");
  await user.keyboard("{Escape}");
  await user.click(cancel);
  expect(confirm).toBeInTheDocument();

  release();
  expect(
    await within(confirm).findByText(INVITATION_MESSAGES.revoke_not_found),
  ).toBeInTheDocument();
});
