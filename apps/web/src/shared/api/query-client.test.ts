import { ApiError, getGetSessionQueryKey } from "api-client";
import { QueryObserver, type QueryClient } from "@tanstack/react-query";
import { createQueryClient, SESSION_STALE_TIME_MS, shouldRetryQuery } from "./query-client";

let queryClient: QueryClient;

beforeEach(() => {
  queryClient = createQueryClient();
  vi.useFakeTimers();
});

afterEach(() => {
  queryClient.clear();
  vi.useRealTimers();
});

/** Runs one query through an observer (as a mounted hook would) and counts the calls. */
async function callsUntilSettled(error: unknown): Promise<number> {
  let calls = 0;
  const observer = new QueryObserver(queryClient, {
    queryKey: ["probe"],
    queryFn: () => {
      calls += 1;
      return Promise.reject(error instanceof Error ? error : new Error("not an error"));
    },
  });
  const unsubscribe = observer.subscribe(() => undefined);
  // Far beyond the library backoff (at most 30 s per attempt).
  await vi.advanceTimersByTimeAsync(120_000);
  unsubscribe();
  expect(observer.getCurrentResult().status).toBe("error");
  return calls;
}

const apiError = (status: number) => new ApiError({ status, code: "unknown" });

describe("query retries", () => {
  it.each([401, 403, 404, 409, 422, 429])("does not retry a %i", async (status) => {
    expect(await callsUntilSettled(apiError(status))).toBe(1);
  });

  it("retries a 503 exactly once", async () => {
    expect(await callsUntilSettled(apiError(503))).toBe(2);
  });

  it("retries a network failure exactly once", async () => {
    expect(await callsUntilSettled(new TypeError("Failed to fetch"))).toBe(2);
  });

  it("does not retry other errors, such as a broken JSON body", async () => {
    expect(await callsUntilSettled(new SyntaxError("Unexpected token"))).toBe(1);
  });

  it("stops after the first retry", () => {
    expect(shouldRetryQuery(0, apiError(500))).toBe(true);
    expect(shouldRetryQuery(1, apiError(500))).toBe(false);
  });
});

describe("defaults", () => {
  it("never retries mutations", () => {
    expect(queryClient.getDefaultOptions().mutations?.retry).toBe(0);
  });

  it("keeps the session fresh for 30 seconds and refetches it on focus", () => {
    const defaults = queryClient.getQueryDefaults(getGetSessionQueryKey());
    expect(defaults.staleTime).toBe(SESSION_STALE_TIME_MS);
    expect(SESSION_STALE_TIME_MS).toBe(30_000);
    expect(defaults.refetchOnWindowFocus).toBeUndefined();
  });
});
