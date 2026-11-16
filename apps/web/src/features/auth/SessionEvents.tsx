import { useQueryClient } from "@tanstack/react-query";
import { onUnauthenticated } from "api-client";
import { useEffect, useRef } from "react";
import { useLocation } from "react-router";
import { isPublicPath } from "./routes";
import { recordSessionEnd } from "./session-end";

/**
 * Listens to the wrapper's `unauthenticated` event for the whole app (mounted in the root layout).
 * It clears the query cache, so nothing of the previous user stays on screen or in memory, and
 * records the reason when the guard is going to send the user to sign-in. It never navigates:
 * the guard owns that (decision Р4). On a public route there is nowhere to send the user, so the
 * reason is not recorded and the sign-in page shows no notice for it.
 */
export function SessionEvents() {
  const queryClient = useQueryClient();
  const { pathname } = useLocation();
  // The event fires outside render; the listener reads the path at that moment.
  const pathnameRef = useRef(pathname);
  useEffect(() => {
    pathnameRef.current = pathname;
  }, [pathname]);

  // Registered by the component, not the module: test resets remove every listener (F7).
  useEffect(
    () =>
      onUnauthenticated((reason) => {
        queryClient.clear();
        if (!isPublicPath(pathnameRef.current)) recordSessionEnd(reason);
      }),
    [queryClient],
  );

  return null;
}
