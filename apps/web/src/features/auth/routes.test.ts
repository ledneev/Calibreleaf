import { isPublicPath, safeNext, signInTarget } from "./routes";

const ORIGIN = "http://localhost:3000";
// Built from char codes: a "\t" or "\\" typed into a string is easy to get wrong (#17 R-L2).
const TAB = String.fromCharCode(9);
const BACKSLASH = String.fromCharCode(92);

describe("safeNext", () => {
  it.each([
    ["/projects?x=1", "/projects?x=1"],
    ["//evil.example/x", "/"],
    [`/${BACKSLASH}evil.example`, "/"],
    ["/%2F%2Fevil.example", "/%2F%2Fevil.example"],
    // Dot segments before "//" (security review F1): same origin, then "//evil.example".
    ["/.//evil.example", "/"],
    ["/..//evil.example", "/"],
    ["/%2e//evil.example", "/"],
    // Encoded dots are dot segments for URL too (re-review I3).
    ["/%2E//evil.example", "/"],
    ["/%2e%2e//evil.example", "/"],
    // ".%2F" is one segment, not a dot segment: an ordinary path on this origin.
    ["/.%2F/evil.example", "/.%2F/evil.example"],
    ["/x/..//evil.example", "/"],
    [`/.${BACKSLASH}/evil.example`, "/"],
    // An encoded backslash stays encoded: a path on this origin, like %2F above.
    ["/%5Cevil.example", "/%5Cevil.example"],
    [`/${TAB}/evil.example`, "/"],
    ["javascript:alert(1)", "/"],
    ["https://evil.example/projects", "/"],
    ["/projects#token=abc", "/projects"],
    ["/sign-in", "/"],
    ["/sign-in?x=1", "/"],
    ["/sign-in/", "/"],
    ["/Sign-In", "/"],
    // Any form the router opens as /sign-in (security review F2).
    ["/%73ign-in", "/"],
    ["/%53IGN-IN", "/"],
    // Decoded once by the router: "/%73ign-in" is not the sign-in page.
    ["/%2573ign-in", "/%2573ign-in"],
    ["", "/"],
  ])("next %j goes to %j", (next, expected) => {
    expect(safeNext(next, ORIGIN)).toBe(expected);
  });

  it("goes to / without next", () => {
    expect(safeNext(null, ORIGIN)).toBe("/");
  });

  it("checks that the escaped characters really are a tab and a backslash", () => {
    expect([TAB, BACKSLASH]).toEqual(["\t", "\\"]);
  });
});

describe("isPublicPath", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.each([
    ["/%73ign-in", true],
    ["/%53IGN-IN", true],
    ["/%2573ign-in", false],
    ["/sign-in", true],
    ["/sign-in/", true],
    ["/SIGN-IN", true],
    ["/", false],
    ["/projects", false],
    ["/sign-in/extra", false],
  ])("%j is public: %j", (pathname, expected) => {
    expect(isPublicPath(pathname)).toBe(expected);
  });

  it("a malformed encoding is not public and throws nothing", () => {
    // react-router matches the raw path. Whether it also warns is its own business (re-review
    // I3): the warning is only silenced here, not expected. It prints the path, so no secret may
    // ever sit in a path segment (re-review I2; /invite takes its token from the fragment).
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    expect(isPublicPath("/%E0%A4%A")).toBe(false);
    expect(safeNext("/%E0%A4%A", ORIGIN)).toBe("/%E0%A4%A");
  });
});

describe("signInTarget", () => {
  const current = { pathname: "/projects", search: "?x=1" };

  it("keeps the page as next for an expired session and a guest", () => {
    const expected = { pathname: "/sign-in", search: "?next=%2Fprojects%3Fx%3D1" };
    expect(signInTarget("session_expired", current)).toEqual(expected);
    expect(signInTarget(null, current)).toEqual(expected);
  });

  it("drops next after an identity change", () => {
    expect(signInTarget("identity_changed", current)).toEqual({ pathname: "/sign-in", search: "" });
  });

  it("round-trips through safeNext", () => {
    const { search } = signInTarget(null, current);
    expect(safeNext(new URLSearchParams(search).get("next"), ORIGIN)).toBe("/projects?x=1");
  });
});
