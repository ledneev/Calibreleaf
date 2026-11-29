import type { Role } from "api-client";

/**
 * Who may cancel a run: its author, or an admin or owner. Mirrors services/experiments.py
 * `cancel` (through projects.can_modify) and is tested row by row against it.
 */
export function canCancel(role: Role, createdBy: string | null, me: string | undefined): boolean {
  return role === "owner" || role === "admin" || (me !== undefined && createdBy === me);
}
