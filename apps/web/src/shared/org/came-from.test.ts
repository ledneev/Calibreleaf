import { cameFromOrg, cameFromState } from "./came-from";

const ID = "0a000000-0000-4000-8000-00000000000a";

test("only a canonical organization id goes into the state", () => {
  expect(cameFromState(ID)).toEqual({ cameFromOrg: ID });
  expect(cameFromState(undefined)).toBeUndefined();
  expect(cameFromState(ID.toUpperCase())).toBeUndefined();
});

test.each([
  null,
  undefined,
  "x",
  1,
  {},
  { cameFromOrg: 1 },
  { cameFromOrg: "../admin" },
  { cameFromOrg: ID.toUpperCase() },
])("history state %j is not trusted", (state) => {
  expect(cameFromOrg(state)).toBeNull();
});

test("a canonical id is read back", () => {
  expect(cameFromOrg({ cameFromOrg: ID })).toBe(ID);
});
