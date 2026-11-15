/*
 * Components use tokens only (ADR-0006): no hex, rgb()/hsl()/oklch() or Tailwind arbitrary
 * colors outside tokens.css. Fix a false positive by narrowing a pattern or listing the file
 * with a reason, never by dropping a pattern.
 */

const sources = import.meta.glob<string>("/src/**/*.{ts,tsx,css}", {
  query: "?raw",
  import: "default",
  eager: true,
});

/** Files allowed to contain raw colors, and why. */
const ALLOWED: Record<string, string> = {
  "/src/shared/styles/tokens.css": "the token definitions themselves",
  "/src/shared/lib/contrast.test.ts": "tests the color math with fixed sample colors",
  "/src/shared/styles/no-raw-colors.test.ts": "this file holds the patterns",
};

const PATTERNS: [string, RegExp][] = [
  ["hex color", /#[0-9a-f]{3,8}\b/i],
  ["color function", /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(/i],
  ["Tailwind arbitrary color", /-\[(?:#|rgb|hsl|oklch|color:)/i],
];

test("the scan sees the source tree", () => {
  expect(Object.keys(sources)).toContain("/src/shared/styles/tokens.css");
  expect(Object.keys(sources)).toContain("/src/main.tsx");
  // Vitest returns "" for CSS it does not process; an empty file here means the scan is blind.
  expect(
    Object.entries(sources)
      .filter(([, text]) => text.trim() === "")
      .map(([p]) => p),
  ).toEqual([]);
});

test("no raw colors outside tokens.css", () => {
  const hits: string[] = [];
  for (const [path, text] of Object.entries(sources)) {
    if (path in ALLOWED) continue;
    text.split("\n").forEach((line, i) => {
      for (const [kind, pattern] of PATTERNS) {
        if (pattern.test(line)) hits.push(`${path}:${String(i + 1)} ${kind}: ${line.trim()}`);
      }
    });
  }
  expect(hits).toEqual([]);
});
