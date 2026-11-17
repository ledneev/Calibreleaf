import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { SIGN_IN_PATH } from "./paths";
import { emptyCache } from "./session-gone";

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
    // Not clear(): a removed query that a mounted component still observes is rebuilt on its
    // next render (ADR-0006). Observed ones are reset instead; the account page observes its
    // own queries when it revokes this session.
    emptyCache(queryClient);
    void navigate(SIGN_IN_PATH, { replace: true });
  };
}
