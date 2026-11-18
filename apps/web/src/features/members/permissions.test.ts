import type { Role } from "api-client";
import { canInvite, canRevoke, rowActions } from "./permissions";

// The server's matrix (services/members.py), row by row.
test.each<[Role, Role, boolean, Role[], boolean]>([
  // actor, target, self, roles offered, remove offered
  ["owner", "owner", false, ["admin", "member"], true],
  ["owner", "admin", false, ["owner", "member"], true],
  ["owner", "member", false, ["owner", "admin"], true],
  ["admin", "owner", false, [], false],
  ["admin", "admin", false, ["member"], true],
  ["admin", "member", false, ["admin"], true],
  ["member", "owner", false, [], false],
  ["member", "admin", false, [], false],
  ["member", "member", false, [], false],
  ["owner", "owner", true, [], false],
  ["admin", "admin", true, [], false],
])("%s acting on %s (self: %s)", (actor, target, self, roles, canRemove) => {
  expect(rowActions(actor, target, self)).toEqual({ roles, canRemove });
});

test.each<[Role, boolean]>([
  ["owner", true],
  ["admin", true],
  ["member", false],
])("%s may invite: %s", (actor, ok) => {
  expect(canInvite(actor)).toBe(ok);
});

test.each<[Role, Role, boolean]>([
  ["owner", "owner", true],
  ["admin", "owner", false],
  ["admin", "admin", true],
  ["admin", "member", true],
  ["member", "member", false],
])("%s may revoke a %s invitation: %s", (actor, invited, ok) => {
  expect(canRevoke(actor, invited)).toBe(ok);
});
