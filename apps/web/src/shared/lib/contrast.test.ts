import { contrastRatio, mix, parseColor, parseThemeTokens } from "./contrast";

// Raw colors are allowed in this file only: it tests the color math itself.
const black = parseColor("#000000");
const white = parseColor("#ffffff");

test("black on white is 21:1 and a color on itself is 1:1", () => {
  expect(contrastRatio(black, white)).toBeCloseTo(21, 5);
  expect(contrastRatio(white, black)).toBeCloseTo(21, 5);
  expect(contrastRatio(white, white)).toBe(1);
});

test("a known mid-grey pair matches the WCAG reference value", () => {
  // #767676 on white is the classic 4.54:1 boundary sample.
  expect(contrastRatio(parseColor("#767676"), white)).toBeCloseTo(4.54, 2);
});

test("mix works like color-mix in srgb", () => {
  expect(mix(white, black, 0.5)).toEqual({ r: 128, g: 128, b: 128, a: 1 });
  expect(mix(white, black, 0)).toEqual(black);
});

test("parseColor reads rgba and refuses other formats", () => {
  expect(parseColor("rgba(43, 38, 32, 0.38)")).toEqual({ r: 43, g: 38, b: 32, a: 0.38 });
  expect(() => parseColor("red")).toThrow("Unsupported color");
  expect(() => parseColor("#fff")).toThrow("Unsupported color");
});

test("contrast refuses translucent colors instead of guessing the backdrop", () => {
  expect(() => contrastRatio(parseColor("rgba(0, 0, 0, 0.5)"), white)).toThrow("opaque");
});

test("parseThemeTokens splits light-dark() at the top-level comma", () => {
  const css =
    ":root{--a: light-dark(#111111, #222222); --b: light-dark(rgba(1, 2, 3, 0.5), rgba(0, 0, 0, 1));}";
  expect(parseThemeTokens(css)).toEqual({
    light: { a: "#111111", b: "rgba(1, 2, 3, 0.5)" },
    dark: { a: "#222222", b: "rgba(0, 0, 0, 1)" },
  });
  expect(() => parseThemeTokens(":root{--c: light-dark(#111111);}")).toThrow("exactly two");
});
