/**
 * Avatar initials from the local part of an e-mail address (ADR-0006: users are identified
 * by e-mail). "maya.chen@x" -> "MC", "maya@x" -> "MA", "m@x" -> "M".
 */
export function initialsFromEmail(email: string): string {
  const local = email.split("@", 1)[0] ?? "";
  const words = local.split(/[._+-]+/u).filter(Boolean);
  const letters =
    words.length >= 2
      ? [firstChar(words[0]), firstChar(words[1])]
      : Array.from(words[0] ?? "").slice(0, 2);
  return letters.join("").toLocaleUpperCase("en-US") || "?";
}

function firstChar(word: string | undefined): string {
  return Array.from(word ?? "")[0] ?? "";
}
