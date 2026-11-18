import type { TextLimit } from "api-client";

// A name or description checked the way the server counts it (validation.py, `TextLimit` docs):
// NFC-normalized and trimmed, then Unicode code points and UTF-8 bytes. `value.length` counts
// UTF-16 units, so an emoji would count twice. The server still decides: hidden or blank
// characters are refused there only.

/** The value the server will keep: NFC, surrounding whitespace stripped. */
export function normalizedText(value: string): string {
  return value.normalize("NFC").trim();
}

export type TextProblem = "empty" | "too_long";

/** What the server would refuse about this length, or null. `required` refuses an empty value. */
export function textProblem(
  value: string,
  limit: TextLimit | undefined,
  { required }: { required: boolean },
): TextProblem | null {
  const text = normalizedText(value);
  if (text === "") return required ? "empty" : null;
  if (limit === undefined) return null;
  const chars = Array.from(text).length;
  const bytes = new TextEncoder().encode(text).length;
  return chars > limit.max_chars || bytes > limit.max_bytes ? "too_long" : null;
}
