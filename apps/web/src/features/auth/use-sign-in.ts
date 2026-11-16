import { useQueryClient } from "@tanstack/react-query";
import { getGetSessionQueryKey, useLogin } from "api-client";
import { useNavigate, useSearchParams } from "react-router";
import { recordReauthWindow } from "@/shared/auth/reauth-deadline";
import { safeNext } from "./routes";
import { clearSessionEnd } from "./session-end";

/** `POST /api/auth/login`, then the new user's session in a cache with nothing of anyone else. */
export function useSignIn() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  return useLogin<unknown>({
    mutation: {
      // The variables hold the password; with gcTime 0 they leave the cache once settled.
      gcTime: 0,
      onSuccess: (session) => {
        // The cache may still hold another user's data: an expiry nobody noticed, a sign-in on
        // top of a guest page that read something. clear() first, then the fresh session, so
        // the next page renders from the login response without asking again (F4).
        queryClient.clear();
        queryClient.setQueryData(getGetSessionQueryKey(), session);
        recordReauthWindow(session.reauthentication_remaining_seconds);
        clearSessionEnd();
        void navigate(safeNext(searchParams.get("next"), window.location.origin), {
          replace: true,
        });
      },
    },
  });
}
