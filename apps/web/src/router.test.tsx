import { isValidElement, type ComponentType } from "react";
import { matchRoutes, type RouteObject } from "react-router";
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

interface Page {
  /** Full path; an index or pathless leaf has its parent's. */
  path: string;
  /** For test names: the path, marked when the leaf has no path of its own. */
  name: string;
  guarded: boolean;
  member: boolean;
}

/** The route renders this component, as `Component` or as `element`. */
function renders(route: RouteObject, component: ComponentType): boolean {
  return (
    route.Component === component ||
    (isValidElement(route.element) && route.element.type === component)
  );
}

/**
 * Every leaf of the tree (a route without children: a page, an index route or a pathless route)
 * with its full path and the guards in its chain of ancestors. Leaves, not routes with a path:
 * an index or pathless page next to a guard instead of under it would otherwise be skipped
 * (security review L1 of PR-2b-1).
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
    if (route.children !== undefined && route.children.length > 0) {
      return pages(route.children, path, chain);
    }
    const kind = route.index ? " (index)" : route.path === undefined ? " (no path)" : "";
    return [
      {
        path,
        name: path + kind,
        guarded: chain.some((r) => renders(r, RequireSession)),
        member: chain.some((r) => renders(r, RequireMembership)),
      },
    ];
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
      // Layouts are not leaves: the shell of /orgs/:orgId sits above the guard (Р-2b-7), but
      // every page, index route or pathless route below it must have the guard in its chain.
      expect(page.member).toBe(page.path.includes(":orgId"));
    },
  );

  test("the organization's index is checked as a leaf", () => {
    expect(PAGES.map((page) => page.name)).toContain("/orgs/:orgId (index)");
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
