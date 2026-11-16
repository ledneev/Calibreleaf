import type { MyOrganization } from "api-client";
import { createContext, use } from "react";

// The organization of the current page, from GET /api/orgs/{orgId} (decision Р-2b-2): its id,
// name and the user's role in it. The membership guard provides it
// (`<OrgContext value={org}>`); every page under /orgs/:orgId reads it here, so the role has
// one source (plan review L5).

export const OrgContext = createContext<MyOrganization | null>(null);

/** The current organization; only inside the membership guard. */
export function useOrg(): MyOrganization {
  const org = use(OrgContext);
  if (org === null) throw new Error("useOrg() outside the organization guard");
  return org;
}
