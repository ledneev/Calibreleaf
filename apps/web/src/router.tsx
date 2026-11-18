import { Navigate, type RouteObject } from "react-router";
import { AccountPage } from "@/features/account/AccountPage";
import { RequireSession } from "@/features/auth/RequireSession";
import { INVITE_PATH, SIGN_IN_PATH } from "@/shared/auth/paths";
import { InvitePage } from "@/features/auth/invite/InvitePage";
import { SignInPage } from "@/features/auth/SignInPage";
import { AccountMenu } from "@/features/auth/AccountMenu";
import { OrgIndex } from "@/features/orgs/OrgIndex";
import { OrgSwitcher } from "@/features/orgs/OrgSwitcher";
import { MembersPage } from "@/features/members/MembersPage";
import { DatasetPage } from "@/features/projects/DatasetPage";
import { ProjectPage } from "@/features/projects/ProjectPage";
import { ProjectsPage } from "@/features/projects/ProjectsPage";
import { RequireMembership } from "@/features/orgs/RequireMembership";
import { AppShell } from "@/features/shell/AppShell";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { RouteError } from "@/shared/layout/RouteError";
import { RootLayout } from "./RootLayout";

// Dev-only routes. import.meta.env.DEV is replaced at build time, so in a production build
// this array is empty and the styleguide chunk is never emitted (ADR-0006).
const devRoutes: RouteObject[] = import.meta.env.DEV
  ? [
      {
        path: "/dev/styleguide",
        lazy: async () => {
          const { StyleguidePage } = await import("@/features/styleguide/StyleguidePage");
          return { Component: StyleguidePage };
        },
      },
    ]
  : [];

/**
 * The app's pages. Public routes are listed in `PUBLIC_ROUTES` (features/auth/routes.ts); every
 * other page goes under `RequireSession`. `children` is the protected part, so tests can mount
 * the real tree with their own pages.
 */
export function appRoutes(children: RouteObject[]): RouteObject[] {
  return [
    {
      Component: RootLayout,
      ErrorBoundary: RouteError,
      children: [
        { path: SIGN_IN_PATH, Component: SignInPage, ErrorBoundary: RouteError },
        { path: INVITE_PATH, Component: InvitePage, ErrorBoundary: RouteError },
        { Component: RequireSession, ErrorBoundary: RouteError, children },
      ],
    },
  ];
}

/**
 * The signed-in pages. The shell (features/shell) gets the controls of other features as props,
 * so features never import each other (decision Р-2b-5). Pages outside an organization (/,
 * /account, any unknown address) and the pages of one organization each sit in their own shell
 * route; RequireMembership guards everything under /orgs/:orgId (Р-2b-2).
 */
const signedInPages: RouteObject[] = [
  {
    element: (
      <AppShell variant="reduced" switcher={<OrgSwitcher />} accountMenu={<AccountMenu />} />
    ),
    ErrorBoundary: RouteError,
    children: [
      { path: "/", Component: OrgIndex },
      { path: "/account", Component: AccountPage },
      // Under the session guard: a guest goes to sign-in with next, a member sees not found.
      { path: "*", element: <NotFoundPage /> },
    ],
  },
  {
    path: "/orgs/:orgId",
    element: <AppShell variant="full" switcher={<OrgSwitcher />} accountMenu={<AccountMenu />} />,
    ErrorBoundary: RouteError,
    children: [
      {
        Component: RequireMembership,
        children: [
          { index: true, element: <Navigate to="projects" replace /> },
          { path: "projects", Component: ProjectsPage },
          { path: "projects/:projectId", Component: ProjectPage },
          { path: "projects/:projectId/datasets/:datasetId", Component: DatasetPage },
          { path: "members", Component: MembersPage },
        ],
      },
    ],
  },
];

export const routes: RouteObject[] = [...appRoutes(signedInPages), ...devRoutes];
