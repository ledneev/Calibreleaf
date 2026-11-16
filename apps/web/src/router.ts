import type { RouteObject } from "react-router";
import { RequireSession } from "@/features/auth/RequireSession";
import { SIGN_IN_PATH } from "@/features/auth/routes";
import { SignInPage } from "@/features/auth/SignInPage";
import { RouteError } from "@/shared/layout/RouteError";
import { App } from "./App";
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
        { Component: RequireSession, ErrorBoundary: RouteError, children },
      ],
    },
  ];
}

export const routes: RouteObject[] = [
  ...appRoutes([{ path: "/", Component: App, ErrorBoundary: RouteError }]),
  ...devRoutes,
];
