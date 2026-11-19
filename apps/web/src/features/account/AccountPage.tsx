import { useSessionData } from "@/shared/auth/use-session-data";
import { ChangePasswordSection } from "./ChangePasswordSection";
import { SessionsSection } from "./SessionsSection";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/** The user's own account: the password and the live sessions. */
export function AccountPage() {
  // The e-mail comes from the session guard's data (useSessionData). A page may subscribe to the
  // session query itself (docs/frontend-rules.md); this one has no reason to.
  const session = useSessionData();
  return (
    <div className={cn("flex flex-col gap-8", PAGE_PADDING)}>
      <header className="flex flex-col gap-2">
        <h1 className="font-heading text-headline">Account</h1>
        <p className="text-muted-foreground">{session?.user.email}</p>
      </header>
      <ChangePasswordSection />
      <SessionsSection />
    </div>
  );
}
