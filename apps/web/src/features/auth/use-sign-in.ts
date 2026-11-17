import { useQueryClient } from "@tanstack/react-query";
import { type LoginRequest, useLogin } from "api-client";
import { useNavigate, useSearchParams } from "react-router";
import { adoptSession } from "./adopt-session";
import { safeNext } from "./routes";

/**
 * `POST /api/auth/login`, then the new user's session (adoptSession) and `next`. The success
 * callback goes to `mutate()`, not to the hook (F3): it must not run once the page is gone.
 */
export function useSignIn() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  // The variables hold the password; with gcTime 0 they leave the cache once settled.
  const login = useLogin<unknown>({ mutation: { gcTime: 0 } });
  const submit = (data: LoginRequest, onError: (failure: unknown) => void) => {
    login.mutate(
      { data },
      {
        onSuccess: (session) => {
          adoptSession(queryClient, session);
          void navigate(safeNext(searchParams.get("next"), window.location.origin), {
            replace: true,
          });
        },
        onError,
      },
    );
  };
  return { submit, isIdle: login.isIdle, isPending: login.isPending, reset: login.reset };
}
