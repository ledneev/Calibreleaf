import {
  ApiError,
  createProject,
  IdentityChanged,
  deleteProject,
  getCreateProjectUrl,
  getGetSessionUrl,
  getListSessionsUrl,
  getLoginUrl,
  getLogoutUrl,
  getReauthenticateUrl,
  getRevokeSessionUrl,
  getSession,
  getUploadDatasetUrl,
  listSessions,
  login,
  logout,
  onUnauthenticated,
  reauthenticate,
  ReauthenticationCancelled,
  revokeSession,
  setReauthenticationHandler,
  uploadDataset,
  UnsafeRequestUrl,
  type ProjectOut,
  type SessionInfo,
  type SessionOut,
} from "api-client";
import { http, HttpResponse } from "msw/http";
// The wrapper itself is not exported by the package; the same module instance as the one the
// generated functions use.
import { apiFetch } from "../../../../../packages/api-client/src/fetcher";
import { server } from "@/test/msw-server";

// Every test counts the calls of each handler, so a request that went somewhere else (or did not
// go at all) fails the test. test-setup.ts resets the wrapper and fails on unhandled requests.

const ORG = "11111111-1111-1111-1111-111111111111";
const PROJECT = "22222222-2222-2222-2222-222222222222";

const sessionOut = (csrfToken: string, userId = "u1"): SessionOut => ({
  user: { id: userId, email: `${userId}@example.com` },
  organizations: [],
  csrf_token: csrfToken,
  reauthentication_remaining_seconds: 600,
});

const project: ProjectOut = {
  id: PROJECT,
  name: "P",
  description: "",
  created_by: "u1",
  created_at: "2026-11-16T00:00:00Z",
};

const errorBody = (code: string) => ({ error: { code } });

/** No test expects more calls than this; beyond it a broken retry limit would loop forever. */
const MAX_CALLS = 5;

/** A handler that records the CSRF header of every call and answers from a list (last repeats). */
function recorder(responses: (() => Response)[]) {
  const tokens: (string | null)[] = [];
  const bodies: string[] = [];
  const resolver = async ({ request }: { request: Request }) => {
    tokens.push(request.headers.get("X-CSRF-Token"));
    bodies.push(await request.text());
    if (tokens.length > MAX_CALLS) {
      return HttpResponse.json(errorBody("too_many_calls_in_test"), { status: 418 });
    }
    const respond = responses[Math.min(tokens.length - 1, responses.length - 1)];
    if (!respond) throw new Error("recorder needs at least one response");
    return respond();
  };
  return { tokens, bodies, resolver, calls: () => tokens.length };
}

const json =
  (body: unknown, status = 200) =>
  () =>
    HttpResponse.json(body as object, { status });
const fail = (status: number, code: string) => json(errorBody(code), status);

async function signIn(csrfToken: string) {
  const handler = recorder([json(sessionOut(csrfToken))]);
  server.use(http.post(getLoginUrl(), handler.resolver));
  await login({ email: "alice@example.com", password: "pw" });
  return handler;
}

/** A POST that proves which CSRF token the wrapper holds now. */
async function tokenSentNow(): Promise<string | null> {
  const handler = recorder([json(project, 201)]);
  server.use(http.post(getCreateProjectUrl(ORG), handler.resolver));
  await createProject(ORG, { name: "P" });
  expect(handler.calls()).toBe(1);
  return handler.tokens[0] ?? null;
}

function deferred() {
  let resolve: () => void = () => undefined;
  const promise = new Promise<void>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

async function caught(promise: Promise<unknown>): Promise<unknown> {
  return promise.then(
    () => {
      throw new Error("expected a rejection");
    },
    (error: unknown) => error,
  );
}

describe("CSRF token", () => {
  it("signs in without a CSRF header and sends the new token afterwards", async () => {
    const loginCall = await signIn("t1");
    expect(loginCall.tokens).toEqual([null]);
    expect(await tokenSentNow()).toBe("t1");
  });

  it("does not send the token on safe methods", async () => {
    await signIn("t1");
    const handler = recorder([json(sessionOut("t2"))]);
    server.use(http.get(getGetSessionUrl(), handler.resolver));
    await getSession();
    expect(handler.tokens).toEqual([null]);
  });

  it("takes a fresh token from GET /session", async () => {
    await signIn("t1");
    server.use(http.get(getGetSessionUrl(), json(sessionOut("t2"))));
    await getSession();
    expect(await tokenSentNow()).toBe("t2");
  });

  it("ignores a token from a session response sent before sign-in", async () => {
    const gate = deferred();
    server.use(
      http.get(getGetSessionUrl(), async () => {
        await gate.promise;
        return HttpResponse.json(sessionOut("stale"));
      }),
    );
    const slow = getSession();
    await signIn("fresh");
    gate.resolve();
    await slow;
    expect(await tokenSentNow()).toBe("fresh");
  });

  it.each([
    ["a sign-out", "logout"],
    ["revoking this tab's session", "revoke"],
  ])("%s answered after a newer sign-in does not erase the new token", async (_n, kind) => {
    await signIn("a");
    const own: SessionInfo = {
      id: "own",
      created_at: "",
      last_seen_at: "",
      user_agent: null,
      ip: null,
      current: true,
    };
    const gate = deferred();
    let started = false;
    const slow = async () => {
      started = true;
      await gate.promise;
      return new HttpResponse(null, { status: 204 });
    };
    server.use(
      http.get(getListSessionsUrl(), json([own])),
      http.post(getLogoutUrl(), slow),
      http.delete(getRevokeSessionUrl("own"), slow),
    );
    await listSessions();
    const pending = kind === "logout" ? logout() : revokeSession("own");
    await vi.waitFor(() => {
      expect(started).toBe(true);
    });
    await signIn("b");
    gate.resolve();
    await pending;
    expect(await tokenSentNow()).toBe("b");
  });

  it("is erased by a successful sign-out", async () => {
    await signIn("t1");
    const handler = recorder([() => new HttpResponse(null, { status: 204 })]);
    server.use(http.post(getLogoutUrl(), handler.resolver));
    await logout();
    expect(handler.tokens).toEqual(["t1"]);
    expect(await tokenSentNow()).toBeNull();
  });

  it("is erased when this tab's own session is revoked, not another one", async () => {
    await signIn("t1");
    const sessions: SessionInfo[] = [
      { id: "own", created_at: "", last_seen_at: "", user_agent: null, ip: null, current: true },
      { id: "other", created_at: "", last_seen_at: "", user_agent: null, ip: null, current: false },
    ];
    server.use(
      http.get(getListSessionsUrl(), json(sessions)),
      http.delete(getRevokeSessionUrl("other"), () => new HttpResponse(null, { status: 204 })),
      http.delete(getRevokeSessionUrl("own"), () => new HttpResponse(null, { status: 204 })),
    );
    await listSessions();
    await revokeSession("other");
    expect(await tokenSentNow()).toBe("t1");
    await revokeSession("own");
    expect(await tokenSentNow()).toBeNull();
  });

  it("refuses a body that cannot be sent twice, before sending anything", async () => {
    // Generated functions always pass a string; this guards hand calls of the wrapper.
    const error = await caught(
      apiFetch(getCreateProjectUrl(ORG), { method: "POST", body: new ReadableStream() }),
    );
    expect(error).toBeInstanceOf(TypeError);
  });
});

describe("csrf_invalid", () => {
  it("refreshes the token once and repeats the request once with the new token", async () => {
    await signIn("old");
    const post = recorder([fail(403, "csrf_invalid"), json(project, 201)]);
    const refresh = recorder([json(sessionOut("new"))]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), refresh.resolver),
    );
    await expect(createProject(ORG, { name: "P" })).resolves.toEqual(project);
    expect(refresh.calls()).toBe(1);
    expect(post.tokens).toEqual(["old", "new"]);
    expect(post.bodies[0]).toBe(post.bodies[1]);
  });

  it("does not repeat a second time", async () => {
    await signIn("old");
    const post = recorder([fail(403, "csrf_invalid")]);
    const refresh = recorder([json(sessionOut("new"))]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), refresh.resolver),
    );
    const error = await caught(createProject(ORG, { name: "P" }));
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("csrf_invalid");
    expect(post.calls()).toBe(2);
    expect(refresh.calls()).toBe(1);
  });
});

describe("reauthentication_required", () => {
  it("repeats the request exactly once after the dialog succeeds", async () => {
    await signIn("t1");
    let asked = 0;
    setReauthenticationHandler(() => {
      asked += 1;
      return Promise.resolve();
    });
    const post = recorder([fail(403, "reauthentication_required"), json(project, 201)]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    await expect(createProject(ORG, { name: "P" })).resolves.toEqual(project);
    expect(asked).toBe(1);
    expect(post.calls()).toBe(2);
  });

  it("repeats a dataset upload exactly once, with the same body", async () => {
    await signIn("t1");
    setReauthenticationHandler(() => Promise.resolve());
    const upload = recorder([
      fail(403, "reauthentication_required"),
      json(
        {
          id: "d1",
          project_id: PROJECT,
          name: "D",
          row_count: 1,
          columns: ["q"],
          created_by: "u1",
          created_at: "2026-11-16T00:00:00Z",
        },
        201,
      ),
    ]);
    server.use(http.post(getUploadDatasetUrl(ORG, PROJECT), upload.resolver));
    await uploadDataset(ORG, PROJECT, { name: "D", items: [{ q: "a" }] });
    expect(upload.calls()).toBe(2);
    expect(upload.bodies[1]).toBe(upload.bodies[0]);
  });

  it("fails with ReauthenticationCancelled when the user cancels", async () => {
    await signIn("t1");
    setReauthenticationHandler(() => Promise.reject(new ReauthenticationCancelled()));
    const post = recorder([fail(403, "reauthentication_required")]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    expect(await caught(createProject(ORG, { name: "P" }))).toBeInstanceOf(
      ReauthenticationCancelled,
    );
    expect(post.calls()).toBe(1);
  });

  it("fails at once when no dialog is listening", async () => {
    await signIn("t1");
    const post = recorder([fail(403, "reauthentication_required")]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    expect(await caught(createProject(ORG, { name: "P" }))).toBeInstanceOf(
      ReauthenticationCancelled,
    );
    expect(post.calls()).toBe(1);
  });

  it("asks once for two requests that fail at the same time", async () => {
    await signIn("t1");
    const dialog = deferred();
    let asked = 0;
    setReauthenticationHandler(() => {
      asked += 1;
      return dialog.promise;
    });
    const post = recorder([
      fail(403, "reauthentication_required"),
      fail(403, "reauthentication_required"),
      json(project, 201),
    ]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    const first = createProject(ORG, { name: "P" });
    const second = createProject(ORG, { name: "P" });
    await vi.waitFor(() => {
      expect(post.calls()).toBe(2);
    });
    dialog.resolve();
    await expect(Promise.all([first, second])).resolves.toEqual([project, project]);
    expect(asked).toBe(1);
    expect(post.calls()).toBe(4);
  });

  it("turns a second reauthentication_required into an error, without a second dialog", async () => {
    await signIn("t1");
    let asked = 0;
    setReauthenticationHandler(() => {
      asked += 1;
      return Promise.resolve();
    });
    const post = recorder([fail(403, "reauthentication_required")]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    const error = await caught(createProject(ORG, { name: "P" }));
    expect((error as ApiError).code).toBe("reauthentication_required");
    expect(asked).toBe(1);
    expect(post.calls()).toBe(2);
  });

  it("the dialog's own 401 ends the session and fails the waiting request", async () => {
    await signIn("t1");
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    // The dialog's own POST /reauthenticate finds the session gone.
    setReauthenticationHandler(() => reauthenticate({ password: "pw" }));
    const post = recorder([fail(403, "reauthentication_required")]);
    const reauth = recorder([fail(401, "not_authenticated")]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.post(getReauthenticateUrl(), reauth.resolver),
    );
    const error = await caught(createProject(ORG, { name: "P" }));
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect(ended).toBe(1);
    expect(post.calls()).toBe(1);
    expect(reauth.calls()).toBe(1);
  });

  it("rejects a request waiting on the dialog when another request finds the session ended", async () => {
    // The dialog never answers by itself, so only the expiry can settle the wait.
    await signIn("t1");
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    let asked = 0;
    setReauthenticationHandler(() => {
      asked += 1;
      return new Promise<void>(() => undefined);
    });
    const post = recorder([fail(403, "reauthentication_required")]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), fail(401, "not_authenticated")),
    );
    const waiting = caught(createProject(ORG, { name: "P" }));
    await vi.waitFor(() => {
      expect(asked).toBe(1);
    });
    await caught(getSession());
    const error = await waiting;
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect(ended).toBe(1);
    expect(post.calls()).toBe(1);
  });

  it("keeps the session on a wrong password in the dialog", async () => {
    await signIn("t1");
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    const reauth = recorder([fail(401, "invalid_credentials")]);
    server.use(http.post(getReauthenticateUrl(), reauth.resolver));
    const error = await caught(reauthenticate({ password: "wrong" }));
    expect((error as ApiError).code).toBe("invalid_credentials");
    expect(ended).toBe(0);
    expect(await tokenSentNow()).toBe("t1");
  });
});

describe("a repeat stays in the generation it started in", () => {
  it("no repeat after re-authentication if a sign-in happened meanwhile", async () => {
    // The sign-in cancels the open dialog (L2) before the generation check is even reached.
    await signIn("t1");
    setReauthenticationHandler(async () => {
      await signIn("t2");
    });
    const post = recorder([fail(403, "reauthentication_required"), json(project, 201)]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    const error = await caught(createProject(ORG, { name: "P" }));
    expect(error).toBeInstanceOf(ReauthenticationCancelled);
    expect(post.calls()).toBe(1);
  });

  it("no repeat after a CSRF refresh if this tab signed out meanwhile", async () => {
    await signIn("t1");
    const gate = deferred();
    let refreshStarted = false;
    const post = recorder([fail(403, "csrf_invalid"), json(project, 201)]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), async () => {
        refreshStarted = true;
        await gate.promise;
        return HttpResponse.json(sessionOut("t2"));
      }),
      http.post(getLogoutUrl(), () => new HttpResponse(null, { status: 204 })),
    );
    const pending = caught(createProject(ORG, { name: "P" }));
    await vi.waitFor(() => {
      expect(refreshStarted).toBe(true);
    });
    await logout();
    gate.resolve();
    const error = await pending;
    expect((error as ApiError).code).toBe("csrf_invalid");
    expect(post.calls()).toBe(1);
    expect(await tokenSentNow()).toBeNull();
  });
});

describe("a dialog that can no longer answer", () => {
  /** One request waiting on a dialog that never settles by itself. */
  async function waitingOnDialog() {
    await signIn("t1");
    const post = recorder([fail(403, "reauthentication_required"), json(project, 201)]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    let asked = 0;
    // The signal the wrapper hands the dialog (F4).
    let dialogSignal: AbortSignal | null = null;
    const unregister = setReauthenticationHandler((signal) => {
      asked += 1;
      dialogSignal = signal;
      return new Promise<void>(() => undefined);
    });
    const controller = new AbortController();
    const pending = caught(createProject(ORG, { name: "P" }, { signal: controller.signal }));
    await vi.waitFor(() => {
      expect(asked).toBe(1);
    });
    const signal = (): AbortSignal => {
      if (dialogSignal === null) throw new Error("the handler got no signal");
      return dialogSignal;
    };
    return { pending, post, unregister, controller, signal };
  }

  it("rejects the waiting request when the dialog unregisters", async () => {
    const { pending, post, unregister, signal } = await waitingOnDialog();
    unregister();
    expect(await pending).toBeInstanceOf(ReauthenticationCancelled);
    expect(signal().aborted).toBe(true);
    expect(post.calls()).toBe(1);
  });

  it("rejects it when another dialog replaces the first", async () => {
    const { pending, signal } = await waitingOnDialog();
    setReauthenticationHandler(() => Promise.resolve());
    expect(await pending).toBeInstanceOf(ReauthenticationCancelled);
    expect(signal().aborted).toBe(true);
  });

  it("rejects it when this tab signs out", async () => {
    const { pending, signal } = await waitingOnDialog();
    server.use(http.post(getLogoutUrl(), () => new HttpResponse(null, { status: 204 })));
    await logout();
    expect(await pending).toBeInstanceOf(ReauthenticationCancelled);
    // The dialog is told to close, with the same reason (F4).
    expect(signal().aborted).toBe(true);
    expect(signal().reason).toBeInstanceOf(ReauthenticationCancelled);
  });

  it("an aborted request stops waiting", async () => {
    const { pending, post, controller, signal } = await waitingOnDialog();
    controller.abort();
    expect((await pending) as Error).toMatchObject({ name: "AbortError" });
    expect(post.calls()).toBe(1);
    // The dialog stays for the others (invariant 5).
    expect(signal().aborted).toBe(false);
  });

  it("a request aborted before it would wait opens no dialog (security review LOW-3)", async () => {
    await signIn("t1");
    const post = recorder([fail(403, "reauthentication_required"), json(project, 201)]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    let asked = 0;
    setReauthenticationHandler(() => {
      asked += 1;
      return new Promise<void>(() => undefined);
    });
    const controller = new AbortController();
    // The abort lands after the 403 body is read and before the wrapper would wait: the window
    // between the answer and the dialog.
    // eslint-disable-next-line @typescript-eslint/unbound-method -- called below with .call(this)
    const readJson = Response.prototype.json;
    const spy = vi.spyOn(Response.prototype, "json").mockImplementationOnce(async function (
      this: Response,
    ) {
      const body: unknown = await readJson.call(this);
      controller.abort();
      return body;
    });
    try {
      const result = await caught(createProject(ORG, { name: "P" }, { signal: controller.signal }));
      expect(result as Error).toMatchObject({ name: "AbortError" });
      await Promise.resolve();
      expect(asked).toBe(0);
      expect(post.calls()).toBe(1);
    } finally {
      spy.mockRestore();
    }
  });

  it("the next request asks again instead of waiting on the dead promise", async () => {
    const { pending, unregister } = await waitingOnDialog();
    unregister();
    await pending;
    let asked = 0;
    setReauthenticationHandler(() => {
      asked += 1;
      return Promise.resolve();
    });
    const post = recorder([fail(403, "reauthentication_required"), json(project, 201)]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    await expect(createProject(ORG, { name: "P" })).resolves.toEqual(project);
    expect(asked).toBe(1);
  });
});

describe("another user behind the cookie", () => {
  // Another tab signed out and in as someone else: the shared cookie now belongs to user u2.
  it("does not repeat a write after csrf_invalid; reports identity_changed", async () => {
    await signIn("a-token");
    const reasons: string[] = [];
    onUnauthenticated((reason) => reasons.push(reason));
    const post = recorder([fail(403, "csrf_invalid"), json(project, 201)]);
    const refresh = recorder([json(sessionOut("b-token", "u2"))]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), refresh.resolver),
    );
    const error = await caught(createProject(ORG, { name: "P" }));
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("csrf_invalid");
    expect(post.calls()).toBe(1);
    expect(refresh.calls()).toBe(1);
    expect(reasons).toEqual(["identity_changed"]);
    expect(await tokenSentNow()).toBeNull();
  });

  it("a write sent right after identity_changed, without a token, is not repeated", async () => {
    // A's screen is still mounted when the event fires; its next write goes out tokenless.
    await signIn("a-token");
    server.use(http.get(getGetSessionUrl(), json(sessionOut("b-token", "u2"))));
    await caught(getSession());
    const post = recorder([fail(403, "csrf_invalid"), json(project, 201)]);
    const refresh = recorder([json(sessionOut("b-token", "u2"))]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), refresh.resolver),
    );
    const error = await caught(createProject(ORG, { name: "P" }));
    expect((error as ApiError).code).toBe("csrf_invalid");
    expect(post.tokens).toEqual([null]);
    expect(refresh.calls()).toBe(1);
  });

  it("a write sent before any session was read is not repeated", async () => {
    // The first GET /session failed (5xx), so the tab knows no user and holds no token.
    const post = recorder([fail(403, "csrf_invalid"), json(project, 201)]);
    const refresh = recorder([json(sessionOut("t1", "u1"))]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), refresh.resolver),
    );
    const error = await caught(createProject(ORG, { name: "P" }));
    expect((error as ApiError).code).toBe("csrf_invalid");
    expect(post.calls()).toBe(1);
    // The refresh still gives the tab its token for the next action.
    expect(await tokenSentNow()).toBe("t1");
  });

  it("a session refetch (tab focus) for another user ends this tab's session", async () => {
    await signIn("a-token");
    const reasons: string[] = [];
    onUnauthenticated((reason) => reasons.push(reason));
    server.use(http.get(getGetSessionUrl(), json(sessionOut("b-token", "u2"))));
    expect(await caught(getSession())).toBeInstanceOf(IdentityChanged);
    expect(reasons).toEqual(["identity_changed"]);
    expect(await tokenSentNow()).toBeNull();
  });

  it("the same user refreshing the session is not an identity change", async () => {
    await signIn("t1");
    const reasons: string[] = [];
    onUnauthenticated((reason) => reasons.push(reason));
    server.use(http.get(getGetSessionUrl(), json(sessionOut("t2", "u1"))));
    await getSession();
    expect(reasons).toEqual([]);
    expect(await tokenSentNow()).toBe("t2");
  });

  it("the first session read after a reload sets the user without an event", async () => {
    const reasons: string[] = [];
    onUnauthenticated((reason) => reasons.push(reason));
    server.use(http.get(getGetSessionUrl(), json(sessionOut("t1", "u2"))));
    await getSession();
    expect(reasons).toEqual([]);
    expect(await tokenSentNow()).toBe("t1");
  });
});

describe("the 401 rule", () => {
  it("expired session with a token: erases it and emits unauthenticated once", async () => {
    await signIn("t1");
    let ended = 0;
    onUnauthenticated((reason) => {
      expect(reason).toBe("session_expired");
      ended += 1;
    });
    const get = recorder([fail(401, "not_authenticated")]);
    server.use(http.get(getGetSessionUrl(), get.resolver));
    const error = await caught(getSession());
    expect((error as ApiError).status).toBe(401);
    expect(ended).toBe(1);
    expect(get.calls()).toBe(1);
    expect(await tokenSentNow()).toBeNull();
  });

  it("a throwing listener stops neither the others nor the request's own error", async () => {
    await signIn("t1");
    const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
    let second = 0;
    onUnauthenticated(() => {
      throw new Error("listener bug");
    });
    onUnauthenticated(() => {
      second += 1;
    });
    server.use(http.get(getGetSessionUrl(), fail(401, "not_authenticated")));
    const error = await caught(getSession());
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect(second).toBe(1);
    expect(logged).toHaveBeenCalledTimes(1);
    logged.mockRestore();
  });

  it("an unknown 401 code with a token is treated as an expired session", async () => {
    await signIn("t1");
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    server.use(http.get(getGetSessionUrl(), () => new HttpResponse("nope", { status: 401 })));
    await caught(getSession());
    expect(ended).toBe(1);
    expect(await tokenSentNow()).toBeNull();
  });

  it("guest without a token: an ordinary error, no event", async () => {
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    const get = recorder([fail(401, "not_authenticated")]);
    server.use(http.get(getGetSessionUrl(), get.resolver));
    expect(((await caught(getSession())) as ApiError).code).toBe("not_authenticated");
    expect(ended).toBe(0);
    expect(get.calls()).toBe(1);
  });

  it("invalid_credentials: an ordinary error, no event, the token stays", async () => {
    await signIn("t1");
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    const loginCall = recorder([fail(401, "invalid_credentials")]);
    server.use(http.post(getLoginUrl(), loginCall.resolver));
    const error = await caught(login({ email: "bob@example.com", password: "wrong" }));
    expect((error as ApiError).code).toBe("invalid_credentials");
    expect(ended).toBe(0);
    expect(await tokenSentNow()).toBe("t1");
  });

  it("a 401 to a request sent before sign-in neither erases the new token nor emits", async () => {
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    await signIn("a");
    const gate = deferred();
    server.use(
      http.get(getGetSessionUrl(), async () => {
        await gate.promise;
        return HttpResponse.json(errorBody("not_authenticated"), { status: 401 });
      }),
    );
    const slow = caught(getSession());
    await signIn("b");
    gate.resolve();
    await slow;
    expect(ended).toBe(0);
    expect(await tokenSentNow()).toBe("b");
  });

  it("a 401 while refreshing the CSRF token is an expired session", async () => {
    await signIn("old");
    let ended = 0;
    onUnauthenticated(() => {
      ended += 1;
    });
    const post = recorder([fail(403, "csrf_invalid")]);
    server.use(
      http.post(getCreateProjectUrl(ORG), post.resolver),
      http.get(getGetSessionUrl(), fail(401, "not_authenticated")),
    );
    expect(((await caught(createProject(ORG, { name: "P" }))) as ApiError).status).toBe(401);
    expect(post.calls()).toBe(1);
    expect(ended).toBe(1);
  });
});

describe("redirects", () => {
  it.each([301, 302, 307, 308])("a %i is an error and is not followed", async (status) => {
    await signIn("t1");
    const target = recorder([json(project, 201)]);
    server.use(
      http.post(getCreateProjectUrl(ORG), () =>
        HttpResponse.text(null, { status, headers: { Location: "/api/elsewhere" } }),
      ),
      http.post("/api/elsewhere", target.resolver),
      http.get("/api/elsewhere", target.resolver),
    );
    expect(await caught(createProject(ORG, { name: "P" }))).toBeInstanceOf(TypeError);
    expect(target.calls()).toBe(0);
  });
});

describe("no repeat on other failures", () => {
  it.each([
    ["500", fail(500, "unknown")],
    ["503", fail(503, "hashing_busy")],
    ["408", fail(408, "body_timeout")],
    ["409", fail(409, "name_taken")],
    ["429", fail(429, "rate_limited")],
    ["403 forbidden", fail(403, "forbidden")],
    ["403 cross_site_request", fail(403, "cross_site_request")],
    ["a network error", () => HttpResponse.error()],
  ])("%s is sent once", async (_name, respond) => {
    await signIn("t1");
    setReauthenticationHandler(() => Promise.resolve());
    const post = recorder([respond]);
    server.use(http.post(getCreateProjectUrl(ORG), post.resolver));
    await caught(createProject(ORG, { name: "P" }));
    expect(post.calls()).toBe(1);
  });
});

describe("ApiError", () => {
  it("keeps code, reason and Retry-After, never the server's text", async () => {
    server.use(
      http.post(getLoginUrl(), () =>
        HttpResponse.json(
          { error: { code: "rate_limited", reason: "too_many", message: "secret text" } },
          { status: 429, headers: { "Retry-After": "61" } },
        ),
      ),
    );
    const error = (await caught(login({ email: "a@example.com", password: "pw" }))) as ApiError;
    expect(error).toMatchObject({
      status: 429,
      code: "rate_limited",
      reason: "too_many",
      retryAfterSeconds: 61,
    });
    expect(JSON.stringify(error)).not.toContain("secret text");
    expect(error.message).not.toContain("secret text");
  });

  it("maps a pydantic 422 to validation_error and anything else to unknown", async () => {
    server.use(
      http.post(getLoginUrl(), () =>
        HttpResponse.json({ detail: [{ loc: ["body", "email"], msg: "x" }] }, { status: 422 }),
      ),
      http.post(getCreateProjectUrl(ORG), () => new HttpResponse("<html>", { status: 502 })),
    );
    expect(
      ((await caught(login({ email: "a@example.com", password: "pw" }))) as ApiError).code,
    ).toBe("validation_error");
    expect(((await caught(createProject(ORG, { name: "P" }))) as ApiError).code).toBe("unknown");
  });

  it.each([
    ["too_short", "too_short"],
    ["Password is <b>too</b> short", undefined],
    ["x".repeat(65), undefined],
    ["Too_short", undefined],
  ])("keeps reason %j only as a machine code", async (sent, kept) => {
    server.use(
      http.post(getLoginUrl(), () =>
        HttpResponse.json({ error: { code: "weak_password", reason: sent } }, { status: 422 }),
      ),
    );
    const error = (await caught(login({ email: "a@example.com", password: "pw" }))) as ApiError;
    expect(error.code).toBe("weak_password");
    expect(error.reason).toBe(kept);
  });

  it("turns a 2xx that is not JSON into an ApiError without any of the body", async () => {
    await signIn("t1");
    server.use(http.get(getGetSessionUrl(), () => HttpResponse.text("<html>secret-body</html>")));
    const error = await caught(getSession());
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 200, code: "invalid_response" });
    expect(String(error)).not.toContain("secret");
    expect(JSON.stringify(error)).not.toContain("secret");
    // The token is untouched: nothing was read from the response.
    expect(await tokenSentNow()).toBe("t1");
  });

  it("ignores an invalid Retry-After", async () => {
    server.use(
      http.post(getLoginUrl(), () =>
        HttpResponse.json(errorBody("rate_limited"), {
          status: 429,
          headers: { "Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT" },
        }),
      ),
    );
    const error = (await caught(login({ email: "a@example.com", password: "pw" }))) as ApiError;
    expect(error.retryAfterSeconds).toBeUndefined();
  });
});

describe("package entry points", () => {
  it("the package root does not expose the test-only reset", async () => {
    const root = await import("api-client");
    expect(Object.keys(root)).not.toContain("resetFetcherForTests");
    const testing = await import("api-client/testing");
    expect(typeof testing.resetFetcherForTests).toBe("function");
  });
});

describe("request URL guard", () => {
  // Path parameters come from the address bar, and react-router decodes %2F in them. One table
  // for every rule of the guard; special characters are built from their codes so that no
  // escape sequence in this file can silently mean something else.
  const BACKSLASH = String.fromCharCode(92);
  const TAB = String.fromCharCode(9);
  const NEWLINE = String.fromCharCode(10);
  const NUL = String.fromCharCode(0);
  const DEL = String.fromCharCode(127);
  const P = `/api/orgs/${ORG}/projects`;

  it.each([
    ["a plain path", `${P}/${PROJECT}`, "send"],
    ["a query string", `/api/orgs/${ORG}/datasets/D/items?offset=0&limit=10`, "send"],
    ["an encoded ? and # inside a segment", `${P}/a%3Fb%23c`, "send"],
    // A raw ? cannot be told from a query string; generated calls encode it (see below).
    ["a raw ? (read as a query)", `${P}/a?b`, "send"],
    ["..", `${P}/../members/U`, "refuse"],
    [".", `/api/orgs/${ORG}/./projects`, "refuse"],
    ["%2e%2e", `${P}/%2e%2e/members/U`, "refuse"],
    ["%2E%2e", `${P}/%2E%2e/members/U`, "refuse"],
    ["%2F", `${P}/..%2Fmembers%2FU`, "refuse"],
    ["%2f", `${P}/a%2fb`, "refuse"],
    ["%5C", `${P}/a%5Cb`, "refuse"],
    ["a backslash", `${P}/a${BACKSLASH}b`, "refuse"],
    ["a backslash climbing out", `${P}/..${BACKSLASH}members`, "refuse"],
    ["a tab", `${P}/a${TAB}b`, "refuse"],
    ["a newline", `${P}/a${NEWLINE}b`, "refuse"],
    ["NUL", `${P}/a${NUL}b`, "refuse"],
    ["DEL", `${P}/a${DEL}b`, "refuse"],
    ["a space", `${P}/a b`, "refuse"],
    ["#", `${P}/a#b`, "refuse"],
    ["an empty segment", `/api/orgs//projects/${PROJECT}`, "refuse"],
    ["a trailing slash", `${P}/`, "refuse"],
    ["//", "//evil.example/api/orgs", "refuse"],
    ["an absolute URL", "https://evil.example/api/auth/login", "refuse"],
    ["a path outside /api", `/orgs/${ORG}`, "refuse"],
  ])("%s: %#", async (_name, url, expected) => {
    const sent: string[] = [];
    server.use(
      http.all("*", ({ request }) => {
        sent.push(request.url);
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const result = await apiFetch(url, { method: "GET" }).then(
      () => "send",
      (error: unknown) => error,
    );
    if (expected === "send") {
      expect(result).toBe("send");
      expect(sent).toHaveLength(1);
    } else {
      expect(result).toBeInstanceOf(UnsafeRequestUrl);
      expect(sent).toEqual([]);
    }
  });

  it("refuses a generated call whose parameter climbs out of its route", async () => {
    await signIn("t1");
    const error = await caught(deleteProject(ORG, "../members/U"));
    expect(error).toBeInstanceOf(UnsafeRequestUrl);
  });

  it.each([
    ["?", "a?b", "a%3Fb"],
    ["#", "a#b", "a%23b"],
    ["/", "a/b", null],
    ["..", "..", null],
  ])("encodes %s in a path parameter so it stays inside its segment", async (_n, id, sent) => {
    await signIn("t1");
    const paths: string[] = [];
    server.use(
      http.delete("/api/auth/sessions/:id", ({ request }) => {
        paths.push(new URL(request.url).pathname);
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const result = await revokeSession(id).then(
      () => "sent",
      (error: unknown) => error,
    );
    if (sent === null) {
      // An encoded slash, or a lone dot segment, is refused by the guard.
      expect(result).toBeInstanceOf(UnsafeRequestUrl);
      expect(paths).toEqual([]);
    } else {
      expect(result).toBe("sent");
      expect(paths).toEqual([`/api/auth/sessions/${sent}`]);
    }
  });
});

it("keeps a sensitive write bound to its starting CSRF token through reauthentication", async () => {
  const post = recorder([fail(403, "reauthentication_required"), fail(403, "csrf_invalid")]);
  const sessions = [sessionOut("original-session"), sessionOut("new-session-same-account")];
  server.use(
    http.get(getGetSessionUrl(), () => HttpResponse.json(sessions.shift())),
    http.post(getCreateProjectUrl(ORG), post.resolver),
  );
  await getSession();
  const unregister = setReauthenticationHandler(async () => {
    await getSession();
  });
  try {
    await expect(
      createProject(ORG, { name: "Sensitive action" }, { retryCsrf: false }),
    ).rejects.toMatchObject({ code: "csrf_invalid" });
    expect(post.tokens).toEqual(["original-session", "original-session"]);
    expect(post.bodies[0]).toBe(post.bodies[1]);
  } finally {
    unregister();
  }
});
