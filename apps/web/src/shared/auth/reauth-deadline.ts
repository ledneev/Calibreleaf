// When sensitive actions will need the password again (F13 of PR-2a-2). In `shared`, because the
// screens of PR-2b ask it and a feature never imports another feature.
//
// The server sends `reauthentication_remaining_seconds` in `SessionOut`. The deadline is counted
// on `performance.now()` from the moment the response arrived, not on `Date` or
// `dataUpdatedAt`: wall-clock time can jump. `performance.now()` may stand still while the
// computer sleeps; the session refetch on focus and the wrapper's handling of
// `403 reauthentication_required` cover that. The server checks the window itself either way,
// so this is only a hint for the UI, never a security decision.

/** Ask a little before the server would: a request needs time to arrive. */
const MARGIN_SECONDS = 30;

let deadline: number | null = null;

/** Call when a `SessionOut` arrives (session query, sign-in response). */
export function recordReauthWindow(remainingSeconds: number, at: number = performance.now()): void {
  deadline = at + Math.max(0, remainingSeconds - MARGIN_SECONDS) * 1000;
}

/** True when the window has (almost) closed, or nothing is known about it. */
export function needsReauthSoon(now: number = performance.now()): boolean {
  return deadline === null || now >= deadline;
}

export function clearReauthWindow(): void {
  deadline = null;
}
