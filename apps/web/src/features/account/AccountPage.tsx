import { useSessionData } from "@/shared/auth/use-session-data";

/** Temporary account page: sessions and the password change arrive in PR-2b-2. */
export function AccountPage() {
  // Reads the session guard's query, never fetches it (docs/frontend-rules.md).
  const session = useSessionData();
  return (
    <section aria-labelledby="account-heading" className="flex flex-col gap-2 p-6">
      <h1 id="account-heading" className="font-heading text-headline">
        Account
      </h1>
      <p className="text-muted-foreground">{session?.user.email}</p>
    </section>
  );
}
