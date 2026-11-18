import type { Role } from "api-client";

// What the members page offers, mirroring the server's rules (services/members.py
// `_check_permission`): an owner anything; an admin changes member <-> admin and removes members
// and admins, never touches an owner or grants owner; a member nothing; nobody acts on their own
// row (leaving is separate). Actions the server would refuse are not shown (decision Р-2b-13);
// if one is refused anyway (the roles changed meanwhile), the page shows the error and reloads.

const RANK: Record<Role, number> = { member: 0, admin: 1, owner: 2 };
export const ROLES: readonly Role[] = ["owner", "admin", "member"];

export interface RowActions {
  /** Roles this row can be changed to (its current role excluded); empty: no change offered. */
  roles: Role[];
  canRemove: boolean;
}

const NONE: RowActions = { roles: [], canRemove: false };

export function rowActions(actor: Role, target: Role, isSelf: boolean): RowActions {
  if (isSelf || RANK[actor] < RANK.admin) return NONE;
  if (target === "owner" && actor !== "owner") return NONE;
  return {
    roles: ROLES.filter((role) => role !== target && RANK[role] <= RANK[actor]),
    canRemove: true,
  };
}

/** Roles one may invite with: none above one's own (services/invitations.py _check_can_grant). */
export function invitableRoles(actor: Role): Role[] {
  return RANK[actor] < RANK.admin ? [] : ROLES.filter((role) => RANK[role] <= RANK[actor]);
}

/** A pending invitation one may revoke: its role is not above one's own (invitations.py revoke). */
export function canRevoke(actor: Role, invited: Role): boolean {
  return RANK[actor] >= RANK.admin && RANK[invited] <= RANK[actor];
}

export const ROLE_LABEL: Record<Role, string> = {
  owner: "Owner",
  admin: "Admin",
  member: "Member",
};
