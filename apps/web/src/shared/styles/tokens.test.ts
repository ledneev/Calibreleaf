import { contrastRatio, type Theme } from "@/shared/lib/contrast";
import { EXEMPT_TOKENS, TOKEN_PAIRS, themeTokens, tokenColor } from "./token-pairs";
import css from "./tokens.css?raw";

/** The declarations of the first rule with exactly this selector. */
function rule(selector: string): string {
  const start = css.indexOf(`${selector} {`);
  if (start === -1) return "";
  return css.slice(start, css.indexOf("}", start));
}

test("the System theme is CSS alone: :root follows the OS, data-theme overrides it", () => {
  // No attribute means System (shared/theme): color-scheme and light-dark() then follow the OS
  // live, so no JS listener for a change of the system theme is needed.
  expect(rule(":root")).toContain("color-scheme: light dark;");
  expect(rule(':root[data-theme="light"]')).toContain("color-scheme: light;");
  expect(rule(':root[data-theme="dark"]')).toContain("color-scheme: dark;");
});

/*
 * Contrast of every token pair in both themes (ADR-0006, docs/frontend-rules.md).
 * If a pair fails, change the token, never the pairs or this test.
 */

test("tokens.css declares the same tokens for both themes", () => {
  expect(Object.keys(themeTokens.light).length).toBeGreaterThan(15);
  expect(Object.keys(themeTokens.dark)).toEqual(Object.keys(themeTokens.light));
});

test("every color token is checked or exempt with a reason", () => {
  const used = new Set(TOKEN_PAIRS.flatMap((p) => [p.fg, p.bg]));
  const unchecked = Object.keys(themeTokens.light).filter(
    (name) => !used.has(name) && !(name in EXEMPT_TOKENS),
  );
  expect(unchecked).toEqual([]);
  // An exemption for a token that no longer exists is stale.
  expect(Object.keys(EXEMPT_TOKENS).filter((name) => !(name in themeTokens.light))).toEqual([]);
});

describe.each<Theme>(["light", "dark"])("%s theme", (theme) => {
  test.each(TOKEN_PAIRS)("$fg on $bg ($why) reaches $min:1", ({ fg, bg, min }) => {
    const ratio = contrastRatio(tokenColor(theme, fg), tokenColor(theme, bg));
    expect(ratio, `${theme}: --${fg} on --${bg} is ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(
      min,
    );
  });
});
