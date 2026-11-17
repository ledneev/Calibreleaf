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

/**
 * A link from `POST /invitations`, accepted only if the invitation page would accept it: path
 * `/invite` and a token of the API's shape in the fragment, read by the same tokenFromHash.
 * Returns the link as it came, or null. The origin is not checked (open question for the human:
 * the server builds the link from `allowed_origin`, which in dev may differ from the page's).
 */
export function checkedInviteLink(link: string): string | null {
  let url: URL;
  try {
    url = new URL(link);
  } catch {
    return null;
  }
  if (url.pathname !== INVITE_PATH || url.search !== "") return null;
  return tokenFromHash(url.hash) === null ? null : link;
}
