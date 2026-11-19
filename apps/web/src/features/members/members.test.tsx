import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getReauthenticateUrl,
  type MemberOut,
  type MyOrganization,
  type Role,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, settle, status, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG_ID = "0a000000-0000-4000-8000-00000000000a";
const PASSWORD = "correct horse battery staple";
const member = (id: string, email: string, role: Role): MemberOut => ({
  user_id: id,
  email,
  role,
  joined_at: "2026-11-01T00:00:00Z",
});
const OLGA = member("00000000-0000-4000-8000-0000000000a1", "olga@example.com", "owner");
const ADAM = member("00000000-0000-4000-8000-0000000000a2", "adam@example.com", "admin");
const MIA = member("00000000-0000-4000-8000-0000000000a3", "mia@example.com", "member");
const ME = (role: Role) => member(USER_A.id, USER_A.email, role);

type Answer = () => Response | Promise<Response>;

/** A list of answers (the last repeats); records request bodies and paths. */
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

const noContent = () => new HttpResponse(null, { status: 204 });
const reauthRequired = status(403, "reauthentication_required");

/** The members page of ORG_ID for a user with `role`; every endpoint answers from its list. */
function setup({
  role,
  orgRoles = [role],
  members = [[OLGA, ADAM, MIA, ME(role)]],
  patch = [noContent],
  remove = [noContent],
  leave = [noContent],
  sessions = [[ORG_ID]],
}: {
  role: Role;
  orgRoles?: (Role | 404)[];
  members?: MemberOut[][];
  patch?: Answer[];
  remove?: Answer[];
  leave?: Answer[];
  sessions?: string[][];
}) {
  const org = answers(
    orgRoles.map((r) =>
      r === 404
        ? status(404, "not_found")
        : () => HttpResponse.json<MyOrganization>({ id: ORG_ID, name: "Acme", role: r }),
    ),
  );
  const list = answers(members.map((m) => () => HttpResponse.json<MemberOut[]>(m)));
  const session = answers(
    sessions.map(
      (orgs) => () =>
        HttpResponse.json<SessionOut>({
          ...sessionOf(USER_A, "tok-a"),
          organizations: orgs.map((id) => ({ id, name: "Acme", role })),
        }),
    ),
  );
  const changes = answers(patch);
  const removals = answers(remove);
  const leaves = answers(leave);
  const reauth = answers([noContent]);
  server.use(
    http.get("/api/auth/session", ({ request }) => session.next(request)),
    http.get(`/api/orgs/${ORG_ID}`, ({ request }) => org.next(request)),
    http.get(`/api/orgs/${ORG_ID}/members`, ({ request }) => list.next(request)),
    http.get(`/api/orgs/${ORG_ID}/invitations`, () => HttpResponse.json([])),
    http.patch(`/api/orgs/${ORG_ID}/members/:userId`, ({ request }) => changes.next(request)),
    http.delete(`/api/orgs/${ORG_ID}/members/:userId`, ({ request }) => removals.next(request)),
    http.post(`/api/orgs/${ORG_ID}/leave`, ({ request }) => leaves.next(request)),
    http.post(getReauthenticateUrl(), ({ request }) => reauth.next(request)),
  );
  const rendered = renderRoutes(`/orgs/${ORG_ID}/members`, routes);
  return { ...rendered, org, list, session, changes, removals, leaves, reauth };
}

const actionsFor = (email: string) =>
  screen.queryByRole("button", { name: `Actions for ${email}` });

async function openActions(email: string) {
  const trigger = await screen.findByRole("button", { name: `Actions for ${email}` });
  await userEvent.click(trigger);
  return screen.getByRole("menu");
}

async function confirmPassword() {
  const dialog = await screen.findByRole("dialog", { name: "Confirm your password" });
  await userEvent.type(within(dialog).getByLabelText("Password"), PASSWORD);
  await userEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
}

async function loaded() {
  expect(await screen.findByText(MIA.email)).toBeInTheDocument();
}

describe("what each role is offered (Р-2b-13)", () => {
  test.each<[Role, string[]]>([
    ["owner", [OLGA.email, ADAM.email, MIA.email]],
    ["admin", [ADAM.email, MIA.email]],
    ["member", []],
  ])("%s: actions on %j, never on their own row", async (role, withActions) => {
    setup({ role });
    await loaded();
    for (const email of [OLGA.email, ADAM.email, MIA.email, USER_A.email]) {
      expect(actionsFor(email) !== null).toBe(withActions.includes(email));
    }
    expect(screen.getByText("(you)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Leave organization…" })).toBeInTheDocument();
    // Below md the role and the date sit under each e-mail (mobile design 3e).
    expect(
      screen.getAllByText((text) => /^(Owner|Admin|Member) · Joined \S/.test(text)),
    ).toHaveLength(4);
  });

  test("an admin is offered no role above their own", async () => {
    setup({ role: "admin" });
    await loaded();
    const menu = await openActions(MIA.email);
    expect(within(menu).getAllByRole("menuitemradio")).toHaveLength(2);
    expect(within(menu).getByRole("menuitemradio", { name: "Admin" })).toBeInTheDocument();
    expect(within(menu).queryByRole("menuitemradio", { name: "Owner" })).toBeNull();
    expect(within(menu).getByRole("menuitemradio", { name: "Member" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });
});

describe("changing a role", () => {
  test("PATCH with the new role, then the list and the session are asked again", async () => {
    const { changes, list, session } = setup({ role: "owner" });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Admin" }));

    await waitFor(() => {
      expect(list.calls).toHaveLength(2);
    });
    expect(changes.calls).toEqual([
      {
        path: `/api/orgs/${ORG_ID}/members/${MIA.user_id}`,
        body: JSON.stringify({ role: "admin" }),
      },
    ]);
    await waitFor(() => {
      expect(session.calls.length).toBeGreaterThanOrEqual(2);
    });
  });

  test("demoted meanwhile (I2): forbidden, a text, the buttons follow the fresh role", async () => {
    const { changes, org } = setup({
      role: "admin",
      orgRoles: ["admin", "member"],
      patch: [status(403, "forbidden")],
    });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Admin" }));

    expect(await screen.findByText(MESSAGES.forbidden)).toBeInTheDocument();
    await waitFor(() => {
      expect(actionsFor(MIA.email)).toBeNull();
    });
    expect(actionsFor(ADAM.email)).toBeNull();
    expect(org.calls.length).toBeGreaterThanOrEqual(2);
    expect(changes.calls).toHaveLength(1);
  });

  test("the target became an owner meanwhile (M2): a text, no actions on that row", async () => {
    const adamOwner = { ...ADAM, role: "owner" as const };
    const { changes } = setup({
      role: "admin",
      members: [
        [OLGA, ADAM, MIA, ME("admin")],
        [OLGA, adamOwner, MIA, ME("admin")],
      ],
      patch: [status(403, "forbidden")],
    });
    await loaded();
    const menu = await openActions(ADAM.email);
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Member" }));

    expect(await screen.findByText(MESSAGES.forbidden)).toBeInTheDocument();
    await waitFor(() => {
      expect(actionsFor(ADAM.email)).toBeNull();
    });
    expect(actionsFor(MIA.email)).not.toBeNull();
    expect(changes.calls).toHaveLength(1);
  });

  test("404 because I was removed (M3): the guard shows not found", async () => {
    setup({ role: "owner", orgRoles: ["owner", 404], patch: [status(404, "not_found")] });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Admin" }));
    expect(await screen.findByText(MESSAGES.organization_not_found)).toBeInTheDocument();
  });

  test("404 because the target is gone (M3): a text, the row disappears", async () => {
    setup({
      role: "owner",
      members: [
        [OLGA, ADAM, MIA, ME("owner")],
        [OLGA, ADAM, ME("owner")],
      ],
      patch: [status(404, "not_found")],
    });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Admin" }));
    expect(await screen.findByText(MESSAGES.not_found)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText(MIA.email)).toBeNull();
    });
  });
});

describe("removing a member", () => {
  async function askToRemove(email: string) {
    const menu = await openActions(email);
    await userEvent.click(
      within(menu).getByRole("menuitem", { name: "Remove from organization…" }),
    );
    return screen.findByRole("alertdialog", { name: `Remove ${email}?` });
  }

  test("confirmed: DELETE, the dialog closes, focus on the heading, the list asked again", async () => {
    const { removals, list } = setup({ role: "owner" });
    await loaded();
    const dialog = await askToRemove(MIA.email);
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove member" }));

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(removals.calls.map((c) => c.path)).toEqual([
      `/api/orgs/${ORG_ID}/members/${MIA.user_id}`,
    ]);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Members" })).toHaveFocus();
    });
    expect(list.calls.length).toBeGreaterThanOrEqual(2);
  });

  test("last_owner: the text in the dialog, which stays open", async () => {
    setup({ role: "owner", remove: [status(409, "last_owner")] });
    await loaded();
    const dialog = await askToRemove(OLGA.email);
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove member" }));
    expect(await within(dialog).findByText(MESSAGES.last_owner)).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });
});

describe("leaving the organization", () => {
  test("left: '/' with the fresh session, nothing of the organization cached", async () => {
    const { leaves, address, queryClient } = setup({ role: "member", sessions: [[ORG_ID], []] });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Leave organization…" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Leave Acme?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Leave organization" }));

    expect(
      await screen.findByRole("heading", { name: "No organizations yet" }),
    ).toBeInTheDocument();
    expect(address()).toBe("/");
    expect(leaves.calls).toHaveLength(1);
    await settle();
    const orgData = queryClient
      .getQueryCache()
      .getAll()
      .filter((q) => String(q.queryKey[0]).startsWith(`/api/orgs/${ORG_ID}`))
      .map((q) => q.state.data)
      .filter((data) => data !== undefined);
    expect(orgData).toEqual([]);
  });

  test("the last owner cannot leave: the text in the dialog", async () => {
    const { address } = setup({ role: "owner", leave: [status(409, "last_owner")] });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Leave organization…" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Leave Acme?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Leave organization" }));
    expect(await within(dialog).findByText(MESSAGES.last_owner)).toBeInTheDocument();
    expect(address()).toBe(`/orgs/${ORG_ID}/members`);
  });
});

describe("the password is asked again and the request repeated (M5)", () => {
  test("PATCH: the same body twice, one re-authentication, one network request for the list", async () => {
    const { changes, reauth, list } = setup({ role: "owner", patch: [reauthRequired, noContent] });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Admin" }));
    await confirmPassword();

    await waitFor(() => {
      expect(changes.calls).toHaveLength(2);
    });
    const body = JSON.stringify({ role: "admin" });
    expect(changes.calls.map((c) => c.body)).toEqual([body, body]);
    expect(reauth.calls).toHaveLength(1);
    await waitFor(() => {
      expect(list.calls).toHaveLength(2);
    });
    await settle();
    // One more network request for the list, not "one success callback": invalidating the same
    // key twice reaches the network once, so a doubled callback is an equivalent mutant here
    // (journal 2026-11-17-pr2b2b-members).
    expect(list.calls).toHaveLength(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("DELETE from the confirmation: repeated once, both dialogs close", async () => {
    const { removals, reauth } = setup({ role: "owner", remove: [reauthRequired, noContent] });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(
      within(menu).getByRole("menuitem", { name: "Remove from organization…" }),
    );
    const confirm = await screen.findByRole("alertdialog");
    await userEvent.click(within(confirm).getByRole("button", { name: "Remove member" }));
    await confirmPassword();

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(removals.calls).toHaveLength(2);
    expect(removals.calls[0]?.path).toBe(removals.calls[1]?.path);
    expect(reauth.calls).toHaveLength(1);
  });

  test("Cancel in the password dialog: the confirmation stays, focused, with the text", async () => {
    const { removals } = setup({ role: "owner", remove: [reauthRequired, noContent] });
    await loaded();
    const menu = await openActions(MIA.email);
    await userEvent.click(
      within(menu).getByRole("menuitem", { name: "Remove from organization…" }),
    );
    const confirm = await screen.findByRole("alertdialog");
    const button = within(confirm).getByRole("button", { name: "Remove member" });
    await userEvent.click(button);
    const reauthDialog = await screen.findByRole("dialog", { name: "Confirm your password" });

    // Escape closes only the top dialog (fact check 2, 2b).
    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(reauthDialog).not.toBeInTheDocument();
    });
    expect(
      await within(confirm).findByText(MESSAGES.reauthentication_cancelled),
    ).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBe(confirm);
    // The busy button kept focus, so it gets it back (2c).
    await waitFor(() => {
      expect(button).toHaveFocus();
    });
    expect(removals.calls).toHaveLength(1);
  });

  test.each([
    ["forbidden (demoted while the dialog was open)", status(403, "forbidden"), MESSAGES.forbidden],
    ["404 (the member left meanwhile)", status(404, "not_found"), MESSAGES.not_found],
  ])(
    "PATCH answers %s after the password: the text, the data asked again",
    async (_n, second, text) => {
      const { changes, org } = setup({ role: "owner", patch: [reauthRequired, second] });
      await loaded();
      const menu = await openActions(MIA.email);
      await userEvent.click(within(menu).getByRole("menuitemradio", { name: "Admin" }));
      await confirmPassword();

      expect(await screen.findByText(text)).toBeInTheDocument();
      expect(changes.calls).toHaveLength(2);
      await waitFor(() => {
        expect(org.calls.length).toBeGreaterThanOrEqual(2);
      });
    },
  );
});

describe("the row menu while its change is on its way (busy trigger)", () => {
  /** Owner page; Mia's PATCH waits until released. */
  async function changeOnItsWay() {
    let release: () => void = () => undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const rendered = setup({
      role: "owner",
      patch: [
        async () => {
          await pending;
          return new HttpResponse(null, { status: 204 });
        },
      ],
    });
    await loaded();
    const user = userEvent.setup();
    const trigger = await screen.findByRole("button", { name: `Actions for ${MIA.email}` });
    await user.click(trigger);
    await user.click(screen.getByRole("menuitemradio", { name: "Admin" }));
    await waitFor(() => {
      expect(trigger).toHaveAttribute("aria-busy", "true");
    });
    return { ...rendered, user, trigger, release };
  }

  test("pointerdown and the opening keys do not open it; one PATCH", async () => {
    const { user, trigger, changes, release } = await changeOnItsWay();

    // The real Radix open path is pointerdown, not click.
    await user.pointer({ keys: "[MouseLeft>]", target: trigger });
    await user.pointer({ keys: "[/MouseLeft]", target: trigger });
    expect(screen.queryByRole("menu")).toBeNull();
    trigger.focus();
    for (const key of ["{Enter}", " ", "{ArrowDown}", "{ArrowUp}"]) {
      await user.keyboard(key);
      expect(screen.queryByRole("menu")).toBeNull();
    }
    expect(changes.calls).toHaveLength(1);

    release();
    await waitFor(() => {
      expect(trigger).not.toHaveAttribute("aria-busy");
    });
    await user.pointer({ keys: "[MouseLeft>]", target: trigger });
    expect(await screen.findByRole("menu")).toBeInTheDocument();
  });

  test("Tab still moves focus away from the busy trigger", async () => {
    const { user, trigger, release } = await changeOnItsWay();
    trigger.focus();
    // Mia's row is the last focusable control, so go back: Shift+Tab must reach Adam's menu.
    await user.tab({ shift: true });
    expect(screen.getByRole("button", { name: `Actions for ${ADAM.email}` })).toHaveFocus();
    await user.tab();
    expect(trigger).toHaveFocus();
    release();
  });
});

describe("one member change at a time (security review LOW-1)", () => {
  test("while Adam's change is on its way no other row's menu opens; its refusal is shown and reloads", async () => {
    let release: () => void = () => undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { changes, org } = setup({
      role: "owner",
      orgRoles: ["owner", "admin"],
      patch: [
        async () => {
          await pending;
          return status(403, "forbidden")();
        },
      ],
    });
    await loaded();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: `Actions for ${ADAM.email}` }));
    await user.click(screen.getByRole("menuitemradio", { name: "Member" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: `Actions for ${ADAM.email}` })).toHaveAttribute(
        "aria-busy",
        "true",
      );
    });

    await waitFor(() => {
      expect(screen.queryByRole("menu")).toBeNull();
      expect(document.body.style.pointerEvents).not.toBe("none");
    });
    // Mia's menu: neither the pointer nor the keys open it while Adam's PATCH is pending.
    const mia = screen.getByRole("button", { name: `Actions for ${MIA.email}` });
    expect(mia).not.toHaveAttribute("aria-busy");
    await user.pointer({ keys: "[MouseLeft>]", target: mia });
    expect(screen.queryByRole("menu")).toBeNull();
    await user.pointer({ keys: "[/MouseLeft]", target: mia });
    mia.focus();
    for (const key of ["{Enter}", " ", "{ArrowDown}", "{ArrowUp}"]) {
      await user.keyboard(key);
      expect(screen.queryByRole("menu")).toBeNull();
    }
    expect(changes.calls).toHaveLength(1);

    const orgCallsBefore = org.calls.length;
    release();
    expect(await screen.findByText(MESSAGES.forbidden)).toBeInTheDocument();
    await waitFor(() => {
      expect(org.calls.length).toBeGreaterThan(orgCallsBefore);
    });
    expect(changes.calls).toHaveLength(1);
  });
});

describe("a confirmation stays open while its request is on its way (security review INFO-1)", () => {
  function heldAnswer(answer: () => Response) {
    let release: () => void = () => undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    return {
      release: () => {
        release();
      },
      answer: async () => {
        await pending;
        return answer();
      },
    };
  }

  /** Escape and Cancel are ignored while busy; Cancel says so. */
  async function tryToClose(dialog: HTMLElement, user: ReturnType<typeof userEvent.setup>) {
    const cancel = within(dialog).getByRole("button", { name: "Cancel" });
    expect(cancel).toHaveAttribute("aria-disabled", "true");
    await user.keyboard("{Escape}");
    await user.click(cancel);
    expect(dialog).toBeInTheDocument();
  }

  test("remove: Escape and Cancel do not close it; the refusal is shown in it", async () => {
    const held = heldAnswer(status(403, "forbidden"));
    setup({ role: "owner", orgRoles: ["owner", "owner"], remove: [held.answer] });
    await loaded();
    const user = userEvent.setup();
    const menu = await openActions(MIA.email);
    await user.click(within(menu).getByRole("menuitem", { name: "Remove from organization…" }));
    const dialog = await screen.findByRole("alertdialog", { name: `Remove ${MIA.email}?` });
    await user.click(within(dialog).getByRole("button", { name: "Remove member" }));
    await waitFor(() => {
      expect(within(dialog).getByRole("button", { name: "Remove member" })).toHaveAttribute(
        "aria-busy",
        "true",
      );
    });

    await tryToClose(dialog, user);
    held.release();
    expect(await within(dialog).findByText(MESSAGES.forbidden)).toBeInTheDocument();
  });

  test("leave: Escape and Cancel do not close it; the refusal is shown in it", async () => {
    const held = heldAnswer(status(409, "last_owner"));
    setup({ role: "owner", leave: [held.answer] });
    await loaded();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Leave organization…" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Leave Acme?" });
    await user.click(within(dialog).getByRole("button", { name: "Leave organization" }));
    await waitFor(() => {
      expect(within(dialog).getByRole("button", { name: "Leave organization" })).toHaveAttribute(
        "aria-busy",
        "true",
      );
    });

    await tryToClose(dialog, user);
    held.release();
    expect(await within(dialog).findByText(MESSAGES.last_owner)).toBeInTheDocument();
  });
});
