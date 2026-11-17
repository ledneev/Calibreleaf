import { useSyncExternalStore } from "react";
import { peekSessionEnd, subscribeSessionEnd } from "@/shared/auth/session-end";

/** The recorded session-end reason; re-renders when it is recorded or cleared. */
export function useSessionEnd() {
  return useSyncExternalStore(subscribeSessionEnd, peekSessionEnd);
}
