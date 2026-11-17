import type { RouteObject } from "react-router";
import { appRoutes } from "@/router";
import { renderRoutes as renderTree } from "@/test/harness";
import { HomePage, ProjectsPage } from "./test-pages";

// The real route tree (root layout with SessionEvents, /sign-in, RequireSession) with test pages
// that read the session through the generated hook, as real pages will (Д1). The generic helpers
// live in src/test/harness.tsx.
export * from "@/test/harness";

export const testPages: RouteObject[] = [
  { path: "/", Component: HomePage },
  { path: "/projects", Component: ProjectsPage },
];

export function renderRoutes(
  path: string,
  tree: RouteObject[] = appRoutes(testPages),
  options?: Parameters<typeof renderTree>[2],
) {
  return renderTree(path, tree, options);
}
