import { errorMessage } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { isSessionAlreadyGone, useSignOut } from "./use-sign-out";

/** Temporary home of sign-out until the account menu (next commit) takes it over. */
export function SignOutButton() {
  const { signOut, isPending, isError, error } = useSignOut();
  const showError = isError && !isSessionAlreadyGone(error);
  return (
    <div className="flex flex-col items-end gap-3">
      <Button variant="secondary" busy={isPending} onClick={signOut}>
        Sign out
      </Button>
      {showError && <Alert variant="destructive">{errorMessage(error)}</Alert>}
    </div>
  );
}
