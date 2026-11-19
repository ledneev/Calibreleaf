import { useNavigate, useParams } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { useLeaveSignedOut } from "@/shared/auth/leave-signed-out";
import { isSessionAlreadyGone } from "@/shared/auth/session-gone";
import { useSessionData } from "@/shared/auth/use-session-data";
import { cn } from "@/shared/lib/cn";
import { blockOpeningWhile } from "@/shared/ui/menu-trigger";
import { cameFromState } from "@/shared/org/came-from";
import { ThemeMenuItems } from "@/shared/theme/ThemeSwitch";
import { Alert } from "@/shared/ui/alert";
import { Avatar } from "@/shared/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";
import { useSignOut } from "./use-sign-out";

/**
 * The user at the foot of the sidebar: initials and e-mail (the e-mail is the accessible name,
 * ADR-0006), opening a menu with the account page, the theme and sign-out. A failed sign-out is
 * shown under the trigger; a 401 is not an error to show (F6, F9).
 */
export function AccountMenu() {
  const session = useSessionData();
  const navigate = useNavigate();
  // Under /orgs/:orgId the account page can link back to this organization.
  const { orgId } = useParams();
  // The user chose to leave: nothing of theirs stays, sign-in without a notice.
  const { signOut, isPending, isError, error } = useSignOut(useLeaveSignedOut());
  const email = session?.user.email ?? "";
  const showError = isError && !isSessionAlreadyGone(error);

  return (
    <div className="flex flex-col gap-2">
      <DropdownMenu>
        <DropdownMenuTrigger
          aria-label={`Account: ${email}`}
          aria-busy={isPending || undefined}
          // A second Sign out would replace the callbacks of the first, still on its way.
          {...blockOpeningWhile(isPending)}
          className={cn(
            "flex min-h-11 w-full items-center gap-2 rounded-sm p-1 text-left text-label hover:bg-background lg:min-h-0",
            "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
          )}
        >
          <Avatar email={email} />
          <span className="min-w-0 flex-1 truncate">{email}</span>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" side="top">
          <DropdownMenuItem
            onSelect={() => {
              void navigate("/account", { state: cameFromState(orgId) });
            }}
          >
            Account
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <ThemeMenuItems />
          <DropdownMenuSeparator />
          <DropdownMenuItem disabled={isPending} onSelect={signOut}>
            Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {showError && <Alert variant="destructive">{errorMessage(error)}</Alert>}
    </div>
  );
}
