import { useGetSession } from "api-client";
import { Navigate } from "react-router";
import { Spinner } from "@/shared/ui/spinner";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/**
 * `/`: the first organization of the session (the API lists them by name), or an empty state.
 *
 * The list must be current: an organization the user was removed from or left must not be
 * followed (plan review M6, PR-2b-1 re-review N2). The library does it with its own options:
 * this page subscribes to the session query, and on mount the query is fetched again when it is
 * older than its stale time (`refetchOnMount` default, the session's `staleTime` in
 * shared/api/query-client.ts); a fresh one (just loaded, just signed in) is used as it is, so a
 * visit to "/" then costs no request. While a fetch runs, nothing is followed. After a 404 of an
 * organization the membership guard invalidates the session, so that case is fetched too.
 */
export function OrgIndex() {
  const session = useGetSession();
  if (session.data === undefined || session.isFetching) {
    return (
      <div
        aria-busy="true"
        className={cn("flex items-center gap-2 text-label text-muted-foreground", PAGE_PADDING)}
      >
        <Spinner />
        <span>Loading…</span>
      </div>
    );
  }
  const [first] = session.data.organizations;
  if (first !== undefined) return <Navigate to={`/orgs/${first.id}/projects`} replace />;
  return (
    <section
      aria-labelledby="no-orgs-heading"
      className={cn("flex max-w-170 flex-col gap-3", PAGE_PADDING)}
    >
      <h1 id="no-orgs-heading" className="text-title">
        No organizations yet
      </h1>
      <p className="text-muted-foreground">
        You are not a member of any organization. Ask an admin of one for an invitation.
      </p>
    </section>
  );
}
