import { tokenFromHash } from "./invite-token";

test.each([
  ["#token=abc", "abc"],
  ["#token=a%2Bb", "a+b"],
  ["#x=1&token=abc", "abc"],
  ["#token=", null],
  ["#", null],
  ["", null],
  ["#tok=abc", null],
])("%j gives %j", (hash, token) => {
  expect(tokenFromHash(hash)).toBe(token);
});
