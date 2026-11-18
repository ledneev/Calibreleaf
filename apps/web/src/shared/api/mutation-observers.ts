import type { QueryClient } from "@tanstack/react-query";

/**
 * Which observers (mounted `use*` mutation hooks) each mutation has. TanStack Query 5.107.1
 * keeps that list private (`Mutation.#observers`); its mutation cache announces every
 * `observerAdded` and `observerRemoved` to subscribers, a documented, typed event
 * (MutationCacheNotifyEvent). createQueryClient starts listening before any hook mounts.
 *
 * A set of observers, not a number: query-core announces `observerAdded` only for an observer
 * the mutation did not hold yet, but `observerRemoved` on every call, also for one it no longer
 * holds (src/mutation.ts:197-227 of 5.107.1). A counter would drift below the real number, and
 * an observed mutation could look unobserved. The set mirrors query-core's own list.
 */
const observersByClient = new WeakMap<QueryClient, WeakMap<object, Set<object>>>();

export function trackMutationObservers(queryClient: QueryClient): void {
  const perMutation = new WeakMap<object, Set<object>>();
  observersByClient.set(queryClient, perMutation);
  queryClient.getMutationCache().subscribe((event) => {
    if (event.type !== "observerAdded" && event.type !== "observerRemoved") return;
    let observers = perMutation.get(event.mutation);
    if (observers === undefined) {
      observers = new Set();
      perMutation.set(event.mutation, observers);
    }
    if (event.type === "observerAdded") observers.add(event.observer);
    else observers.delete(event.observer);
  });
}

/** Observers of a mutation, or null when this client does not track them. */
export function mutationObserverCount(queryClient: QueryClient, mutation: object): number | null {
  const perMutation = observersByClient.get(queryClient);
  return perMutation === undefined ? null : (perMutation.get(mutation)?.size ?? 0);
}
