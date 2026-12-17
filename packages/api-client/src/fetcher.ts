// The only place in the web app that talks to the network (ADR-0006, API layer). orval calls it
// from every generated function; the body is already a JSON string at this point.
//
// What it does, and nothing else:
// - sends the session cookie (`credentials: "same-origin"`);
// - keeps the CSRF token in module memory and adds `X-CSRF-Token` to unsafe methods;
// - repeats a request at most once after `403 csrf_invalid` (with a fresh token) and at most once
//   after `403 reauthentication_required` (after the re-authentication dialog succeeds);
// - on an expired session (`401`, see below) or another user behind the cookie erases the token
//   and emits `unauthenticated`;
// - refuses URLs that are not plain `/api/` paths, and refuses to follow redirects;
// - turns every response outside 2xx (and a 2xx that is not JSON) into an `ApiError`.
//
// State, invariants and events are described in ADR-0006, "The fetch wrapper".
//
// Why repeating a write is safe: the server refuses a request with a bad CSRF token or a stale
// re-authentication in a FastAPI dependency, before the route handler runs, so the first attempt
// changed nothing (ADR-0006, Testing, lists the backend tests that hold this). No other failure
// is repeated here: 5xx, 408, 409, 429 or a network error may have happened after the write.
//
// Request and response bodies are never logged.
import { ApiError, IdentityChanged, ReauthenticationCancelled, UnsafeRequestUrl } from "./errors";
import {
  getAcceptInvitationNewAccountUrl,
  getGetSessionUrl,
  getListSessionsUrl,
  getLoginUrl,
  getLogoutUrl,
  getRevokeSessionUrl,
} from "./generated/api";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

// --- CSRF token -------------------------------------------------------------------------------

let csrfToken: string | null = null;
// Changes whenever the identity behind the cookie changes (sign-in, sign-out, expiry). A response
// to a request sent under an older generation neither sets nor erases the token, and emits no
// event: a slow `GET /session` sent before sign-in must not undo the sign-in.
let generation = 0;
// The id of the session this tab runs in, seen in `GET /api/auth/sessions` (`current: true`).
// Revoking it signs this tab out, so the token goes too.
let currentSessionId: string | null = null;
// The user the token belongs to. Another tab can sign out and in as someone else: the cookie is
// shared, so a later `GET /session` answers for the new user. That is an identity change, never a
// silent token swap: a write prepared in the old user's screen must not run as the new one.
let currentUserId: string | null = null;

function eraseToken(): void {
  cancelPendingReauthentication(new ReauthenticationCancelled());
  csrfToken = null;
  currentSessionId = null;
  currentUserId = null;
  generation += 1;
}

export function getSessionGeneration(): number {
  return generation;
}

// --- Events -----------------------------------------------------------------------------------

/**
 * Why this tab lost its session: `session_expired` (a 401 while a token was held) or
 * `identity_changed` (`GET /session` answered for another user, signed in from another tab).
 */
export type UnauthenticatedReason = "session_expired" | "identity_changed";

const unauthenticatedListeners = new Set<(reason: UnauthenticatedReason) => void>();

export function onUnauthenticated(listener: (reason: UnauthenticatedReason) => void): () => void {
  unauthenticatedListeners.add(listener);
  return () => {
    unauthenticatedListeners.delete(listener);
  };
}

// --- Re-authentication ------------------------------------------------------------------------

/**
 * Opens the dialog and settles when it is done. `signal` aborts when the wrapper gives this wait
 * up on its own (a sign-in, an erased token, another handler, a session end): the dialog closes
 * then without sending the password (security review F4 of PR-2a-2). It does not abort when one
 * of the waiting requests is aborted; the others still need the dialog.
 */
type ReauthenticationHandler = (signal: AbortSignal) => Promise<void>;

let reauthenticationHandler: ReauthenticationHandler | null = null;
let pendingReauthentication: {
  promise: Promise<void>;
  reject: (error: unknown) => void;
  controller: AbortController;
} | null = null;

/**
 * The re-authentication dialog registers here. The handler resolves when the user re-entered the
 * password successfully and rejects (with `ReauthenticationCancelled`) when they cancel.
 *
 * Returns the function that unregisters it. Register from an effect, with a stable reference:
 * a different function, or the cleanup of the previous one, cancels the pending dialog. In React,
 * register once (`useEffect(() => setReauthenticationHandler(handler), [])` with a handler that
 * reads its state through refs), so a re-render of the open dialog does not cancel its own wait.
 * StrictMode's second effect run registers the same function again, which is harmless.
 */
export function setReauthenticationHandler(handler: ReauthenticationHandler): () => void {
  // A dialog that goes away (unmount, replaced) can no longer settle the promise it was given.
  if (reauthenticationHandler !== handler) {
    cancelPendingReauthentication(new ReauthenticationCancelled());
  }
  reauthenticationHandler = handler;
  return () => {
    if (reauthenticationHandler === handler) {
      reauthenticationHandler = null;
      cancelPendingReauthentication(new ReauthenticationCancelled());
    }
  };
}

function cancelPendingReauthentication(error: unknown): void {
  const pending = pendingReauthentication;
  pendingReauthentication = null;
  // The dialog first, so it closes before anyone reacts to the rejection.
  pending?.controller.abort(error);
  pending?.reject(error);
}

/** Waits for the shared dialog; an aborted request stops waiting without closing it for others. */
function waitForReauthentication(signal: AbortSignal | null | undefined): Promise<void> {
  // Checked before the dialog opens: a request given up already must not ask for the password
  // (security review LOW-3 of PR-2a/2b-2a).
  if (signal?.aborted) return Promise.reject(signal.reason as Error);
  const shared = reauthenticate();
  if (!signal) return shared;
  return new Promise<void>((resolve, reject) => {
    const onAbort = () => {
      reject(signal.reason as Error);
    };
    signal.addEventListener("abort", onAbort, { once: true });
    shared.then(resolve, reject).finally(() => {
      signal.removeEventListener("abort", onAbort);
    });
  });
}

/** One dialog for all requests that need it at the same time. */
function reauthenticate(): Promise<void> {
  if (pendingReauthentication) return pendingReauthentication.promise;
  const handler = reauthenticationHandler;
  if (!handler) return Promise.reject(new ReauthenticationCancelled());

  let reject: (error: unknown) => void = () => undefined;
  // Not tied to any request's signal: aborting one request must not close the dialog.
  const controller = new AbortController();
  const promise = new Promise<void>((resolvePromise, rejectPromise) => {
    reject = rejectPromise;
    Promise.resolve()
      .then(() => handler(controller.signal))
      .then(resolvePromise, rejectPromise);
  });
  const pending = { promise, reject, controller };
  pendingReauthentication = pending;
  const settle = () => {
    if (pendingReauthentication === pending) pendingReauthentication = null;
  };
  promise.then(settle, settle);
  return promise;
}

function sessionEnded(reason: UnauthenticatedReason): void {
  // Before eraseToken, which would reject it as a cancellation instead.
  cancelPendingReauthentication(new ApiError({ status: 401, code: "not_authenticated" }));
  eraseToken();
  for (const listener of [...unauthenticatedListeners]) {
    // One broken listener must neither stop the others (the cache clear, the redirect) nor
    // replace the error the request rejects with.
    try {
      listener(reason);
    } catch (listenerError) {
      console.error("An unauthenticated listener failed", listenerError);
    }
  }
}

// --- Responses --------------------------------------------------------------------------------

interface ErrorBody {
  error?: { code?: unknown; reason?: unknown };
  detail?: unknown;
}

const MACHINE_CODE = /^[a-z][a-z0-9_]{0,63}$/;

async function toApiError(response: Response): Promise<ApiError> {
  let body: ErrorBody | null;
  try {
    body = (await response.json()) as ErrorBody | null;
  } catch {
    body = null;
  }
  let code = "unknown";
  let reason: string | undefined;
  if (body && typeof body === "object") {
    if (body.error && typeof body.error.code === "string") {
      code = body.error.code;
      // A machine code (`too_short`, `not_json`), never free text from the server.
      if (typeof body.error.reason === "string" && MACHINE_CODE.test(body.error.reason)) {
        reason = body.error.reason;
      }
    } else if (response.status === 422 && Array.isArray(body.detail)) {
      code = "validation_error";
    }
  }
  const retryAfter = response.headers.get("Retry-After");
  const retryAfterSeconds =
    retryAfter !== null && /^\d+$/.test(retryAfter.trim()) ? Number(retryAfter.trim()) : undefined;
  return new ApiError({ status: response.status, code, reason, retryAfterSeconds });
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (text === "") return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    // JSON.parse quotes part of the text in its message; that must not reach error reports.
    throw new ApiError({ status: response.status, code: "invalid_response" });
  }
}

const URL_BASE = "http://origin.invalid";

function pathOf(url: string): string {
  return new URL(url, URL_BASE).pathname;
}

/**
 * Only same-origin API paths that the browser will send exactly as written. Path parameters come
 * from the address bar (react-router decodes `%2F` in them), so `..%2Fmembers%2Fx` in a project
 * id would otherwise turn "delete project" into "remove member", with a valid CSRF token. A
 * path that `URL` changes differs from the raw one and is refused: dot segments, `%2e`, a
 * backslash (becomes `/`), whitespace and control characters (encoded or stripped), `#` (cuts
 * the path). Encoded slashes and backslashes are refused too: the server decodes them before
 * routing. Empty segments are refused for proxies that merge slashes. Each rule has a row in the
 * URL table of fetcher.test.ts, and each check here fails that table when removed.
 * `?` inside a parameter cannot be told from a real query string here; encoding parameters
 * and validating route ids (screens) close that.
 */
function assertApiUrl(url: string): void {
  const rawPath = url.split("?", 1)[0] ?? "";
  const safe =
    url.startsWith("/api/") &&
    !/%(2f|5c)/i.test(rawPath) &&
    // Empty segments: a proxy that merges slashes would route them elsewhere.
    !rawPath.includes("//") &&
    !rawPath.endsWith("/") &&
    pathOf(url) === rawPath;
  if (!safe) throw new UnsafeRequestUrl();
}

interface SessionShape {
  csrf_token: string;
  user: { id: string };
}

function isSessionOut(value: unknown): value is SessionShape {
  if (typeof value !== "object" || value === null) return false;
  const { csrf_token: token, user } = value as { csrf_token?: unknown; user?: unknown };
  return (
    typeof token === "string" &&
    typeof user === "object" &&
    user !== null &&
    typeof (user as { id?: unknown }).id === "string"
  );
}

/** Token bookkeeping for a 2xx response. */
function afterSuccess(method: string, path: string, sentGeneration: number, body: unknown): void {
  if (
    method === "POST" &&
    (path === getLoginUrl() || path === getAcceptInvitationNewAccountUrl())
  ) {
    // This response carries the cookie the browser holds from now on, whatever was in flight.
    if (isSessionOut(body)) {
      // A dialog opened for the previous identity has nothing left to confirm.
      cancelPendingReauthentication(new ReauthenticationCancelled());
      csrfToken = body.csrf_token;
      currentSessionId = null;
      currentUserId = body.user.id;
      generation += 1;
    }
    return;
  }
  if (sentGeneration !== generation) return;
  if (method === "GET" && path === getGetSessionUrl()) {
    if (!isSessionOut(body)) return;
    if (currentUserId !== null && body.user.id !== currentUserId) {
      sessionEnded("identity_changed");
      throw new IdentityChanged();
    }
    currentUserId = body.user.id;
    csrfToken = body.csrf_token;
  } else if (method === "GET" && path === getListSessionsUrl()) {
    if (Array.isArray(body)) {
      const current = (body as { id?: unknown; current?: unknown }[]).find(
        (s) => s.current === true,
      );
      if (current && typeof current.id === "string") currentSessionId = current.id;
    }
  } else if (method === "POST" && path === getLogoutUrl()) {
    eraseToken();
  } else if (
    method === "DELETE" &&
    currentSessionId !== null &&
    path === getRevokeSessionUrl(currentSessionId)
  ) {
    // The server cleared the cookie: this tab is signed out.
    eraseToken();
  }
}

/**
 * The 401 rule (one for the whole app):
 * - `invalid_credentials`: a wrong password, an ordinary error; the session (if any) is intact;
 * - anything else while a token is held: the session expired; erase the token, reject pending
 *   re-authentication and emit `unauthenticated`;
 * - anything else without a token: a guest; no event.
 */
function after401(error: ApiError, sentGeneration: number): void {
  if (error.code === "invalid_credentials") return;
  if (sentGeneration !== generation || csrfToken === null) return;
  sessionEnded("session_expired");
}

// --- The wrapper ------------------------------------------------------------------------------

// An operation can outlive a session lookup. The server verifies the original token
// against the cookie, even if a different tab signs back in as the same user.
const boundSessions = new WeakMap<object, { generation: number; token: string | null }>();

type ApiRequestInit = RequestInit & {
  /** Share only between the calls of a single operation with CSRF replay disabled. */
  csrfScope?: object;
  /** Sensitive writes can keep the starting session’s CSRF token for the entire request. */
  retryCsrf?: false;
};

export async function apiFetch<T>(url: string, options: ApiRequestInit): Promise<T> {
  const { body, retryCsrf, csrfScope, ...requestOptions } = options;
  const method = (requestOptions.method ?? "GET").toUpperCase();
  if (body !== undefined && body !== null && typeof body !== "string") {
    // A repeated request sends the same body again; only a string can be sent twice.
    throw new TypeError("apiFetch sends string bodies only");
  }
  assertApiUrl(url);
  const path = pathOf(url);
  let csrfRefreshed = false;
  let reauthenticated = false;
  // A repeat runs only under the identity the request was built for: a sign-in, sign-out or
  // expiry while it waited for a fresh token or for the dialog ends it with the original error.
  const startGeneration = generation;
  let startToken = csrfToken;
  if (csrfScope && retryCsrf === false) {
    const bound = boundSessions.get(csrfScope);
    if (bound) {
      if (bound.generation !== generation) throw new IdentityChanged();
      startToken = bound.token;
    } else {
      boundSessions.set(csrfScope, { generation, token: startToken });
    }
  }

  for (;;) {
    const headers = new Headers(options.headers);
    headers.delete("X-CSRF-Token");
    const token = retryCsrf === false ? startToken : csrfToken;
    if (!SAFE_METHODS.has(method) && token !== null) {
      headers.set("X-CSRF-Token", token);
    }
    const sentGeneration = generation;
    const sentUserId = currentUserId;
    const response = await fetch(url, {
      ...requestOptions,
      method,
      headers,
      body,
      credentials: "same-origin",
      // No route answers 3xx; only FastAPI's redirect_slashes does (307 for a path with a stray
      // trailing slash, which generated URLs never have). Following a redirect would carry
      // X-CSRF-Token to wherever it points.
      redirect: "error",
    });

    if (response.ok) {
      const data = await readBody(response);
      afterSuccess(method, path, sentGeneration, data);
      return data as T;
    }

    const error = await toApiError(response);
    if (response.status === 401) {
      after401(error, sentGeneration);
      throw error;
    }
    if (
      response.status === 403 &&
      error.code === "csrf_invalid" &&
      !csrfRefreshed &&
      retryCsrf !== false
    ) {
      csrfRefreshed = true;
      // Through the wrapper: a 401 here is the expired-session case and is handled as such.
      try {
        await apiFetch(getGetSessionUrl(), { method: "GET" });
      } catch (refreshError) {
        // The cookie now belongs to someone else: the request was built for the old user.
        if (refreshError instanceof IdentityChanged) throw error;
        throw refreshError;
      }
      // Repeat only for the user the request was built for: known when it was sent and still
      // the same now. A request sent without a known user (no token yet, or right after an
      // identity change) is not repeated, whoever the refresh found.
      if (generation !== startGeneration || sentUserId === null || currentUserId !== sentUserId) {
        throw error;
      }
      continue;
    }
    if (response.status === 403 && error.code === "reauthentication_required" && !reauthenticated) {
      reauthenticated = true;
      await waitForReauthentication(options.signal);
      if (generation !== startGeneration) throw error;
      continue;
    }
    throw error;
  }
}

/** Test-only: forget the token, listeners and any pending re-authentication. */
export function resetFetcherForTests(): void {
  csrfToken = null;
  currentSessionId = null;
  currentUserId = null;
  generation = 0;
  unauthenticatedListeners.clear();
  reauthenticationHandler = null;
  pendingReauthentication = null;
}
