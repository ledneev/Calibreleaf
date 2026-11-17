import "@testing-library/jest-dom/vitest";
import { focusManager } from "@tanstack/react-query";
import { resetFetcherForTests } from "api-client/testing";
import { clearSessionEnd } from "@/features/auth/session-end";
import { clearReauthWindow } from "@/shared/auth/reauth-deadline";
import { server, startServer, takeUnhandledRequests } from "@/test/msw-server";

beforeAll(() => {
  startServer();
});
afterEach(() => {
  server.resetHandlers();
  // The wrapper keeps the CSRF token and listeners in module memory; no test may see another's.
  resetFetcherForTests();
  // The same for the session-end reason and the focus state tests set.
  clearSessionEnd();
  clearReauthWindow();
  focusManager.setFocused(undefined);
  // The theme choice lives in localStorage and on <html>, both shared by every test of a file.
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  const unhandled = takeUnhandledRequests();
  if (unhandled.length > 0) {
    throw new Error(`Requests without an MSW handler: ${unhandled.join(", ")}`);
  }
});
afterAll(() => {
  server.close();
});

// jsdom lacks a few browser APIs that Radix primitives call (menus, popper positioning).
// Stubs only, no behaviour: tests assert roles, focus and keyboard handling, not layout.
class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
if (!("ResizeObserver" in globalThis)) globalThis.ResizeObserver = ResizeObserverStub;

const proto = HTMLElement.prototype as Partial<HTMLElement>;
proto.hasPointerCapture ??= () => false;
proto.releasePointerCapture ??= () => undefined;
proto.scrollIntoView ??= () => undefined;
