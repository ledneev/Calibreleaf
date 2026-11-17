import { useGetSession } from "api-client";
import { Navigate } from "react-router";
import { Spinner } from "@/shared/ui/spinner";

/**
 * `/`: the first organization of the session (the API lists them by name), or an empty state.
 *
 * Reads the session guard's query without fetching it (docs/frontend-rules.md) and waits while
 * that query is being fetched again: after a 404 of an organization the membership guard asks
 * for a fresh session, so a list that still names an organization the user was removed from
 * does not lead straight back into it (plan review M6, PR-2b-1 security review L2).
 */
export function OrgIndex() {
  const session = useGetSession({ query: { enabled: false } });
  if (session.data === undefined || session.isFetching) {
    return (
      <div
        aria-busy="true"
        className="flex items-center gap-2 p-6 text-label text-muted-foreground"
      >
        <Spinner />
        <span>Loading…</span>
      </div>
    );
  }
  const [first] = session.data.organizations;
  if (first !== undefined) return <Navigate to={`/orgs/${first.id}/projects`} replace />;
  return (
    <section aria-labelledby="no-orgs-heading" className="flex max-w-170 flex-col gap-3 p-6">
      <h1 id="no-orgs-heading" className="text-title">
        No organizations yet
      </h1>
      <p className="text-muted-foreground">
        You are not a member of any organization. Ask an admin of one for an invitation.
      </p>
    </section>
  );
}
