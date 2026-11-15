import { mix, parseColor, parseThemeTokens, type Rgba, type Theme } from "@/shared/lib/contrast";
import css from "./tokens.css?raw";

/*
 * Token pairs whose contrast tokens.test.ts checks in both themes (ADR-0006).
 * Text pairs need 4.5:1 (WCAG 1.4.3), non-text pairs 3:1 (WCAG 1.4.11).
 * The styleguide shows the same list with the measured ratios.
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

export type TokenPair = { fg: string; bg: string; min: number; why: string };

export const TOKEN_PAIRS: readonly TokenPair[] = [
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
export const EXEMPT_TOKENS: Readonly<Record<string, string>> = {
  border: "decorative hairline between areas that already differ by content",
  skeleton: "decorative loading placeholder, announced with aria-busy",
  overlay: "translucent dialog backdrop, the dialog itself is checked as card",
  "shadow-ambient": "shadow color",
  "shadow-key": "shadow color",
};

export const themeTokens = parseThemeTokens(css);

/** The best-value row mix as declared in tokens.css, so the check follows the stylesheet. */
const BEST_ROW =
  /--best-row:\s*color-mix\(in srgb, var\(--([a-z-]+)\) (\d+)%, var\(--([a-z-]+)\)\);/.exec(css);

/** Opaque color of a token (or the computed best-value row) in one theme. */
export function tokenColor(theme: Theme, name: string): Rgba {
  if (name === "best-row") {
    if (!BEST_ROW?.[1] || !BEST_ROW[2] || !BEST_ROW[3]) throw new Error("--best-row not found");
    return mix(
      tokenColor(theme, BEST_ROW[1]),
      tokenColor(theme, BEST_ROW[3]),
      Number(BEST_ROW[2]) / 100,
    );
  }
  const value = themeTokens[theme][name];
  if (value === undefined) throw new Error(`--${name} is not a light-dark() token`);
  return parseColor(value);
}
