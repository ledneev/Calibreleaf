import type { QueryClient } from "@tanstack/react-query";

/**
 * How many observers (mounted `use*` mutation hooks) each mutation has. TanStack Query 5.107.1
 * keeps that count private (`Mutation.#observers`); its mutation cache announces every
 * `observerAdded` and `observerRemoved` to subscribers, a documented, typed event
 * (MutationCacheNotifyEvent). createQueryClient starts the count before any hook mounts.
 */
const counts = new WeakMap<QueryClient, WeakMap<object, number>>();

export function trackMutationObservers(queryClient: QueryClient): void {
  const perMutation = new WeakMap<object, number>();
  counts.set(queryClient, perMutation);
  queryClient.getMutationCache().subscribe((event) => {
    if (event.type !== "observerAdded" && event.type !== "observerRemoved") return;
    const now = perMutation.get(event.mutation) ?? 0;
    perMutation.set(event.mutation, now + (event.type === "observerAdded" ? 1 : -1));
  });
}

/** Observers of a mutation, or null when this client does not count them. */
export function mutationObserverCount(queryClient: QueryClient, mutation: object): number | null {
  const perMutation = counts.get(queryClient);
  return perMutation === undefined ? null : (perMutation.get(mutation) ?? 0);
}
