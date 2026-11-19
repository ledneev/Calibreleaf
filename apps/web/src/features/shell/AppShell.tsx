import { ApiError, useGetOrganization } from "api-client";
import { type ReactNode, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useMatches, useParams } from "react-router";
import { useSessionData } from "@/shared/auth/use-session-data";
import { cn } from "@/shared/lib/cn";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { cameFromOrg } from "@/shared/org/came-from";
import { Avatar } from "@/shared/ui/avatar";
import { Sheet, SheetContent, SheetTrigger } from "@/shared/ui/sheet";

type Variant = "full" | "reduced";

/**
 * The frame of every signed-in page (design 1d, mobile 3d): from lg a sidebar with the
 * organization switcher, the navigation of the organization and the account menu; below lg a
 * top bar with a menu button, the page title and the account avatar, and the sidebar's content
 * in a sheet. Only breakpoint classes switch between the two, nothing measures the screen, so
 * both are in the DOM. The page sits in `<main>` (the shell owns the landmark, pages render
 * sections). Controls of other features come in as props from router.tsx, so this feature
 * imports none of them (decision Р-2b-5).
 *
 * `full` sits above the membership guard of /orgs/:orgId; `reduced` (/, /account, unknown
 * addresses) has no organization navigation (Р-2b-7).
 */
export function AppShell({
  variant,
  switcher,
  accountMenu,
  accountAvatar,
}: {
  variant: Variant;
  switcher: ReactNode;
  /** The account menu at the foot of the sidebar (lg and up). */
  accountMenu: ReactNode;
  /** The account menu opened from the avatar in the top bar (below lg). */
  accountAvatar: ReactNode;
}) {
  return (
    <div className="flex min-h-dvh flex-col bg-background lg:flex-row">
      <TopBar variant={variant} switcher={switcher} accountAvatar={accountAvatar} />
      <aside className="hidden w-54 flex-none flex-col gap-4 border-r border-border bg-muted p-3 lg:flex">
        {switcher}
        <Navigation variant={variant} />
        <div className="mt-auto">{accountMenu}</div>
      </aside>
      <main className="min-w-0 flex-1">
        <Outlet />
      </main>
    </div>
  );
}

/**
 * Below lg. The sheet closes when the address changes: a link (react-router gives a new location
 * key also for the link to the page already open; shell.test.tsx checks both) or the
 * organization switcher. The sheet has no account menu of its own, only who is signed in; the menu opens from the
 * avatar (design 3d), so a second sign-out path does not sit in the sheet.
 */
function TopBar({
  variant,
  switcher,
  accountAvatar,
}: {
  variant: Variant;
  switcher: ReactNode;
  accountAvatar: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const location = useLocation();
  // Derived from the render, not an effect: the sheet must not show for one frame on the new page.
  const [seenKey, setSeenKey] = useState(location.key);
  if (seenKey !== location.key) {
    setSeenKey(location.key);
    setOpen(false);
  }
  const title = usePageTitle(variant);

  return (
    <header className="sticky top-0 z-30 flex items-center gap-1 border-b border-border bg-muted px-2 pt-[env(safe-area-inset-top)] lg:hidden">
      <div className="flex h-14 min-w-0 flex-1 items-center gap-1">
        <Sheet open={open} onOpenChange={setOpen}>
          <SheetTrigger
            aria-label="Open navigation"
            className="flex size-11 flex-none cursor-pointer items-center justify-center rounded-sm text-title hover:bg-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          >
            <span aria-hidden="true">☰</span>
          </SheetTrigger>
          <SheetContent title="Navigation">
            {switcher}
            <Navigation variant={variant} />
            <SignedInAs />
          </SheetContent>
        </Sheet>
        <p className="min-w-0 flex-1 truncate px-1 font-medium">{title}</p>
        {accountAvatar}
      </div>
    </header>
  );
}

function Navigation({ variant }: { variant: Variant }) {
  return variant === "full" ? <OrgNavigation /> : <BackLink />;
}

/** Who is signed in, at the foot of the sheet. Reads the session guard's data, never fetches. */
function SignedInAs() {
  const email = useSessionData()?.user.email ?? "";
  return (
    <div className="mt-auto flex min-h-11 items-center gap-2 border-t border-border pt-3 text-label">
      <Avatar email={email} />
      <span className="min-w-0 flex-1 truncate">{email}</span>
    </div>
  );
}

/**
 * True once the API has confirmed the membership of the organization in the URL (Р-2b-9). It
 * reads the guard's query and never fetches it itself (a second fetching observer would ask
 * again after a sign-out clears the cache, see shared/auth/use-session-data). Hidden on 404 as
 * the guard shows not found then; a failed 5xx refetch keeps the page (Р7).
 */
function useMembershipConfirmed(): boolean {
  const { orgId } = useParams();
  const valid = isCanonicalUuid(orgId);
  const org = useGetOrganization(orgId ?? "", { query: { enabled: false } });
  const notFound = org.error instanceof ApiError && org.error.status === 404;
  return valid && org.data !== undefined && org.data.id === orgId && !notFound;
}

/**
 * The title of the page in the top bar, from the deepest route with `handle.title`. In an
 * organization only once its membership is confirmed: over "not found" it would name a section
 * the user cannot open.
 */
function usePageTitle(variant: Variant): string | undefined {
  const matches = useMatches();
  const confirmed = useMembershipConfirmed();
  if (variant === "full" && !confirmed) return undefined;
  for (const match of [...matches].reverse()) {
    const title = titleOf(match.handle);
    if (title !== undefined) return title;
  }
  return undefined;
}

/** `handle: { title }` of a route under the shell (router.tsx). */
function titleOf(handle: unknown): string | undefined {
  if (typeof handle !== "object" || handle === null || !("title" in handle)) return undefined;
  return typeof handle.title === "string" ? handle.title : undefined;
}

/**
 * Projects and Members of the organization in the URL, shown only once the API has confirmed
 * the membership. For an id that is not found the links would lead nowhere.
 */
function OrgNavigation() {
  const { orgId } = useParams();
  const confirmed = useMembershipConfirmed();
  if (!confirmed || orgId === undefined) return null;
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
      className="flex h-11 items-center rounded-sm px-2 text-label text-muted-foreground hover:bg-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring lg:h-8"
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
          "flex h-11 items-center rounded-sm border px-2 text-label focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring lg:h-8",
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
