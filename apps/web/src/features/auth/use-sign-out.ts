import { useQueryClient } from "@tanstack/react-query";
import { useLogout } from "api-client";
import { forgetSessionAndAskAgain, isSessionAlreadyGone } from "@/shared/auth/session-gone";
import { peekSessionEnd } from "@/shared/auth/session-end";

/**
 * `POST /api/auth/logout`. The wrapper erases the token without an event, so what happens after
 * a `204` is the caller's: `onSignedOut` runs from the callback given to `mutate()` (F3), only
 * while the caller is mounted. The account menu clears the cache and goes to sign-in; the
 * invitation page stays and turns into its guest form (plan review M9). A failed sign-out (5xx,
 * 429, network) changes nothing: the token and the cache stay and the error is shown.
 */
export function useSignOut(onSignedOut: () => void) {
  const queryClient = useQueryClient();
  const logout = useLogout({ mutation: { gcTime: 0 } });
  const signOut = () => {
    logout.mutate(undefined, {
      onSuccess: onSignedOut,
      onError: (error) => {
        // A 401 the wrapper reported has cleared the cache and recorded a reason: the guard
        // goes to sign-in with its notice. The listener runs inside the request, before this
        // callback, so the store already holds that reason. The wrapper reports none without a
        // token or for an older generation (F6), and the page would stay as it is.
        if (isSessionAlreadyGone(error) && peekSessionEnd() === null) {
          forgetSessionAndAskAgain(queryClient);
        }
      },
    });
  };
  return { signOut, isPending: logout.isPending, isError: logout.isError, error: logout.error };
}
