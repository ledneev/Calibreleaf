import { useGetSession } from "api-client";
import { Navigate, useSearchParams } from "react-router";
import { safeNext } from "./routes";
import { useSessionEnd } from "./use-session-end";

/**
 * `/sign-in`, public. This commit has only the routing behaviour; the form and the session-end
 * notice come in the next one (F6).
 */
export function SignInPage() {
  const [searchParams] = useSearchParams();
  const reason = useSessionEnd();
  const session = useGetSession();

  // Already signed in and nothing to tell: go where the user wanted to be (decision Р1). With a
  // recorded reason the page stays; the guard never redirects from a public route.
  if (reason === null && session.data !== undefined) {
    return <Navigate to={safeNext(searchParams.get("next"), window.location.origin)} replace />;
  }

  return (
    <main className="mx-auto max-w-sm p-6">
      <h1 className="font-heading text-headline">Sign in</h1>
    </main>
  );
}
