import { isCanonicalUuid } from "./uuid";

const ID = "0b9e4a6c-1d2f-4e3a-9b8c-7d6e5f4a3b2c";

test.each([ID, "00000000-0000-0000-0000-000000000000"])("accepts %s", (value) => {
  expect(isCanonicalUuid(value)).toBe(true);
});

test.each([
  ID.toUpperCase(),
  `{${ID}}`,
  ID.replaceAll("-", ""),
  `${ID} `,
  `${ID}/x`,
  `urn:uuid:${ID}`,
  ID.slice(0, -1),
  "",
  "..",
  undefined,
])("refuses %j", (value) => {
  expect(isCanonicalUuid(value)).toBe(false);
});
