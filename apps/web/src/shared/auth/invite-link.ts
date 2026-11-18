import { INVITE_PATH } from "./paths";

/**
 * The invitation token from the URL fragment (`/invite#token=...`, services/invitations.py
 * `invite_link`). The fragment never reaches a server; the page removes it from the address at
 * once and sends the token only in POST bodies (ADR-0006, "Security on the client").
 *
 * Only the shape the API issues counts as a token: `secrets.token_urlsafe` characters
 * (letters, digits, `-`, `_`) and no longer than the API accepts (`TokenIn.max_length`, 128).
 * Anything else is "not valid" without a request, so a huge or odd fragment is never sent
 * (security review LOW-2 of PR-2b-2a).
 */
const TOKEN_SHAPE = /^[A-Za-z0-9_-]{1,128}$/;

export function tokenFromHash(hash: string): string | null {
  const token = new URLSearchParams(hash.replace(/^#/, "")).get("token");
  return token !== null && TOKEN_SHAPE.test(token) ? token : null;
}

/** The invitation link for an origin and a token: what the invitation page parses back. */
export function inviteLinkFor(origin: string, token: string): string {
  return `${origin}${INVITE_PATH}#${new URLSearchParams({ token }).toString()}`;
}

/**
 * A link from `POST /invitations`, accepted only if it is a web link the invitation page would
 * accept: scheme `http:` or `https:` (any case; the URL parser lower-cases it), no user name or
 * password, path `/invite`, no query, and a token of the API's shape in the fragment, read by the
 * same tokenFromHash. Returns the link rebuilt from what was checked, `<origin>/invite#token=<token>`
 * (inviteLinkFor): the origin as the URL parser normalizes it, other fragment parameters dropped,
 * never the raw string; null otherwise. Whether the origin is this page's is the caller's to show
 * (InvitationsSection warns, decision of 2026-11-17). Security review LOW-2 of PR-2b-2b.
 */
const WEB_SCHEMES = new Set(["http:", "https:"]);

export function checkedInviteLink(link: string): string | null {
  let url: URL;
  try {
    url = new URL(link);
  } catch {
    return null;
  }
  if (!WEB_SCHEMES.has(url.protocol)) return null;
  if (url.username !== "" || url.password !== "") return null;
  if (url.pathname !== INVITE_PATH || url.search !== "") return null;
  const token = tokenFromHash(url.hash);
  return token === null ? null : inviteLinkFor(url.origin, token);
}
