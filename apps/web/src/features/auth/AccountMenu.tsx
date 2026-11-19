import { useIsMutating } from "@tanstack/react-query";
import { getLogoutMutationKey } from "api-client";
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
 * The user's menu with the account page, the theme and sign-out. `row` sits at the foot of the
 * sidebar (initials and e-mail); `avatar` in the top bar below lg (initials only, mobile design
 * 3d). Either way the e-mail is the accessible name (ADR-0006). A failed sign-out is shown
 * under the trigger; a 401 is not an error to show (F6, F9).
 *
 * The shell mounts both variants and CSS shows one, so the menu stays closed while a sign-out of
 * either is on its way: a second one would race the first (docs/frontend-rules.md).
 */
export function AccountMenu({ variant = "row" }: { variant?: "row" | "avatar" }) {
  const session = useSessionData();
  const navigate = useNavigate();
  // Under /orgs/:orgId the account page can link back to this organization.
  const { orgId } = useParams();
  // The user chose to leave: nothing of theirs stays, sign-in without a notice.
  const { signOut, isPending, isError, error } = useSignOut(useLeaveSignedOut());
  const signingOut = useIsMutating({ mutationKey: getLogoutMutationKey() }) > 0 || isPending;
  const email = session?.user.email ?? "";
  const showError = isError && !isSessionAlreadyGone(error);
  const avatar = variant === "avatar";

  return (
    <div className={avatar ? "flex-none" : "flex flex-col gap-2"}>
      <DropdownMenu>
        <DropdownMenuTrigger
          aria-label={`Account: ${email}`}
          aria-busy={signingOut || undefined}
          // A second Sign out would replace the callbacks of the first, still on its way.
          {...blockOpeningWhile(signingOut)}
          className={cn(
            "flex items-center rounded-sm text-left text-label hover:bg-background",
            "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
            avatar
              ? "size-11 cursor-pointer justify-center"
              : "min-h-11 w-full gap-2 p-1 lg:min-h-0",
          )}
        >
          <Avatar email={email} />
          {!avatar && <span className="min-w-0 flex-1 truncate">{email}</span>}
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align={avatar ? "end" : "start"}
          side={avatar ? "bottom" : "top"}
          className={avatar ? "w-[calc(100vw-16px)] md:w-70" : undefined}
        >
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
          <DropdownMenuItem disabled={signingOut} onSelect={signOut}>
            Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {showError && (
        <Alert
          variant="destructive"
          // Below the top bar, across the screen: the bar has no room for it.
          className={avatar ? "absolute inset-x-2 top-full mt-2" : undefined}
        >
          {errorMessage(error)}
        </Alert>
      )}
    </div>
  );
}
