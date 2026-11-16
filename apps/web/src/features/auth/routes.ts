import type { UnauthenticatedReason } from "api-client";

export const SIGN_IN_PATH = "/sign-in";

/** Routes reachable without a session (decision Д3: one list). */
export const PUBLIC_ROUTES: readonly string[] = [SIGN_IN_PATH];

// react-router matches paths case-insensitively and ignores a trailing slash, so `/Sign-In/`
// renders the sign-in page; the checks below compare the same way.
function normalizePath(pathname: string): string {
  return pathname.replace(/\/+$/, "").toLowerCase() || "/";
}

export function isPublicPath(pathname: string): boolean {
  return PUBLIC_ROUTES.includes(normalizePath(pathname));
}

/**
 * Where to go after sign-in. `next` came from the address bar, so it is resolved the way the
 * browser would (`URL` strips tabs, turns `\` into `/`) and only a same-origin path is kept:
 * `//evil.example`, `/\evil.example`, `/.//evil.example` and `javascript:` all end at `/`. The result is the
 * normalized `pathname + search`, never the raw string; the hash is dropped.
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
  if (normalizePath(url.pathname) === SIGN_IN_PATH) return "/";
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
