import { getSessionGeneration, onUnauthenticated } from "api-client";
import { useLayoutEffect, useRef } from "react";
import { useSessionData } from "@/shared/auth/use-session-data";
import { useOrg } from "./org-context";

/** Scope multi-step writes and their continuations to the mounted organization and identity. */
export function useOrgRequest() {
  const { id, role } = useOrg();
  const user = useSessionData()?.user.id;
  const scope = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    const controller = new AbortController();
    scope.current = controller;
    const stop = onUnauthenticated(() => {
      controller.abort();
    });
    return () => {
      controller.abort();
      stop();
    };
  }, [id, role, user]);

  return () => {
    const signal = scope.current?.signal ?? AbortSignal.abort();
    const generation = getSessionGeneration();
    return {
      signal,
      current: () => !signal.aborted && getSessionGeneration() === generation,
    };
  };
}
