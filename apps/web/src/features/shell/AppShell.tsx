import { ApiError, useGetOrganization } from "api-client";
import type { ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useParams } from "react-router";
import { useSessionData } from "@/shared/auth/use-session-data";
import { cn } from "@/shared/lib/cn";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { cameFromOrg } from "@/shared/org/came-from";

/**
 * The frame of every signed-in page (design 1d): a sidebar with the organization switcher, the
 * navigation of the organization and the account menu; the page in `<main>` (the shell owns the
 * landmark, pages render sections). Controls of other features come in as props from
 * router.tsx, so this feature imports none of them (decision Р-2b-5).
 *
 * `full` sits above the membership guard of /orgs/:orgId; `reduced` (/, /account, unknown
 * addresses) has no organization navigation (Р-2b-7).
 */
export function AppShell({
  variant,
  switcher,
  accountMenu,
}: {
  variant: "full" | "reduced";
  switcher: ReactNode;
  accountMenu: ReactNode;
}) {
  return (
    <div className="flex min-h-screen bg-background">
      <aside className="flex w-54 flex-none flex-col gap-4 border-r border-border bg-muted p-3">
        {switcher}
        {variant === "full" ? <OrgNavigation /> : <BackLink />}
        <div className="mt-auto">{accountMenu}</div>
      </aside>
      <main className="min-w-0 flex-1">
        <Outlet />
      </main>
    </div>
  );
}

/**
 * Projects and Members of the organization in the URL, shown only once the API has confirmed the
 * membership (Р-2b-9). It reads the guard's query and never fetches it itself (a second fetching
 * observer would ask again after a sign-out clears the cache, see shared/auth/use-session-data).
 * For an id that is not found the links would lead nowhere.
 */
function OrgNavigation() {
  const { orgId } = useParams();
  const valid = isCanonicalUuid(orgId);
  const org = useGetOrganization(orgId ?? "", { query: { enabled: false } });
  // Hidden on 404 as the guard shows not found then; a failed 5xx refetch keeps the page (Р7).
  const notFound = org.error instanceof ApiError && org.error.status === 404;
  if (!valid || org.data === undefined || org.data.id !== orgId || notFound) return null;
  return (
    <nav aria-label="Main" className="flex flex-col gap-0.5">
      <ShellLink to={`/orgs/${orgId}/projects`}>Projects</ShellLink>
      <ShellLink to={`/orgs/${orgId}/members`}>Members</ShellLink>
    </nav>
  );
}

/**
 * A page outside any organization (the account page, an unknown address) links back: to the
 * organization it was opened from when the account menu passed one and the session still lists
 * it, otherwise to `/`, which opens the first organization. A real link, not history.back().
 * Not on `/` itself. Reads the session guard's data, never fetches it.
 */
function BackLink() {
  const location = useLocation();
  const session = useSessionData();
  if (location.pathname === "/") return null;
  const id = cameFromOrg(location.state);
  const org = id === null ? undefined : session?.organizations.find((o) => o.id === id);
  return (
    <Link
      to={org === undefined ? "/" : `/orgs/${org.id}/projects`}
      className="flex h-11 items-center rounded-sm lg:h-8 px-2 text-label text-muted-foreground hover:bg-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
    >
      {org === undefined ? "← Back to your organizations" : `← Back to ${org.name}`}
    </Link>
  );
}

function ShellLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        cn(
          "flex h-11 items-center rounded-sm lg:h-8 border px-2 text-label focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
          isActive
            ? "border-border bg-background font-medium text-foreground"
            : "border-transparent text-muted-foreground hover:bg-background",
        )
      }
    >
      {children}
    </NavLink>
  );
}
