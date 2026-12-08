import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  getGetOrganizationQueryKey,
  getListProviderKeysQueryKey,
  type MyOrganization,
  type ProviderKeyManagerView,
  type ProviderKeyMemberView,
  type Role,
} from "api-client";
import { http, HttpResponse } from "msw/http";
import { routes } from "@/router";
import { MESSAGES } from "@/shared/api/errors";
import { renderRoutes, sessionOf, USER_A } from "@/test/harness";
import { server } from "@/test/msw-server";

const ORG = "0a000000-0000-4000-8000-00000000000a";
const ORG_URL = "/api/orgs/" + ORG;
const KEY_URL = ORG_URL + "/provider-keys";
const CANARY = "synthetic-groq-byok-canary";
const MEMBER: ProviderKeyMemberView = {
  provider: "groq",
  status: "unverified",
  last_used_at: null,
};
const KEY: ProviderKeyManagerView = {
  ...MEMBER,
  id: "00000000-0000-4000-8000-0000000000b1",
  revision: 1,
  label: "Groq",
  last4: "nary",
};

function pause() {
  let release = () => {};
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { wait, release };
}

function setup(role: Role, initial: ProviderKeyManagerView[] | ProviderKeyMemberView[] = []) {
  let records = initial;
  const calls: unknown[] = [];
  const organization: MyOrganization = { id: ORG, name: "Acme", role };
  server.use(
    http.get("/api/auth/session", () =>
      HttpResponse.json({ ...sessionOf(USER_A, "session-token"), organizations: [organization] }),
    ),
    http.get(ORG_URL, () => HttpResponse.json(organization)),
    http.get(KEY_URL, () => HttpResponse.json(records)),
    http.post(KEY_URL, async ({ request }) => {
      calls.push(await request.json());
      records = [KEY];
      return HttpResponse.json(KEY, { status: 201 });
    }),
    http.put(KEY_URL + "/groq/:id", async ({ request }) => {
      calls.push({
        query: new URL(request.url).searchParams.get("expected_revision"),
        body: await request.json(),
      });
      const next = { ...KEY, revision: 2, status: "valid" as const };
      records = [next];
      return HttpResponse.json(next);
    }),
    http.delete(KEY_URL + "/groq/:id", ({ request }) => {
      calls.push(new URL(request.url).searchParams.get("expected_revision"));
      records = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return { ...renderRoutes("/orgs/" + ORG + "/provider-keys", routes), calls };
}

async function startSaving(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Add Groq key" }));
  const input = screen.getByLabelText("Groq API key");
  await user.type(input, CANARY);
  await user.click(screen.getByRole("button", { name: "Save key" }));
  return input;
}

it.each(["owner", "admin", "member"] as const)("shows only the %s view", async (role) => {
  setup(role, [KEY]);
  expect(await screen.findByRole("table", { name: "Provider keys" })).toBeVisible();
  expect(screen.getAllByText("Unverified").length).toBeGreaterThan(0);
  if (role === "member") {
    expect(screen.queryByText(/••••nary/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replace" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  } else {
    expect(screen.getByText(/••••nary/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Replace" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Remove" })).toBeVisible();
  }
});

it("adds, replaces and removes with revisions while leaving no secret in query or mutation state", async () => {
  const { calls, queryClient } = setup("owner");
  const user = userEvent.setup();
  const input = await startSaving(user);
  expect(input).toHaveValue("");
  await screen.findByText("Groq API key saved.");
  expect(calls).toEqual([{ provider: "groq", api_key: CANARY }]);
  expect(JSON.stringify(queryClient.getMutationCache().getAll())).not.toContain(CANARY);
  expect(
    JSON.stringify(queryClient.getQueriesData({ queryKey: getListProviderKeysQueryKey(ORG) })),
  ).not.toContain(CANARY);
  expect(window.location.href).not.toContain(CANARY);
  expect(JSON.stringify(localStorage) + JSON.stringify(sessionStorage)).not.toContain(CANARY);
  expect(document.body.innerHTML).not.toContain(CANARY);

  await user.click(screen.getByRole("button", { name: "Replace" }));
  const replacement = screen.getByLabelText("Groq API key");
  expect(replacement).toHaveFocus();
  expect(replacement).toHaveValue("");
  await user.type(replacement, "synthetic-replacement-value");
  await user.click(screen.getByRole("button", { name: "Save key" }));
  await screen.findByText("Groq API key saved.");
  expect(calls[1]).toEqual({ query: "1", body: { api_key: "synthetic-replacement-value" } });
  await user.click(screen.getByRole("button", { name: "Remove" }));
  const confirm = screen.getByRole("alertdialog", { name: "Remove Groq key?" });
  expect(within(confirm).getByRole("button", { name: "Cancel" })).toHaveFocus();
  await user.click(within(confirm).getByRole("button", { name: "Remove key" }));
  await screen.findByText("No provider keys have been added.");
  expect(calls[2]).toBe("2");
});

it("clears manager metadata when demoted in-place even with a late manager response", async () => {
  const { queryClient } = setup("admin", [KEY]);
  await screen.findByText(/••••nary/);
  const started = pause();
  const outgoing = pause();
  const incoming = pause();
  let requests = 0;
  server.use(
    http.get(KEY_URL, async () => {
      requests++;
      if (requests === 1) {
        started.release();
        await outgoing.wait;
        return HttpResponse.json([KEY]);
      }
      await incoming.wait;
      return HttpResponse.json([{ ...MEMBER, status: "invalid" }]);
    }),
  );
  void queryClient.invalidateQueries({ queryKey: getListProviderKeysQueryKey(ORG) });
  await started.wait;
  act(() => {
    queryClient.setQueryData(getGetOrganizationQueryKey(ORG), {
      id: ORG,
      name: "Acme",
      role: "member",
    } satisfies MyOrganization);
  });
  // React Query notifies the old observer asynchronously. Keep both network responses
  // paused until the membership update has been rendered and the old fields have gone.
  try {
    await waitFor(() => {
      expect(screen.queryByText(/••••nary/)).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Replace" })).not.toBeInTheDocument();
    });
  } finally {
    outgoing.release();
    incoming.release();
  }
  await waitFor(() => {
    expect(screen.getAllByText("Invalid").length).toBeGreaterThan(0);
  });
  await waitFor(() => {
    expect(
      JSON.stringify(queryClient.getQueriesData({ queryKey: getListProviderKeysQueryKey(ORG) })),
    ).not.toContain("nary");
  });
});

it.each([
  [409, "provider_key_authorization_changed"],
  [409, "provider_key_reauth_expired"],
  [403, "csrf_invalid"],
] as const)("never automatically resends a key after %s %s", async (status, code) => {
  setup("owner");
  let calls = 0;
  server.use(
    http.post(KEY_URL, () => {
      calls++;
      return HttpResponse.json({ error: { code } }, { status });
    }),
  );
  const user = userEvent.setup();
  const input = await startSaving(user);
  await screen.findByText(MESSAGES[code]);
  expect(input).toHaveValue("");
  expect(calls).toBe(1);
});

it("closes a stale replacement and lets the manager use the refreshed revision", async () => {
  setup("owner", [KEY]);
  const user = userEvent.setup();
  await screen.findByText(/••••nary/);
  const revisions: string[] = [];
  const refreshed = { ...KEY, revision: 2, last4: "pair" };
  server.use(
    http.put(KEY_URL + "/groq/:id", ({ request }) => {
      const expected = new URL(request.url).searchParams.get("expected_revision") ?? "";
      revisions.push(expected);
      if (expected !== "2") {
        server.use(http.get(KEY_URL, () => HttpResponse.json([refreshed])));
        return HttpResponse.json({ error: { code: "provider_key_conflict" } }, { status: 409 });
      }
      return HttpResponse.json({ ...refreshed, revision: 3 });
    }),
  );
  for (const value of ["stale-replacement", "fresh-replacement"]) {
    await user.click(screen.getByRole("button", { name: "Replace" }));
    expect(screen.getByLabelText("Groq API key")).toHaveValue("");
    await user.type(screen.getByLabelText("Groq API key"), value);
    await user.click(screen.getByRole("button", { name: "Save key" }));
    if (value === "stale-replacement") {
      await screen.findByText(MESSAGES.provider_key_conflict);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(screen.getByText(/••••pair/)).toBeInTheDocument();
    }
  }
  await screen.findByText("Groq API key saved.");
  expect(revisions).toEqual(["1", "2"]);
});

it("drops the submitted key if password confirmation is cancelled", async () => {
  const { queryClient } = setup("owner");
  let calls = 0;
  server.use(
    http.post(KEY_URL, () => {
      calls++;
      return HttpResponse.json({ error: { code: "reauthentication_required" } }, { status: 403 });
    }),
  );
  const user = userEvent.setup();
  const input = await startSaving(user);
  const dialog = await screen.findByRole("dialog", { name: "Confirm your password" });
  expect(input).toHaveValue("");
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await screen.findByText(MESSAGES.reauthentication_cancelled);
  expect(calls).toBe(1);
  expect(JSON.stringify(queryClient.getMutationCache().getAll())).not.toContain(CANARY);
});

it("aborts an in-flight write when switching organization and ignores its late answer", async () => {
  const { router, queryClient } = setup("owner");
  const next = "0b000000-0000-4000-8000-00000000000b";
  const requestStarted = pause();
  const reply = pause();
  let signal: AbortSignal | undefined;
  server.use(
    http.post(KEY_URL, async ({ request }) => {
      signal = request.signal;
      requestStarted.release();
      await reply.wait;
      return HttpResponse.json(KEY, { status: 201 });
    }),
    http.get("/api/orgs/" + next, () =>
      HttpResponse.json({ id: next, name: "Other", role: "member" }),
    ),
    http.get("/api/orgs/" + next + "/provider-keys", () => HttpResponse.json([])),
  );
  const user = userEvent.setup();
  await startSaving(user);
  await requestStarted.wait;
  try {
    await act(async () => {
      await router.navigate("/orgs/" + next + "/provider-keys");
    });
    await screen.findByText("No provider keys have been added.");
    expect(signal?.aborted).toBe(true);
  } finally {
    reply.release();
  }
  expect(screen.queryByText("Groq API key saved.")).not.toBeInTheDocument();
  expect(queryClient.getMutationCache().getAll()).toEqual([]);
  expect(
    JSON.stringify(queryClient.getQueriesData({ queryKey: getListProviderKeysQueryKey(next) })),
  ).not.toContain("nary");
});

it("returns keyboard focus to the add button on Escape", async () => {
  setup("admin");
  const user = userEvent.setup();
  const add = await screen.findByRole("button", { name: "Add Groq key" });
  await user.click(add);
  expect(screen.getByLabelText("Groq API key")).toHaveFocus();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(add).toHaveFocus());
});
