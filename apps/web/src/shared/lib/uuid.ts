// The form the API writes ids in (Python's str(UUID)): lower-case hex, 8-4-4-4-12. An id from
// the URL is used as a query key and compared with ids from responses, so another spelling of
// the same UUID (upper case, braces, no dashes) is refused rather than normalized: it would make
// a second cache entry and a navigation that never looks current.
const CANONICAL_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function isCanonicalUuid(value: string | undefined): value is string {
  return value !== undefined && CANONICAL_UUID.test(value);
}
