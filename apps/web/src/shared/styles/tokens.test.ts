import {
  contrastRatio,
  mix,
  parseColor,
  parseThemeTokens,
  type Rgba,
  type Theme,
} from "@/shared/lib/contrast";
import css from "./tokens.css?raw";

/*
 * Contrast of every token pair in both themes (ADR-0006, docs/frontend-rules.md).
 * Text pairs need 4.5:1 (WCAG 1.4.3), non-text pairs 3:1 (WCAG 1.4.11).
 * If a pair fails, change the token, never this test.
 */

const TEXT = ["foreground", "muted-foreground", "primary-text", "destructive"];
const SURFACES = [
  "background",
  "card",
  "muted",
  "primary-subtle",
  "destructive-subtle",
  "best-row",
];

type Pair = { fg: string; bg: string; min: number; why: string };

const PAIRS: Pair[] = [
  ...TEXT.flatMap((fg) => SURFACES.map((bg) => ({ fg, bg, min: 4.5, why: "text on a surface" }))),
  { fg: "primary-foreground", bg: "primary", min: 4.5, why: "primary button" },
  { fg: "destructive-foreground", bg: "destructive", min: 4.5, why: "destructive button" },
  { fg: "highlight-foreground", bg: "highlight", min: 4.5, why: "best-value pill" },
  ...["background", "card"].flatMap((bg) => [
    { fg: "input", bg, min: 3, why: "input border" },
    { fg: "ring", bg, min: 3, why: "focus ring" },
    { fg: "destructive", bg, min: 3, why: "invalid input border" },
  ]),
  { fg: "primary", bg: "muted", min: 3, why: "passing quality bar on its track" },
  { fg: "muted-foreground", bg: "muted", min: 3, why: "failing quality bar on its track" },
];

/** Color tokens that are never a foreground or background of a checked pair, and why. */
const EXEMPT: Record<string, string> = {
  border: "decorative hairline between areas that already differ by content",
  skeleton: "decorative loading placeholder, announced with aria-busy",
  overlay: "translucent dialog backdrop, the dialog itself is checked as card",
  "shadow-ambient": "shadow color",
  "shadow-key": "shadow color",
};

const tokens = parseThemeTokens(css);

/** The best-value row mix as declared in tokens.css, so the test follows the stylesheet. */
const BEST_ROW =
  /--best-row:\s*color-mix\(in srgb, var\(--([a-z-]+)\) (\d+)%, var\(--([a-z-]+)\)\);/.exec(css);

function color(theme: Theme, name: string): Rgba {
  if (name === "best-row") {
    if (!BEST_ROW?.[1] || !BEST_ROW[2] || !BEST_ROW[3]) throw new Error("--best-row not found");
    return mix(color(theme, BEST_ROW[1]), color(theme, BEST_ROW[3]), Number(BEST_ROW[2]) / 100);
  }
  const value = tokens[theme][name];
  if (value === undefined) throw new Error(`--${name} is not a light-dark() token`);
  return parseColor(value);
}

test("tokens.css declares the same tokens for both themes", () => {
  expect(Object.keys(tokens.light).length).toBeGreaterThan(15);
  expect(Object.keys(tokens.dark)).toEqual(Object.keys(tokens.light));
});

test("every color token is checked or exempt with a reason", () => {
  const used = new Set(PAIRS.flatMap((p) => [p.fg, p.bg]));
  const unchecked = Object.keys(tokens.light).filter(
    (name) => !used.has(name) && !(name in EXEMPT),
  );
  expect(unchecked).toEqual([]);
  // An exemption for a token that no longer exists is stale.
  expect(Object.keys(EXEMPT).filter((name) => !(name in tokens.light))).toEqual([]);
});

describe.each<Theme>(["light", "dark"])("%s theme", (theme) => {
  test.each(PAIRS)("$fg on $bg ($why) reaches $min:1", ({ fg, bg, min }) => {
    const ratio = contrastRatio(color(theme, fg), color(theme, bg));
    expect(ratio, `${theme}: --${fg} on --${bg} is ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(
      min,
    );
  });
});
