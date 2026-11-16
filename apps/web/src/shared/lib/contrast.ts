/** WCAG 2.x contrast helpers and a parser for the light-dark() tokens in tokens.css. */

export type Rgba = { r: number; g: number; b: number; a: number };
export type Theme = "light" | "dark";
export type ThemeTokens = Record<Theme, Record<string, string>>;

const HEX = /^#([0-9a-f]{6})$/i;
const RGBA = /^rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)$/i;

export function parseColor(value: string): Rgba {
  const hex = HEX.exec(value.trim());
  if (hex?.[1]) {
    const n = Number.parseInt(hex[1], 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255, a: 1 };
  }
  const rgba = RGBA.exec(value.trim());
  if (rgba) {
    const [, r, g, b, a] = rgba.map(Number);
    if (r !== undefined && g !== undefined && b !== undefined && a !== undefined) {
      return { r, g, b, a };
    }
  }
  throw new Error(`Unsupported color: ${value}`);
}

/** `top` at `weight` (0..1) over `bottom`, like color-mix(in srgb, top W%, bottom). */
export function mix(top: Rgba, bottom: Rgba, weight: number): Rgba {
  const channel = (t: number, b: number) => Math.round(t * weight + b * (1 - weight));
  return {
    r: channel(top.r, bottom.r),
    g: channel(top.g, bottom.g),
    b: channel(top.b, bottom.b),
    a: 1,
  };
}

function linear(channel: number): number {
  const c = channel / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance({ r, g, b }: Rgba): number {
  return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
}

export function contrastRatio(a: Rgba, b: Rgba): number {
  if (a.a !== 1 || b.a !== 1) {
    throw new Error("Contrast is defined for opaque colors only");
  }
  const [hi, lo] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05);
}

/** Splits `a, b` at the top-level comma; commas inside nested parentheses are kept. */
function splitTopLevel(args: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < args.length; i++) {
    const ch = args[i];
    if (ch === "(") depth++;
    else if (ch === ")") depth--;
    else if (ch === "," && depth === 0) {
      parts.push(args.slice(start, i).trim());
      start = i + 1;
    }
  }
  parts.push(args.slice(start).trim());
  return parts;
}

/** Reads every `--name: light-dark(<light>, <dark>);` declaration of a stylesheet. */
export function parseThemeTokens(css: string): ThemeTokens {
  const tokens: ThemeTokens = { light: {}, dark: {} };
  const declaration = /--([a-z-]+)\s*:\s*light-dark\(([^;]*)\)\s*;/g;
  for (const match of css.matchAll(declaration)) {
    const [, name, args] = match;
    if (!name || args === undefined) continue;
    const parts = splitTopLevel(args);
    const [light, dark] = parts;
    if (parts.length !== 2 || !light || !dark) {
      throw new Error(`--${name}: light-dark() needs exactly two values`);
    }
    tokens.light[name] = light;
    tokens.dark[name] = dark;
  }
  return tokens;
}
