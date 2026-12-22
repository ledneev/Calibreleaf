import { hasLiteralOpenBraces, templateVariables, utf8Bytes } from "./template";

// The same cases as apps/api/tests/test_prompt_template.py.
test("variables are unique and in first-seen order", () => {
  expect(templateVariables("{{b}} {{a}} {{b}} {{_c9}}")).toEqual(["b", "a", "_c9"]);
});

test.each(["{{ q }}", "{{9q}}", "{{q-1}}", "{{a.b}}", "{q}", `{{${"a".repeat(65)}}}`])(
  "%s is text, not a variable",
  (template) => {
    expect(templateVariables(template)).toEqual([]);
  },
);

test("a name of 64 characters is a variable", () => {
  expect(templateVariables(`{{${"a".repeat(64)}}}`)).toEqual(["a".repeat(64)]);
});

test("bytes are counted as sent, spaces included", () => {
  expect(utf8Bytes(" " + String.fromCharCode(0x451))).toBe(3);
});

test.each([
  ["", false],
  ["constant", false],
  ["{{a}}{{_b9}}{{a}}", false],
  ["{{{q}}}", false],
  ["{{" + "a".repeat(64) + "}}", false],
  ['{"outer":{"value":true}}', false],
  ["{{q}} {{user question}}", true],
  ["{{ q }}{{q}}", true],
  ["{{a}}{{customer-id}}{{b}}", true],
  ["{{вопрос}}", true],
  ["{{9q}}", true],
  ["{{" + "a".repeat(65) + "}}", true],
  ["{{unfinished", true],
  ["{{{{q}}}}", true],
] as const)("literal opening braces in %s", (source, expected) => {
  expect(hasLiteralOpenBraces(source)).toBe(expected);
});
