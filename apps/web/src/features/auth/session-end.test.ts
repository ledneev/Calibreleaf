import type { UnauthenticatedReason } from "api-client";
import {
  clearSessionEnd,
  peekSessionEnd,
  recordSessionEnd,
  subscribeSessionEnd,
} from "./session-end";

test("is empty until a reason is recorded", () => {
  expect(peekSessionEnd()).toBeNull();
});

test("peek does not clear; clear does", () => {
  recordSessionEnd("session_expired");
  expect(peekSessionEnd()).toBe("session_expired");
  expect(peekSessionEnd()).toBe("session_expired");
  clearSessionEnd();
  expect(peekSessionEnd()).toBeNull();
});

test("ignores a value outside the wrapper's enumeration", () => {
  recordSessionEnd("toString" as UnauthenticatedReason);
  expect(peekSessionEnd()).toBeNull();
});

test("notifies subscribers on record and clear, not on a no-op clear", () => {
  const listener = vi.fn();
  const unsubscribe = subscribeSessionEnd(listener);
  clearSessionEnd();
  expect(listener).not.toHaveBeenCalled();
  recordSessionEnd("identity_changed");
  clearSessionEnd();
  expect(listener).toHaveBeenCalledTimes(2);
  unsubscribe();
  recordSessionEnd("session_expired");
  expect(listener).toHaveBeenCalledTimes(2);
});
