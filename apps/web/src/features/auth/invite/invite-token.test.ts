import { tokenFromHash } from "./invite-token";

const longest = "a".repeat(128);

test.each([
  ["#token=abc", "abc"],
  ["#x=1&token=abc", "abc"],
  ["#token=Ab-_09", "Ab-_09"],
  [`#token=${longest}`, longest],
  // Not the shape the API issues (security review LOW-2 of PR-2b-2a): never sent.
  [`#token=${longest}b`, null],
  ["#token=a%2Bb", null],
  ["#token=a+b", null],
  ["#token=a%20b", null],
  ["#token=%3Cscript%3E", null],
  ["#token=", null],
  ["#", null],
  ["", null],
  ["#tok=abc", null],
])("%j gives %j", (hash, token) => {
  expect(tokenFromHash(hash)).toBe(token);
});
