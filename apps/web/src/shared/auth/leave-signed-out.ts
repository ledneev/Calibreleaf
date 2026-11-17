import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { SIGN_IN_PATH } from "./paths";

/**
 * After this tab's own session ended by the user's choice (signing out, revoking this session):
 * nothing of theirs stays in the cache and the app goes to sign-in, without `next` and without a
 * notice. The one place that does this, so every such exit behaves the same (Р-2b-11). Call it
 * only from the callback given to `mutate()` (F3).
 */
export function useLeaveSignedOut(): () => void {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return () => {
    queryClient.clear();
    void navigate(SIGN_IN_PATH, { replace: true });
  };
}
