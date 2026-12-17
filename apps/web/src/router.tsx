import { Navigate, type RouteObject } from "react-router";
import { AccountPage } from "@/features/account/AccountPage";
import { RequireSession } from "@/features/auth/RequireSession";
import { INVITE_PATH, SIGN_IN_PATH } from "@/shared/auth/paths";
import { InvitePage } from "@/features/auth/invite/InvitePage";
import { SignInPage } from "@/features/auth/SignInPage";
import { AccountMenu } from "@/features/auth/AccountMenu";
import { OrgIndex } from "@/features/orgs/OrgIndex";
import { OrgSwitcher } from "@/features/orgs/OrgSwitcher";
import { BudgetPage } from "@/features/budget/BudgetPage";
import { MembersPage } from "@/features/members/MembersPage";
import { ProviderKeysPage } from "@/features/provider-keys/ProviderKeysPage";
import { DatasetPage } from "@/features/projects/DatasetPage";
import { ExperimentHistoryPage } from "@/features/experiments/ExperimentHistoryPage";
import { ExperimentPage } from "@/features/experiments/ExperimentPage";
import { RunForm } from "@/features/experiments/RunForm";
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
 * route; RequireMembership guards everything under /orgs/:orgId (Р-2b-2). Each page names itself
 * in `handle.title` for the top bar below lg.
 */
const signedInPages: RouteObject[] = [
  {
    element: (
      <AppShell
        variant="reduced"
        switcher={<OrgSwitcher />}
        accountMenu={<AccountMenu />}
        accountAvatar={<AccountMenu variant="avatar" />}
      />
    ),
    ErrorBoundary: RouteError,
    children: [
      { path: "/", Component: OrgIndex, handle: { title: "Organizations" } },
      { path: "/account", Component: AccountPage, handle: { title: "Account" } },
      // Under the session guard: a guest goes to sign-in with next, a member sees not found.
      { path: "*", element: <NotFoundPage />, handle: { title: "Not found" } },
    ],
  },
  {
    path: "/orgs/:orgId",
    element: (
      <AppShell
        variant="full"
        switcher={<OrgSwitcher />}
        accountMenu={<AccountMenu />}
        accountAvatar={<AccountMenu variant="avatar" />}
      />
    ),
    ErrorBoundary: RouteError,
    children: [
      {
        Component: RequireMembership,
        children: [
          { index: true, element: <Navigate to="projects" replace /> },
          { path: "projects", Component: ProjectsPage, handle: { title: "Projects" } },
          { path: "projects/:projectId", Component: ProjectPage, handle: { title: "Project" } },
          {
            path: "projects/:projectId/experiments",
            Component: ExperimentHistoryPage,
            handle: { title: "Experiments" },
          },
          {
            path: "projects/:projectId/datasets/:datasetId",
            // The run form comes from the experiments feature as a slot (decision Р-2b-5).
            element: (
              <DatasetPage
                runPanel={(dataset) => (
                  <RunForm
                    projectId={dataset.project_id}
                    datasetId={dataset.id}
                    datasetName={dataset.name}
                    rows={dataset.row_count}
                    columns={dataset.columns}
                  />
                )}
              />
            ),
            handle: { title: "Dataset" },
          },
          {
            path: "experiments/:experimentId",
            Component: ExperimentPage,
            handle: { title: "Run" },
          },
          { path: "budget", Component: BudgetPage, handle: { title: "Budget" } },
          { path: "members", Component: MembersPage, handle: { title: "Members" } },
          {
            path: "provider-keys",
            Component: ProviderKeysPage,
            handle: { title: "Provider keys" },
          },
        ],
      },
    ],
  },
];

export const routes: RouteObject[] = [...appRoutes(signedInPages), ...devRoutes];
