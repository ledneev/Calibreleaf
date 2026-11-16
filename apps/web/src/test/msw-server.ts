import { HttpNetworkFrame } from "msw/experimental";
import { setupServer } from "msw/node";

/** One MSW server for all tests. Tests add handlers with `server.use(...)`. */
export const server = setupServer();

const unhandled: string[] = [];

/**
 * Every request no handler answered. With a callback, MSW makes such a request reject with a
 * TypeError, the same as `HttpResponse.error()`, so a test of a network failure would pass on a
 * mistyped URL. test-setup.ts fails the test when this list is not empty.
 */
export function takeUnhandledRequests(): string[] {
  return unhandled.splice(0);
}

export function startServer(): void {
  server.listen({
    onUnhandledFrame({ frame }) {
      unhandled.push(
        frame instanceof HttpNetworkFrame
          ? `${frame.data.request.method} ${frame.data.request.url}`
          : `unhandled ${frame.protocol} frame`,
      );
    },
  });
}
