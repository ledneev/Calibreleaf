import { canCancel } from "./permissions";

const ME = "aaaaaaaa-0000-0000-0000-000000000001";
const OTHER = "bbbbbbbb-0000-0000-0000-000000000002";

// services/projects.py can_modify: role at least admin, or created_by == the user.
test.each([
  ["owner", OTHER, true],
  ["admin", OTHER, true],
  ["member", OTHER, false],
  ["member", ME, true],
  ["member", null, false],
  ["admin", null, true],
] as const)("%s, author %s: %s", (role, author, allowed) => {
  expect(canCancel(role, author, ME)).toBe(allowed);
});

test("no known user cannot cancel a run without an author", () => {
  expect(canCancel("member", null, undefined)).toBe(false);
});
