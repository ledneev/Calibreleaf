import type { UnauthenticatedReason } from "api-client";
import { matchRoutes, type RouteObject } from "react-router";
import { SIGN_IN_PATH } from "@/shared/auth/paths";

/** The invitation page: its token comes in the URL fragment, never in the path (re-review I2). */
export const INVITE_PATH = "/invite";

/** Routes reachable without a session (decision Д3: one list). */
export const PUBLIC_ROUTES: readonly string[] = [SIGN_IN_PATH, INVITE_PATH];

// Which page a path opens is decided by react-router's own matching, not by comparing strings:
// matchRoutes decodes each segment (so /%73ign-in is /sign-in), ignores case and a trailing
// slash, and leaves a malformed encoding as it is with a warning instead of throwing. The router
// renders the page with the same function (security review F2); src/router.test.tsx checks
// that both helpers agree with the real route tree (re-review L1).
const PUBLIC_ROUTE_TABLE: RouteObject[] = PUBLIC_ROUTES.map((path) => ({ path }));
const SIGN_IN_ROUTE_TABLE: RouteObject[] = [{ path: SIGN_IN_PATH }];

export function isPublicPath(pathname: string): boolean {
  return matchRoutes(PUBLIC_ROUTE_TABLE, pathname) !== null;
}

export function isSignInPath(pathname: string): boolean {
  return matchRoutes(SIGN_IN_ROUTE_TABLE, pathname) !== null;
}

/**
 * Where to go after sign-in. `next` came from the address bar, so it is resolved the way the
 * browser would (`URL` strips tabs, turns `\` into `/`) and only a same-origin path is kept:
 * `//evil.example`, `/\evil.example`, `/.//evil.example` and `javascript:` all end at `/`.
 * The result is the normalized `pathname + search`, never the raw string; the hash is dropped.
 * Any form of `/sign-in` the router would open also ends at `/`.
 * Never decode the result: `%2F` and `%5C` stay encoded, and decoding them may yield `//host`.
 */
export function safeNext(next: string | null, origin: string): string {
  if (!next) return "/";
  let url: URL;
  try {
    url = new URL(next, origin);
  } catch {
    return "/";
  }
  if (url.origin !== origin) return "/";
  // URL removes dot segments after the host is taken, so "/.//evil.example" keeps this origin
  // but ends as "//evil.example": a protocol-relative URL anywhere outside the router
  // (security review F1). No real page starts with an empty segment.
  if (url.pathname.startsWith("//")) return "/";
  if (isSignInPath(url.pathname)) return "/";
  return url.pathname + url.search;
}

/**
 * The sign-in address the guard sends to. After `identity_changed` there is no `next`: the
 * previous user's page means nothing to the next one (edit П2); otherwise the current page.
 */
export function signInTarget(
  reason: UnauthenticatedReason | null,
  current: { pathname: string; search: string },
): { pathname: string; search: string } {
  if (reason === "identity_changed") return { pathname: SIGN_IN_PATH, search: "" };
  const next = new URLSearchParams({ next: current.pathname + current.search });
  return { pathname: SIGN_IN_PATH, search: `?${next.toString()}` };
}
