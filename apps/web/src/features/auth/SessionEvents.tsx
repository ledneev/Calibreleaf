import { useQueryClient } from "@tanstack/react-query";
import { onUnauthenticated } from "api-client";
import { useEffect, useRef } from "react";
import { useLocation, useNavigation } from "react-router";
import { isPublicPath } from "./routes";
import { recordSessionEnd } from "@/shared/auth/session-end";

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
  // While a transition loads (a lazy route, a loader), the location is still the old page and
  // `navigation.location` is where the user is going; with nothing to load the transition
  // completes at once (react-router 8.5.1, router.js handleLoaders). The destination decides:
  // an event while leaving /sign-in for a protected page must leave a reason for the guard
  // there, and one while going to /sign-in must not (decision Р9).
  const navigation = useNavigation();
  const destination = navigation.location?.pathname ?? pathname;
  // The event fires outside render; the listener reads the path at that moment.
  const destinationRef = useRef(destination);
  useEffect(() => {
    destinationRef.current = destination;
  }, [destination]);

  // Registered by the component, not the module: test resets remove every listener (F7).
  useEffect(
    () =>
      onUnauthenticated((reason) => {
        queryClient.clear();
        if (!isPublicPath(destinationRef.current)) recordSessionEnd(reason);
      }),
    [queryClient],
  );

  return null;
}
