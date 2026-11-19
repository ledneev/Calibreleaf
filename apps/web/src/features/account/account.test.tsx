import { type Query } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getChangePasswordUrl,
  getGetLimitsUrl,
  getListSessionsUrl,
  getReauthenticateUrl,
  getRevokeOtherSessionsUrl,
  type SessionInfo,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { ACCOUNT_MESSAGES, MESSAGES, WEAK_PASSWORD_MESSAGES } from "@/shared/api/errors";
import {
  cacheEntries,
  cacheMentionsUserA,
  LIMITS,
  ok,
  renderRoutes,
  sessionEndpoint,
  settle,
  status,
  unauthenticated,
  USER_A,
} from "@/test/harness";
import { server } from "@/test/msw-server";

const NEW_PASSWORD = "Corr3ct-horse-battery-staple";
const REPEATED_TYPO = "Corr3ct-horse-battery-stapel";
const session = (id: string, rest: Partial<SessionInfo> = {}): SessionInfo => ({
  id,
  created_at: "2026-11-17T08:00:00Z",
  last_seen_at: "2026-11-17T09:00:00Z",
  user_agent: "Firefox on Linux",
  ip: "192.0.2.1",
  current: false,
  ...rest,
});
const HERE = session("5e550000-0000-4000-8000-000000000001", { current: true, user_agent: "Here" });
const PHONE = session("5e550000-0000-4000-8000-000000000002", { user_agent: "Phone" });
const LAPTOP = session("5e550000-0000-4000-8000-000000000003", { user_agent: "Laptop" });

type Answer = () => Response | Promise<Response>;

/** Answers from a list (the last repeats); records each request's path, body and CSRF header. */
function answers(list: Answer[]) {
  const calls: { path: string; body: string; csrf: string | null }[] = [];
  const next = async (request: Request) => {
    calls.push({
      path: new URL(request.url).pathname,
      body: await request.text(),
      csrf: request.headers.get("X-CSRF-Token"),
    });
    const answer = list[Math.min(calls.length - 1, list.length - 1)];
    if (!answer) throw new Error("needs an answer");
    return answer();
  };
  return { calls, next };
}

function held() {
  let release: () => void = () => undefined;
  const until = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { until, release };
}

const noContent = () => new HttpResponse(null, { status: 204 });

/** Every request as "METHOD url". */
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
  sessions = [[HERE, PHONE, LAPTOP]],
  password = [noContent],
  revoke = [noContent],
  revokeOthers = [noContent],
  session = [ok(USER_A, "tok-a")],
}: {
  sessions?: SessionInfo[][];
  password?: Answer[];
  revoke?: Answer[];
  revokeOthers?: Answer[];
  session?: (() => Response)[];
} = {}) {
  const list = answers(sessions.map((rows) => () => HttpResponse.json(rows)));
  const changes = answers(password);
  const revokes = answers(revoke);
  const revokesOthers = answers(revokeOthers);
  const reauth = answers([noContent]);
  const sessionCalls = sessionEndpoint(session);
  server.use(
    http.get(getGetLimitsUrl(), () => HttpResponse.json(LIMITS)),
    http.get(getListSessionsUrl(), ({ request }) => list.next(request)),
    http.post(getChangePasswordUrl(), ({ request }) => changes.next(request)),
    http.delete("/api/auth/sessions/:id", ({ request }) => revokes.next(request)),
    http.delete(getRevokeOtherSessionsUrl(), ({ request }) => revokesOthers.next(request)),
    http.post(getReauthenticateUrl(), ({ request }) => reauth.next(request)),
  );
  const rendered = renderRoutes("/account", routes);
  return { ...rendered, list, changes, revokes, revokesOthers, reauth, sessionCalls };
}

const newField = () => screen.getByLabelText<HTMLInputElement>("New password");
const repeatField = () => screen.getByLabelText<HTMLInputElement>("Repeat new password");

async function typePasswords(first: string, second = first, user = userEvent.setup()) {
  await screen.findByRole("heading", { name: "Password" });
  // Pasted: typing hundreds of characters key by key is slow and tests nothing more.
  await user.click(newField());
  await user.paste(first);
  await user.click(repeatField());
  await user.paste(second);
  return user;
}

const submitButton = () => screen.getByRole("button", { name: "Change password" });

describe("changing the password", () => {
  test("the fields: new-password autocomplete, the policy hint, two fields", async () => {
    setup();
    expect(await screen.findByLabelText("New password")).toHaveAttribute(
      "autocomplete",
      "new-password",
    );
    expect(repeatField()).toHaveAttribute("autocomplete", "new-password");
    expect(newField()).toHaveAttribute("type", "password");
    expect(repeatField()).toHaveAttribute("type", "password");
    expect(
      await screen.findByText("Use 12 to 128 characters. Very common passwords are not accepted."),
    ).toBeInTheDocument();
  });

  test("success: one body, both fields empty, the sessions asked again, no password anywhere", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((name) =>
      vi.spyOn(console, name),
    );
    try {
      const { changes, list, queryClient } = setup();
      const user = await typePasswords(NEW_PASSWORD);
      await user.click(submitButton());

      expect(await screen.findByText(ACCOUNT_MESSAGES.password_changed)).toBeInTheDocument();
      expect(changes.calls.map((c) => c.body)).toEqual([
        JSON.stringify({ new_password: NEW_PASSWORD }),
      ]);
      expect(newField().value).toBe("");
      expect(repeatField().value).toBe("");
      await waitFor(() => {
        expect(list.calls.length).toBe(2);
      });
      // Settled, the page still mounted: the mutation was reset, nothing of it stays.
      await settle();
      expect(queryClient.getMutationCache().getAll()).toEqual([]);
      expect(cacheEntries(queryClient).filter((e) => e.includes(NEW_PASSWORD))).toEqual([]);
      expect(requests.filter((r) => r.includes(NEW_PASSWORD))).toEqual([]);
      expect(document.body.innerHTML).not.toContain(NEW_PASSWORD);
      for (const spy of spies) expect(JSON.stringify(spy.mock.calls)).not.toContain(NEW_PASSWORD);
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  test("an error: its text, both fields empty, no password in the caches or console", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((name) =>
      vi.spyOn(console, name),
    );
    try {
      const { queryClient } = setup({
        password: [
          () =>
            HttpResponse.json(
              { error: { code: "weak_password", reason: "too_common" } },
              { status: 422 },
            ),
        ],
      });
      const user = await typePasswords(NEW_PASSWORD);
      await user.click(submitButton());

      expect(await screen.findByText(WEAK_PASSWORD_MESSAGES.too_common)).toBeInTheDocument();
      expect(newField().value).toBe("");
      expect(repeatField().value).toBe("");
      await settle();
      expect(queryClient.getMutationCache().getAll()).toEqual([]);
      expect(cacheEntries(queryClient).filter((e) => e.includes(NEW_PASSWORD))).toEqual([]);
      expect(requests.filter((r) => r.includes(NEW_PASSWORD))).toEqual([]);
      for (const spy of spies) expect(JSON.stringify(spy.mock.calls)).not.toContain(NEW_PASSWORD);
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  test.each(Object.entries(WEAK_PASSWORD_MESSAGES))(
    "weak_password %s: its own text",
    async (reason, text) => {
      setup({
        password: [
          () => HttpResponse.json({ error: { code: "weak_password", reason } }, { status: 422 }),
        ],
      });
      const user = await typePasswords(NEW_PASSWORD);
      await user.click(submitButton());
      expect(await screen.findByText(text)).toBeInTheDocument();
    },
  );

  test("the repeat differs (exactly, no trimming): a text, no request", async () => {
    const { changes } = setup();
    const user = await typePasswords(NEW_PASSWORD, REPEATED_TYPO);
    await user.click(submitButton());
    expect(await screen.findByText(ACCOUNT_MESSAGES.passwords_differ)).toBeInTheDocument();

    await user.clear(repeatField());
    await user.type(repeatField(), `${NEW_PASSWORD} `);
    await user.click(submitButton());
    await settle();
    expect(screen.getByText(ACCOUNT_MESSAGES.passwords_differ)).toBeInTheDocument();
    expect(changes.calls).toHaveLength(0);
  });

  test("a mismatch: the fields keep their values, the text is tied to the repeat field, focus goes there", async () => {
    const { changes } = setup();
    const user = await typePasswords(NEW_PASSWORD, REPEATED_TYPO);
    await user.click(submitButton());

    const text = await screen.findByText(ACCOUNT_MESSAGES.passwords_differ);
    expect(text).toHaveAttribute("role", "alert");
    expect(repeatField()).toHaveAttribute("aria-invalid", "true");
    expect(repeatField()).toHaveAccessibleDescription(ACCOUNT_MESSAGES.passwords_differ);
    expect(repeatField()).toHaveFocus();
    expect(newField().value).toBe(NEW_PASSWORD);
    expect(repeatField().value).toBe(REPEATED_TYPO);
    expect(changes.calls).toHaveLength(0);
  });

  test.each([
    [
      "11 code points, 22 UTF-16 units: too short",
      "😀".repeat(11),
      WEAK_PASSWORD_MESSAGES.too_short,
    ],
    ["129 code points: too long", "😀".repeat(129), WEAK_PASSWORD_MESSAGES.too_long],
  ])("%s, no request", async (_name, value, text) => {
    const { changes } = setup();
    await screen.findByText(/Use 12 to 128 characters/);
    const user = await typePasswords(value);
    await user.click(submitButton());
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(changes.calls).toHaveLength(0);
  });

  test.each([
    ["12 code points (24 UTF-16 units)", "😀".repeat(12)],
    ["128 code points (256 UTF-16 units)", "😀".repeat(128)],
  ])("%s is sent", async (_name, value) => {
    const { changes } = setup();
    await screen.findByText(/Use 12 to 128 characters/);
    const user = await typePasswords(value);
    await user.click(submitButton());
    await waitFor(() => {
      expect(changes.calls).toHaveLength(1);
    });
  });

  test("a double click and Enter while the answer is held: one request", async () => {
    const answer = held();
    const { changes } = setup({
      password: [
        async () => {
          await answer.until;
          return noContent();
        },
      ],
    });
    const user = await typePasswords(NEW_PASSWORD);
    await user.dblClick(submitButton());
    await user.type(repeatField(), "{Enter}");
    await settle();
    expect(changes.calls).toHaveLength(1);
    answer.release();
    expect(await screen.findByText(ACCOUNT_MESSAGES.password_changed)).toBeInTheDocument();
    expect(changes.calls).toHaveLength(1);
  });

  test("hashing_busy: says when to retry, no retry by itself, the form usable", async () => {
    const { changes } = setup({
      password: [
        () =>
          HttpResponse.json(
            { error: { code: "hashing_busy" } },
            { status: 503, headers: { "Retry-After": "3" } },
          ),
        noContent,
      ],
    });
    const user = await typePasswords(NEW_PASSWORD);
    await user.click(submitButton());
    expect(
      await screen.findByText("The server is busy. Try again in a few seconds."),
    ).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(changes.calls).toHaveLength(1);
    expect(submitButton()).not.toHaveAttribute("aria-busy");

    await typePasswords(NEW_PASSWORD, NEW_PASSWORD, user);
    await user.click(submitButton());
    expect(await screen.findByText(ACCOUNT_MESSAGES.password_changed)).toBeInTheDocument();
    expect(changes.calls).toHaveLength(2);
  });

  test("after the password dialog: the same body again, one re-authentication", async () => {
    const { changes, reauth } = setup({
      password: [status(403, "reauthentication_required"), noContent],
    });
    const user = await typePasswords(NEW_PASSWORD);
    await user.click(submitButton());
    const dialog = await screen.findByRole("dialog", { name: "Confirm your password" });
    await user.type(within(dialog).getByLabelText("Password"), "the old password, typed");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText(ACCOUNT_MESSAGES.password_changed)).toBeInTheDocument();
    expect(changes.calls.map((c) => c.body)).toEqual([
      JSON.stringify({ new_password: NEW_PASSWORD }),
      JSON.stringify({ new_password: NEW_PASSWORD }),
    ]);
    expect(reauth.calls).toHaveLength(1);
  });

  test("Cancel in the password dialog: a text, the fields empty, the form usable", async () => {
    const { changes } = setup({ password: [status(403, "reauthentication_required")] });
    const user = await typePasswords(NEW_PASSWORD);
    await user.click(submitButton());
    const dialog = await screen.findByRole("dialog", { name: "Confirm your password" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(await screen.findByText(MESSAGES.reauthentication_cancelled)).toBeInTheDocument();
    expect(submitButton()).not.toHaveAttribute("aria-busy");
    expect(newField().value).toBe("");
    expect(repeatField().value).toBe("");
    expect(changes.calls).toHaveLength(1);
  });

  test("the CSRF token stays: the next write after a change sends the same one", async () => {
    const { changes, revokes } = setup();
    const user = await typePasswords(NEW_PASSWORD);
    await user.click(submitButton());
    await screen.findByText(ACCOUNT_MESSAGES.password_changed);

    await user.click(screen.getByRole("button", { name: "Sign out the session on Phone" }));
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Sign out session" }));
    await waitFor(() => {
      expect(revokes.calls).toHaveLength(1);
    });
    expect(changes.calls[0]?.csrf).toBe("tok-a");
    expect(revokes.calls[0]?.csrf).toBe("tok-a");
  });
});

describe("the sessions list", () => {
  test("this device is marked; the others are not", async () => {
    setup();
    const here = (await screen.findByText("Here")).closest("tr");
    expect(here).not.toBeNull();
    expect(within(here as HTMLElement).getByText("This device")).toBeInTheDocument();
    const phone = screen.getByText("Phone").closest("tr");
    expect(within(phone as HTMLElement).queryByText("This device")).toBeNull();
  });

  test("device and address are text, never markup; a long device name is cut to one line", async () => {
    const markup = "<img src=x onerror=alert(1)>";
    const long = `Mozilla/5.0 ${"X".repeat(2000)}`;
    setup({
      sessions: [
        [
          HERE,
          session(PHONE.id, { user_agent: markup, ip: "<b>ip</b>" }),
          session(LAPTOP.id, { user_agent: long }),
        ],
      ],
    });
    expect(await screen.findByText(markup)).toBeInTheDocument();
    expect(screen.getByText("<b>ip</b>")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Sessions" });
    expect(table.querySelector("img")).toBeNull();
    expect(table.querySelector("b")).toBeNull();

    const device = screen.getByText(long);
    expect(device).toHaveClass("truncate", "min-w-0");
    expect(device).toHaveAttribute("title", long);
    // The long name cannot widen the table: fixed column widths from md, below md the cell
    // takes the room the button leaves and no more.
    expect(table).toHaveClass("md:table-fixed");
    expect(device.closest("td")).toHaveClass("max-md:w-full", "max-md:max-w-0");
  });

  test("loading, then an error with Try again, then the list", async () => {
    let calls = 0;
    sessionEndpoint([ok(USER_A, "tok-a")]);
    server.use(
      http.get(getGetLimitsUrl(), () => HttpResponse.json(LIMITS)),
      http.get(getListSessionsUrl(), () => {
        calls += 1;
        return calls === 1 ? status(404, "not_found")() : HttpResponse.json([HERE]);
      }),
    );
    renderRoutes("/account", routes);
    expect(await screen.findByText(MESSAGES.not_found)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("This device")).toBeInTheDocument();
  });

  test("another session: through a confirmation, DELETE with its id, the list asked again", async () => {
    const { revokes, list } = setup({
      sessions: [
        [HERE, PHONE, LAPTOP],
        [HERE, LAPTOP],
      ],
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out the session on Phone" }));
    // Below md the address and the dates sit under each device (mobile design 3e).
    expect(
      screen.getAllByText((text) => / · Signed in .+ · Last active .+$/.test(text)),
    ).toHaveLength(3);
    const confirm = await screen.findByRole("alertdialog", { name: "Sign out this session?" });
    expect(revokes.calls).toHaveLength(0);
    await user.click(within(confirm).getByRole("button", { name: "Sign out session" }));

    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(revokes.calls.map((c) => c.path)).toEqual([`/api/auth/sessions/${PHONE.id}`]);
    await waitFor(() => {
      expect(screen.queryByText("Phone")).toBeNull();
    });
    expect(list.calls).toHaveLength(2);
  });

  test("busy while on its way: a second click sends nothing", async () => {
    const answer = held();
    const { revokes } = setup({
      revoke: [
        async () => {
          await answer.until;
          return noContent();
        },
      ],
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out the session on Phone" }));
    const confirm = await screen.findByRole("alertdialog");
    const button = within(confirm).getByRole("button", { name: "Sign out session" });
    await user.dblClick(button);
    expect(button).toHaveAttribute("aria-busy", "true");
    // It stays open while busy (shared closeUnlessBusy), and Cancel says so.
    const cancel = within(confirm).getByRole("button", { name: "Cancel" });
    expect(cancel).toHaveAttribute("aria-disabled", "true");
    await user.keyboard("{Escape}");
    await user.click(cancel);
    expect(confirm).toBeInTheDocument();
    await settle();
    expect(revokes.calls).toHaveLength(1);
    answer.release();
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
  });

  test("already ended (not_found): the text in the confirmation, the list asked again", async () => {
    const { list } = setup({
      revoke: [status(404, "not_found")],
      sessions: [[HERE, PHONE], [HERE]],
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out the session on Phone" }));
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Sign out session" }));
    expect(
      await within(confirm).findByText(ACCOUNT_MESSAGES.session_not_found),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(list.calls).toHaveLength(2);
    });
  });

  test("all others: through a confirmation, DELETE /sessions, the list asked again", async () => {
    const { revokesOthers, list } = setup({ sessions: [[HERE, PHONE, LAPTOP], [HERE]] });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out all other sessions…" }));
    const confirm = await screen.findByRole("alertdialog", {
      name: "Sign out all other sessions?",
    });
    expect(revokesOthers.calls).toHaveLength(0);
    await user.click(within(confirm).getByRole("button", { name: "Sign out other sessions" }));

    await waitFor(() => {
      expect(screen.queryByText("Phone")).toBeNull();
    });
    expect(revokesOthers.calls.map((c) => c.path)).toEqual(["/api/auth/sessions"]);
    expect(list.calls).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Sign out all other sessions…" })).toBeNull();
  });

  test("all others refused (csrf_invalid): the text, the list asked again", async () => {
    const { list } = setup({ revokeOthers: [status(403, "csrf_invalid")] });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out all other sessions…" }));
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Sign out other sessions" }));
    expect(await within(confirm).findByText(MESSAGES.csrf_invalid)).toBeInTheDocument();
    await waitFor(() => {
      expect(list.calls).toHaveLength(2);
    });
  });
});

describe("ending this device's own session (Р-2b-11)", () => {
  test("sign-in without next or notice; the list asked once; no observed query removed; nothing left", async () => {
    const { revokes, list, sessionCalls, queryClient, address } = setup({
      session: [ok(USER_A, "tok-a"), unauthenticated],
    });
    const cache = queryClient.getQueryCache();
    const removed: { hash: string; observers: number }[] = [];
    const remove = cache.remove.bind(cache);
    const spy = vi.spyOn(cache, "remove").mockImplementation((query: Query) => {
      removed.push({ hash: query.queryHash, observers: query.getObserversCount() });
      remove(query);
    });
    try {
      const user = userEvent.setup();
      await user.click(await screen.findByRole("button", { name: "Sign out on this device" }));
      const confirm = await screen.findByRole("alertdialog", { name: "Sign out on this device?" });
      await user.click(within(confirm).getByRole("button", { name: "Sign out session" }));

      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
      await settle();
      expect(address()).toBe("/sign-in");
      expect(screen.queryByRole("status")).toBeNull();
      expect(revokes.calls.map((c) => c.path)).toEqual([`/api/auth/sessions/${HERE.id}`]);
      expect(list.calls).toHaveLength(1);
      expect(sessionCalls.calls()).toBe(2);
      expect(removed.filter((r) => r.observers > 0)).toEqual([]);
      expect(cacheMentionsUserA(queryClient)).toEqual([]);
    } finally {
      spy.mockRestore();
    }
  });

  test("a 401 (the session was already gone): no error in the dialog, sign-in with its own notice", async () => {
    setup({
      revoke: [unauthenticated],
      session: [ok(USER_A, "tok-a"), unauthenticated],
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out on this device" }));
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Sign out session" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    // The wrapper reported the end (a token was held): the guard leaves with its notice (F9).
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByText(MESSAGES.not_authenticated)).toBeInTheDocument();
  });
});
