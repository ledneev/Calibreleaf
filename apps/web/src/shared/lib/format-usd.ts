/** Pydantic serializes Decimal values as strings, including exponent notation for small values. */
export function usd(value: string | null | undefined): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(value ?? "");
  if (!match) return "Unavailable";
  const [, sign, whole = "", fraction = "", exponent = "0"] = match;
  const shift = Number(exponent);
  // Only the position of the point uses a number. Bound it before allocating a string.
  if (!Number.isInteger(shift) || Math.abs(shift) > 100) return "Unavailable";
  const digits = whole + fraction;
  const point = whole.length + shift;
  const dollars =
    (point <= 0 ? "" : digits.slice(0, point).padEnd(point, "0")).replace(/^0+(?=\d)/, "") || "0";
  const cents = (point < 0 ? "0".repeat(-point) + digits : digits.slice(point))
    .replace(/0+$/, "")
    .padEnd(2, "0");
  return (sign && /[1-9]/.test(digits) ? "−" : "") + "$" + dollars + "." + cents;
}
