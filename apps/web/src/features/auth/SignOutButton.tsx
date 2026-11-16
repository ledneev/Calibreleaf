import { errorMessage } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { isSessionAlreadyGone, useSignOut } from "./use-sign-out";

/** Temporary home of sign-out until the app shell (PR-2b) takes it over. */
export function SignOutButton() {
  const signOut = useSignOut();
  const showError = signOut.isError && !isSessionAlreadyGone(signOut.error);
  return (
    <div className="flex flex-col items-start gap-3">
      <Button
        variant="secondary"
        busy={signOut.isPending}
        onClick={() => {
          signOut.mutate();
        }}
      >
        Sign out
      </Button>
      {showError && <Alert variant="destructive">{errorMessage(signOut.error)}</Alert>}
    </div>
  );
}
