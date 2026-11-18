import { normalizedText, textProblem } from "./text-limit";

const LIMIT = { max_chars: 3, max_bytes: 6 };

describe("textProblem", () => {
  test("counts code points, not UTF-16 units", () => {
    // Three emoji are six UTF-16 units but three code points; 12 bytes though.
    expect(textProblem("abc", LIMIT, { required: true })).toBeNull();
    expect(textProblem("abcd", LIMIT, { required: true })).toBe("too_long");
    expect(textProblem("😀", { max_chars: 1, max_bytes: 4 }, { required: true })).toBeNull();
  });

  test("counts UTF-8 bytes", () => {
    // Three Cyrillic letters: three code points, six bytes.
    expect(textProblem("абв", LIMIT, { required: true })).toBeNull();
    expect(textProblem("абв", { max_chars: 3, max_bytes: 5 }, { required: true })).toBe("too_long");
  });

  test("normalizes to NFC and trims before counting", () => {
    // "e" + combining acute (two code points) is one code point after NFC.
    const decomposed = "e" + String.fromCodePoint(0x301);
    expect(normalizedText(`  ${decomposed} `)).toBe(String.fromCodePoint(0xe9));
    expect(textProblem(`  ${decomposed.repeat(3)}  `, LIMIT, { required: true })).toBeNull();
    expect(textProblem(decomposed.repeat(4), LIMIT, { required: true })).toBe("too_long");
  });

  test("an empty value is a problem only when required", () => {
    expect(textProblem("   ", LIMIT, { required: true })).toBe("empty");
    expect(textProblem("   ", LIMIT, { required: false })).toBeNull();
  });

  test("without limits only emptiness is checked (the server decides)", () => {
    expect(textProblem("a".repeat(1000), undefined, { required: true })).toBeNull();
  });
});
