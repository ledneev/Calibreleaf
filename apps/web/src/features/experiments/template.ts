/**
 * The variables of a prompt template, the way the server reads them
 * (services/prompt_template.py, ADR-0008 section 2): `{{name}}`, a name of letters, digits and
 * _ of at most 64, not starting with a digit, no spaces inside the braces.
 */
const VARIABLE = /\{\{([A-Za-z_][A-Za-z0-9_]{0,63})\}\}/g;

export function templateVariables(template: string): string[] {
  return [...new Set(Array.from(template.matchAll(VARIABLE), (m) => m[1] as string))];
}

export function fieldSummary(names: string[]) {
  return names.length ? "Uses " + names.join(", ") + "." : "No dataset fields used.";
}

/** A column must occupy the entire variable name, including at the length boundary. */
export function canReference(column: string): boolean {
  return templateVariables("{{" + column + "}}")[0] === column;
}

/** A double opening brace in a single literal span survives one-pass substitution. */
export function hasLiteralOpenBraces(template: string): boolean {
  let start = 0;
  for (const match of template.matchAll(VARIABLE)) {
    if (template.slice(start, match.index).includes("{{")) return true;
    start = match.index + match[0].length;
  }
  return template.includes("{{", start);
}

/** UTF-8 bytes as sent: the server counts a prompt untrimmed and unnormalized. */
export function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}
