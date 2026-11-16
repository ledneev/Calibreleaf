import { initialsFromEmail } from "./initials";

test.each([
  ["maya.chen@northwind.io", "MC"],
  ["daniel_ortiz@x.io", "DO"],
  ["a-b-c@x.io", "AB"],
  ["maya@x.io", "MA"],
  ["m@x.io", "M"],
  ["olga.ivanova@x.ru", "OI"],
  ["ünal.yilmaz@x.de", "ÜY"],
  ["@x.io", "?"],
  ["", "?"],
])("%s -> %s", (email, initials) => {
  expect(initialsFromEmail(email)).toBe(initials);
});

test("characters outside the BMP are not split in half", () => {
  expect(initialsFromEmail("\u{1D400}\u{1D401}@x.io")).toBe("\u{1D400}\u{1D401}");
});
