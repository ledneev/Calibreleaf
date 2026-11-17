import { lengthProblem, passwordHint, passwordLength } from "./password";

const POLICY = { min_length: 12, max_length: 128 };
// Built from code points: an emoji typed into a string literal is easy to get wrong.
const EMOJI = String.fromCodePoint(0x1f600); // one code point, two UTF-16 units
const E_ACUTE = "e" + String.fromCodePoint(0x0301); // two code points, not normalized

test("the characters really are what the names say", () => {
  expect(EMOJI.length).toBe(2);
  expect(E_ACUTE.length).toBe(2);
});

test("counts code points, as the server does", () => {
  expect(passwordLength(EMOJI.repeat(12))).toBe(12);
  expect(passwordLength(E_ACUTE)).toBe(2);
  expect(passwordLength("")).toBe(0);
});

test.each([
  ["11 emoji (22 UTF-16 units)", EMOJI.repeat(11), "too_short"],
  ["12 emoji", EMOJI.repeat(12), null],
  ["128 emoji (256 UTF-16 units)", EMOJI.repeat(128), null],
  ["129 emoji", EMOJI.repeat(129), "too_long"],
  ["11 ASCII", "a".repeat(11), "too_short"],
  ["12 ASCII", "a".repeat(12), null],
  ["128 ASCII", "a".repeat(128), null],
  ["129 ASCII", "a".repeat(129), "too_long"],
  ["spaces count, nothing is trimmed", " ".repeat(12), null],
])("%s", (_name, value, expected) => {
  expect(lengthProblem(value, POLICY)).toBe(expected);
});

test("the hint takes its numbers from the policy", () => {
  expect(passwordHint({ min_length: 14, max_length: 64 })).toBe(
    "Use 14 to 64 characters. Very common passwords are not accepted.",
  );
});
