import { ApiError, IdentityChanged, useGetSession } from "api-client";
import { Navigate, Outlet, useLocation } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Spinner } from "@/shared/ui/spinner";
import { ReauthDialog } from "./ReauthDialog";
import { signInTarget } from "./routes";
import { useSessionEnd } from "./use-session-end";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/**
 * Layout route over every page that needs a session; the only place that sends the user to
 * sign-in. Exactly one `<Navigate replace>` per render, so an event and a 401 arriving together
 * still make one transition, and the recorded reason wins over the 401 (fact check, item 1).
 */
export function RequireSession() {
  const location = useLocation();
  const reason = useSessionEnd();
  // Not asked once a reason is recorded: after the event's clear() the hook would otherwise
  // rebuild the query and send a request in the very render that navigates away.
  const session = useGetSession({ query: { enabled: reason === null } });

  // 1. A recorded reason: the session is over whatever the next GET /session says. After
  //    identity_changed that answer belongs to the other user and must not be trusted (F3).
  if (reason !== null) {
    return <Navigate to={signInTarget(reason, location)} replace />;
  }

  // 2. The session itself.
  if (session.isPending) return <SessionLoading />;
  const { error } = session;
  if (error instanceof ApiError && error.status === 401) {
    // A guest, or an expiry the event already recorded (then step 1 would have caught it).
    return <Navigate to={signInTarget(null, location)} replace />;
  }
  if (error instanceof IdentityChanged) {
    // The event has recorded the reason; the store's update re-renders into step 1.
    return <SessionLoading />;
  }
  // A failed background refetch keeps the last data: stay on the page rather than replace it.
  if (session.data !== undefined) {
    return (
      <>
        <Outlet />
        <ReauthDialog />
      </>
    );
  }
  return (
    <SessionError
      message={errorMessage(error)}
      onRetry={() => {
        void session.refetch();
      }}
    />
  );
}

function SessionLoading() {
  return (
    <main
      aria-busy="true"
      className={cn("flex items-center gap-2 text-label text-muted-foreground", PAGE_PADDING)}
    >
      <Spinner />
      <span>Loading…</span>
    </main>
  );
}

function SessionError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <main className={PAGE_PADDING}>
      <Alert variant="destructive">
        <span>{message}</span>
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Try again
        </Button>
      </Alert>
    </main>
  );
}
