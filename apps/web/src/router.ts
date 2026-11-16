import type { RouteObject } from "react-router";
import { App } from "./App";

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

export const routes: RouteObject[] = [{ path: "/", Component: App }, ...devRoutes];
