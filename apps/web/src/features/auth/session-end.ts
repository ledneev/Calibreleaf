import type { UnauthenticatedReason } from "api-client";

// Why this tab's session ended, kept until the sign-in page shows it (decision Р4 of PR-2a-2).
// Module memory only: not in navigation state, the URL or storage, so the reason can neither be
// forged by a link nor survive a reload. The route guard is the only one that navigates on it.

const REASONS: ReadonlySet<string> = new Set<UnauthenticatedReason>([
  "session_expired",
  "identity_changed",
]);

let reason: UnauthenticatedReason | null = null;
const listeners = new Set<() => void>();

function notify(): void {
  for (const listener of [...listeners]) listener();
}

/** Remembers the reason; anything outside the wrapper's enumeration is ignored. */
export function recordSessionEnd(value: UnauthenticatedReason): void {
  if (!REASONS.has(value)) return;
  reason = value;
  notify();
}

/** Reads without clearing: safe in render and in StrictMode's double calls. */
export function peekSessionEnd(): UnauthenticatedReason | null {
  return reason;
}

export function clearSessionEnd(): void {
  if (reason === null) return;
  reason = null;
  notify();
}

/** For `useSyncExternalStore`: a recorded reason re-renders the guard even with no query change. */
export function subscribeSessionEnd(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
