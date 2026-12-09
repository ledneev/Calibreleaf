export function usage(value: number | null | undefined) {
  return value == null ? "Unavailable" : String(value);
}
