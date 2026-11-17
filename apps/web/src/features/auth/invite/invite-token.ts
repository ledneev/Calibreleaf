/**
 * The invitation token from the URL fragment (`/invite#token=...`, services/invitations.py
 * `invite_link`). The fragment never reaches a server; the page removes it from the address at
 * once and sends the token only in POST bodies (ADR-0006, "Security on the client").
 */
export function tokenFromHash(hash: string): string | null {
  const token = new URLSearchParams(hash.replace(/^#/, "")).get("token");
  return token === null || token === "" ? null : token;
}
