import type { QueryClient } from "@tanstack/react-query";

/**
 * Drops everything cached about one organization (its own query and every list under it) after
 * the user left it. A query a mounted component still observes is reset, not removed: a removed
 * one would be rebuilt on that component's next render and asked again (ADR-0006, "The
 * organization guard"). Keys are single strings (`/api/orgs/{id}`, `/api/orgs/{id}/members`), so
 * prefix matching on the query key would not find them; this matches the string.
 */
export function forgetOrganization(queryClient: QueryClient, orgId: string): void {
  const own = `/api/orgs/${orgId}`;
  const cache = queryClient.getQueryCache();
  for (const query of cache.getAll()) {
    const [first] = query.queryKey;
    if (typeof first !== "string" || (first !== own && !first.startsWith(`${own}/`))) continue;
    if (query.getObserversCount() === 0) cache.remove(query);
    else query.reset();
  }
}
