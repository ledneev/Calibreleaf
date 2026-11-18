import { MutationObserver, QueryClient, QueryObserver } from "@tanstack/react-query";
import { ApiError } from "api-client";
import { createQueryClient } from "@/shared/api/query-client";
import { emptyCache, isSessionAlreadyGone } from "./session-gone";

test("isSessionAlreadyGone: a 401 ApiError only", () => {
  expect(isSessionAlreadyGone(new ApiError({ status: 401, code: "not_authenticated" }))).toBe(true);
  expect(isSessionAlreadyGone(new ApiError({ status: 403, code: "forbidden" }))).toBe(false);
  expect(isSessionAlreadyGone(new TypeError("Failed to fetch"))).toBe(false);
});

describe("emptyCache", () => {
  function seeded() {
    const queryClient = new QueryClient();
    for (const key of ["/session", "/observed", "/unobserved"]) {
      queryClient.setQueryData([key], { secret: key });
    }
    // A mounted component's observer, without fetching.
    const observer = new QueryObserver(queryClient, { queryKey: ["/observed"], enabled: false });
    const unsubscribe = observer.subscribe(() => undefined);
    return { queryClient, unsubscribe };
  }

  test("removes unobserved queries, resets observed ones, keeps the excepted one", () => {
    const { queryClient, unsubscribe } = seeded();
    emptyCache(queryClient, { except: ["/session"] });

    const cache = queryClient.getQueryCache();
    expect(cache.find({ queryKey: ["/unobserved"] })).toBeUndefined();
    // Still there (its observer would rebuild a removed one), but empty.
    const observed = cache.find({ queryKey: ["/observed"] });
    expect(observed).toBeDefined();
    expect(observed?.state.data).toBeUndefined();
    expect(queryClient.getQueryData(["/session"])).toEqual({ secret: "/session" });
    unsubscribe();
  });

  test("without except, nothing keeps its data", () => {
    const { queryClient, unsubscribe } = seeded();
    emptyCache(queryClient);
    const data = queryClient
      .getQueryCache()
      .getAll()
      .map((query) => query.state.data);
    expect(data.filter((d) => d !== undefined)).toEqual([]);
    unsubscribe();
  });
});

describe("emptyCache and the mutation cache (security review INFO-4)", () => {
  const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

  /** A mutation as a hook would leave it if it forgot gcTime 0 and reset(): data kept. */
  async function finishedMutation(queryClient: QueryClient, gcTime?: number) {
    const mutation = queryClient
      .getMutationCache()
      // No gcTime key at all unless given: an explicit undefined would override the default.
      .build(queryClient, {
        mutationFn: () => Promise.resolve({ secret: "data" }),
        ...(gcTime === undefined ? {} : { gcTime }),
      });
    await mutation.execute(undefined);
    return mutation;
  }

  test("the client's default gcTime 0 drops a finished mutation nobody observes", async () => {
    const queryClient = createQueryClient();
    await finishedMutation(queryClient);
    await settle();
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("removes a finished, unobserved mutation even with a long gcTime", async () => {
    const queryClient = createQueryClient();
    await finishedMutation(queryClient, 300_000);
    expect(queryClient.getMutationCache().getAll()).toHaveLength(1);
    emptyCache(queryClient);
    expect(queryClient.getMutationCache().getAll()).toEqual([]);
  });

  test("keeps a pending mutation and one a mounted component observes", async () => {
    const queryClient = createQueryClient();
    let finish: () => void = () => undefined;
    const pending = queryClient.getMutationCache().build(queryClient, {
      mutationFn: () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
      gcTime: 300_000,
    });
    const running = pending.execute(undefined);

    const observer = new MutationObserver(queryClient, {
      mutationFn: () => Promise.resolve({ secret: "shown" }),
      gcTime: 300_000,
    });
    const unsubscribe = observer.subscribe(() => undefined);
    await observer.mutate(undefined);

    emptyCache(queryClient);
    const left = queryClient.getMutationCache().getAll();
    expect(left).toContain(pending);
    expect(left.map((m) => m.state.data)).toContainEqual({ secret: "shown" });

    unsubscribe();
    finish();
    await running;
  });
});

test("the observer count does not drift: a repeated observerRemoved does not make an observed mutation look unobserved", async () => {
  const queryClient = createQueryClient();
  const observer = new MutationObserver(queryClient, {
    mutationFn: () => Promise.resolve({ secret: "shown" }),
    gcTime: 300_000,
  });
  const unsubscribe = observer.subscribe(() => undefined);
  await observer.mutate(undefined);
  const [mutation] = queryClient.getMutationCache().getAll();
  if (mutation === undefined) throw new Error("no mutation");
  // query-core's removeObserver announces observerRemoved even for an observer it does not hold
  // (src/mutation.ts:217-227 of 5.107.1); addObserver announces only a new one.
  mutation.removeObserver(observer);
  mutation.removeObserver(observer);
  mutation.addObserver(observer);

  emptyCache(queryClient);
  expect(queryClient.getMutationCache().getAll()).toContain(mutation);
  unsubscribe();
});
