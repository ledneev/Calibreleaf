import type { Role } from "api-client";

// What the projects page offers, mirroring services/projects.py `can_modify`: the author or an
// admin/owner renames and deletes a project. A member deleting their own project may still be
// refused when it holds someone else's dataset (project_has_foreign_datasets): only the server
// knows that, so the action is offered and the refusal explained.

export function canModifyProject(
  role: Role,
  createdBy: string | null,
  me: string | undefined,
): boolean {
  return role === "admin" || role === "owner" || (me !== undefined && createdBy === me);
}
