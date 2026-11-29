/**
 * The variables of a prompt template, the way the server reads them
 * (services/prompt_template.py, ADR-0008 section 2): `{{name}}`, a name of letters, digits and
 * _ of at most 64, not starting with a digit, no spaces inside the braces.
 */
const VARIABLE = /\{\{([A-Za-z_][A-Za-z0-9_]{0,63})\}\}/g;

export function templateVariables(template: string): string[] {
  return [...new Set(Array.from(template.matchAll(VARIABLE), (m) => m[1] as string))];
}

/** UTF-8 bytes as sent: the server counts a prompt untrimmed and unnormalized. */
export function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}
