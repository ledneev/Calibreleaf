/*
 * Tailwind ships a built-in `overline` utility (text-decoration-line: overline). A custom
 * utility with that name does not replace it: both apply and a line appears above the text.
 * Overline labels use `overline-label`; the type-scale size is `text-overline`.
 */

const sources = import.meta.glob<string>("/src/**/*.{ts,tsx,css}", {
  query: "?raw",
  import: "default",
  eager: true,
});

/** Files allowed to contain the bare word, and why. */
const ALLOWED: Record<string, string> = {
  "/src/shared/lib/cn.ts": 'theme key of the font size "text-overline" for tailwind-merge',
  "/src/shared/styles/utility-names.test.ts": "this file explains the rule",
};

test("no class or utility is named plain `overline`", () => {
  const bare = /(?<![-\w])overline(?![-\w])/;
  const hits = Object.entries(sources)
    .filter(([path]) => !(path in ALLOWED))
    .flatMap(([path, text]) =>
      text
        .split("\n")
        .map((line, i) => [line, i] as const)
        .filter(([line]) => bare.test(line))
        .map(([line, i]) => `${path}:${String(i + 1)}: ${line.trim()}`),
    );
  expect(hits).toEqual([]);
});
