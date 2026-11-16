import { useGetSession } from "api-client";
import { Navigate } from "react-router";
import { Spinner } from "@/shared/ui/spinner";

/**
 * `/`: the first organization of the session (the API lists them by name), or an empty state.
 * Waits while the session is being fetched again, so a list from before leaving an organization
 * does not send the user back into it (plan review M6).
 */
export function OrgIndex() {
  const session = useGetSession();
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
