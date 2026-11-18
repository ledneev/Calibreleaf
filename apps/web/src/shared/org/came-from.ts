import { isCanonicalUuid } from "@/shared/lib/uuid";

/**
 * Which organization a page outside any organization (the account page) was opened from. The
 * account menu puts it into the navigation state (`navigate("/account", { state })`); the reduced
 * shell reads it back for its "Back to" link. History state is not trusted: only a canonical id
 * is taken, and the shell still checks it against the session's organizations.
 */
export type CameFromState = { cameFromOrg: string };

export function cameFromState(orgId: string | undefined): CameFromState | undefined {
  return isCanonicalUuid(orgId) ? { cameFromOrg: orgId } : undefined;
}

export function cameFromOrg(state: unknown): string | null {
  if (typeof state !== "object" || state === null || !("cameFromOrg" in state)) return null;
  const id = state.cameFromOrg;
  return typeof id === "string" && isCanonicalUuid(id) ? id : null;
}
