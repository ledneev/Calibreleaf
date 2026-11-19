import { isValidElement, type ComponentType } from "react";
import { matchRoutes, Navigate, type RouteObject } from "react-router";
import { RequireSession } from "@/features/auth/RequireSession";
import { isPublicPath, isSignInPath, PUBLIC_ROUTES } from "@/features/auth/routes";
import { SignInPage } from "@/features/auth/SignInPage";
import { RequireMembership } from "@/features/orgs/RequireMembership";
import { routes } from "./router";

// The real route tree from router.tsx (security review F5 and re-review L1 of PR-2a-2).
//
// Every page is reachable in exactly one way: public (PUBLIC_ROUTES), under RequireSession, or
// listed below. A page outside all three would record a session-end reason nobody consumes.
// An unknown address is the "*" route under RequireSession (decision Р-2b-7): a guest goes to
// sign-in, a member sees not found. Everything under /orgs/:orgId is also under
// RequireMembership (plan review M14).
const EXCEPTIONS: ReadonlyMap<string, string> = new Map([
  ["/dev/styleguide", "dev only, absent from production builds"],
]);

// Layouts with their own path that may sit above RequireMembership: they render no data of an
// organization themselves. Today only the shell of /orgs/:orgId (decision Р-2b-7).
const ABOVE_MEMBERSHIP: ReadonlyMap<string, string> = new Map([
  ["/orgs/:orgId", "the app shell; its navigation waits for the guard's answer (Р-2b-9)"],
]);

interface Page {
  /** Full path; an index or pathless leaf has its parent's. */
  path: string;
  /** For test names: the path, marked when the route has no path of its own or is a layout. */
  name: string;
  /** A route with children and its own path: react-router opens it on its own too. */
  layout: boolean;
  guarded: boolean;
  member: boolean;
  /** The route redirects (`element: <Navigate>`) instead of rendering a page. */
  redirect: boolean;
  /** `handle.title`: the page's name in the top bar below lg. */
  title: unknown;
}

/** The route renders this component, as `Component` or as `element`. */
function renders(route: RouteObject, component: ComponentType): boolean {
  return (
    route.Component === component ||
    (isValidElement(route.element) && route.element.type === component)
  );
}

/**
 * Everything react-router can open, with its full path and the guards in its chain of ancestors
 * (the route itself included):
 * - every leaf (a page, an index route or a pathless route): an index or pathless page next to a
 *   guard instead of under it is caught (security review L1 of PR-2b-1);
 * - every route with its own path and children: react-router matches such a layout on its own
 *   address too, so a layout above a guard would render without it (re-review N1).
 */
function pages(tree: RouteObject[], prefix = "", ancestors: RouteObject[] = []): Page[] {
  return tree.flatMap((route) => {
    const path =
      route.path === undefined
        ? prefix
        : route.path.startsWith("/")
          ? route.path
          : `${prefix.replace(/\/$/, "")}/${route.path}`;
    const chain = [...ancestors, route];
    const entry = (layout: boolean): Page => ({
      path,
      name:
        path +
        (layout
          ? " (layout)"
          : route.index
            ? " (index)"
            : route.path === undefined
              ? " (no path)"
              : ""),
      layout,
      guarded: chain.some((r) => renders(r, RequireSession)),
      member: chain.some((r) => renders(r, RequireMembership)),
      redirect: isValidElement(route.element) && route.element.type === Navigate,
      title: (route.handle as { title?: unknown } | undefined)?.title,
    });
    if (route.children !== undefined && route.children.length > 0) {
      const own = route.path === undefined ? [] : [entry(true)];
      return [...own, ...pages(route.children, path, chain)];
    }
    return [entry(false)];
  });
}

const PAGES = pages(routes);

describe("(a) every route is public, guarded or an explicit exception", () => {
  test("the tree has pages to check", () => {
    expect(PAGES.map((page) => page.path)).toEqual(
      expect.arrayContaining([
        "/sign-in",
        "/",
        "/account",
        "/*",
        "/orgs/:orgId/projects",
        "/orgs/:orgId/projects/:projectId",
        "/orgs/:orgId/projects/:projectId/datasets/:datasetId",
        "/orgs/:orgId/members",
        "/dev/styleguide",
      ]),
    );
  });

  test.each(PAGES.map((page) => [page.name, page] as const))(
    "%s is exactly one of public, guarded, exception",
    (_path, page) => {
      const kinds = [
        isPublicPath(page.path) && "public",
        page.guarded && "guarded",
        EXCEPTIONS.has(page.path) && "exception",
      ].filter(Boolean);
      expect(kinds).toHaveLength(1);
    },
  );

  test("every public route and every exception exists in the tree", () => {
    const paths = PAGES.map((page) => page.path);
    expect(paths).toEqual(expect.arrayContaining([...PUBLIC_ROUTES, ...EXCEPTIONS.keys()]));
  });
});

describe("pages of an organization", () => {
  test.each(PAGES.map((page) => [page.name, page] as const))(
    "%s is under RequireMembership exactly when its path has :orgId",
    (_name, page) => {
      // Every page, index or pathless route and layout with :orgId has the guard in its chain;
      // only the layouts listed in ABOVE_MEMBERSHIP may sit above it.
      const allowedAbove = page.layout && ABOVE_MEMBERSHIP.has(page.path);
      expect(page.member).toBe(page.path.includes(":orgId") && !allowedAbove);
    },
  );

  test("every layout allowed above RequireMembership exists in the tree as a layout", () => {
    const layouts = PAGES.filter((page) => page.layout).map((page) => page.path);
    expect(layouts).toEqual(expect.arrayContaining([...ABOVE_MEMBERSHIP.keys()]));
  });

  test("the organization's index is checked as a leaf", () => {
    expect(PAGES.map((page) => page.name)).toContain("/orgs/:orgId (index)");
  });
});

describe("the top bar's title", () => {
  // Every signed-in page names itself for the top bar below lg (features/shell). The index of an
  // organization only redirects to its projects.
  const titled = PAGES.filter((page) => page.guarded && !page.layout && !page.redirect);

  test("the redirecting index is the only signed-in leaf left out", () => {
    expect(
      PAGES.filter((page) => page.guarded && !page.layout && page.redirect).map((p) => p.name),
    ).toEqual(["/orgs/:orgId (index)"]);
  });

  test.each(titled.map((page) => [page.name, page] as const))("%s has a title", (_name, page) => {
    expect(page.title).toEqual(expect.any(String));
  });
});

describe("(b) the helpers agree with the router's matching on the real tree", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  // The paths of the PR-2a-2 re-review, plus case, trailing-slash and encoded forms of each page.
  const REVIEW_PATHS = [
    "/sign-in",
    "/Sign-In/",
    "/sign-in//",
    "/%73ign-in",
    "/sign%2Din",
    "/%2573ign-in",
    "/sign-in%2F",
    "/sign-in/x",
    "/sign-in%20",
    "/sign-in.",
    "/sign-in;x",
    "/sign-in%00",
    "/%E0%A4%A",
    "/sign-in/%E0",
    "/sıgn-in",
    "/ſign-in",
    "/nowhere",
  ];
  const pageForms = PAGES.flatMap((page) => [
    page.path,
    page.path.toUpperCase(),
    `${page.path}/`,
    page.path.replace(
      /^\/([a-z])/,
      (_match, letter: string) => `/%${letter.charCodeAt(0).toString(16)}`,
    ),
  ]);
  const PATHS = [...new Set([...REVIEW_PATHS, ...pageForms])];

  test.each(PATHS)("%s", (path) => {
    // react-router warns about a malformed encoding; the path is matched raw.
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    // The router decides which route a path opens; the helpers must name the same one. Only
    // the matching is compared here; how the tree is laid out is (a)'s business.
    const leaf = matchRoutes(routes, path)?.at(-1)?.route;
    const routerPublic = leaf?.path !== undefined && PUBLIC_ROUTES.includes(leaf.path);
    const routerSignIn = leaf?.Component === SignInPage;

    expect({ public: isPublicPath(path), signIn: isSignInPath(path) }).toEqual({
      public: routerPublic,
      signIn: routerSignIn,
    });
  });
});
