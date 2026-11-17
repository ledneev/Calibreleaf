import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { ApiError } from "api-client";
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
