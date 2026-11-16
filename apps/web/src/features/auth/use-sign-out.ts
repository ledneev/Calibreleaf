import { useQueryClient } from "@tanstack/react-query";
import { ApiError, useLogout } from "api-client";
import { useNavigate } from "react-router";
import { SIGN_IN_PATH } from "./routes";

/**
 * `POST /api/auth/logout`. The wrapper erases the token without an event, so the cache is
 * cleared here (I6). A failed sign-out (5xx, 429, network) changes nothing: the token and the
 * cache stay and the error is shown.
 */
export function useSignOut() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return useLogout({
    mutation: {
      gcTime: 0,
      onSuccess: () => {
        queryClient.clear();
        void navigate(SIGN_IN_PATH, { replace: true });
      },
    },
  });
}

/**
 * A `401` means the session was already gone: the wrapper emitted `session_expired`, the cache is
 * cleared and the guard shows sign-in with its notice, so the sign-out error itself is not shown
 * (F9).
 */
export function isSessionAlreadyGone(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
