import { checkedInviteLink, inviteLinkFor, tokenFromHash } from "./invite-link";

const longest = "a".repeat(128);

test.each([
  ["#token=abc", "abc"],
  ["#x=1&token=abc", "abc"],
  ["#token=Ab-_09", "Ab-_09"],
  [`#token=${longest}`, longest],
  // Not the shape the API issues (security review LOW-2 of PR-2b-2a): never sent.
  [`#token=${longest}b`, null],
  ["#token=a%2Bb", null],
  ["#token=a+b", null],
  ["#token=a%20b", null],
  ["#token=%3Cscript%3E", null],
  ["#token=", null],
  ["#", null],
  ["", null],
  ["#tok=abc", null],
])("%j gives %j", (hash, token) => {
  expect(tokenFromHash(hash)).toBe(token);
});

describe("checkedInviteLink: what the invitation page would accept", () => {
  const token = "Ab-_09".repeat(5);

  test.each([
    [`http://localhost:5173/invite#token=${token}`, true],
    [`https://app.example/invite#token=${token}`, true],
    [`https://app.example/invite#token=${token}x+y`, false],
    [`https://app.example/invite#token=`, false],
    [`https://app.example/invite`, false],
    [`https://app.example/other#token=${token}`, false],
    [`https://app.example/invite?token=${token}`, false],
    [`https://app.example/invite?x=1#token=${token}`, false],
    ["not a link", false],
  ])("%s: %s", (link, ok) => {
    expect(checkedInviteLink(link)).toBe(ok ? link : null);
  });

  test("a link it accepts gives the invitation page the same token", () => {
    const link = `http://localhost:5173/invite#token=${token}`;
    const accepted = checkedInviteLink(link);
    expect(accepted).not.toBeNull();
    expect(tokenFromHash(new URL(accepted ?? "").hash)).toBe(token);
  });
});

describe("checkedInviteLink: web links only, normalized (security review LOW-2 of PR-2b-2b)", () => {
  const token = "Ab-_09".repeat(5);

  test.each([
    ["javascript:", `javascript:/invite#token=${token}`],
    ["data:", `data:/invite#token=${token}`],
    ["file:", `file:///invite#token=${token}`],
    ["ftp:", `ftp://app.example/invite#token=${token}`],
    ["a user name", `https://user@app.example/invite#token=${token}`],
    ["a user name and password", `https://user:pw@app.example/invite#token=${token}`],
    ["an empty password", `https://user:@app.example/invite#token=${token}`],
  ])("%s is refused", (_name, link) => {
    expect(checkedInviteLink(link)).toBeNull();
  });

  test.each([
    [
      "an upper-case scheme and host",
      `HTTPS://APP.Example/invite#token=${token}`,
      `https://app.example/invite#token=${token}`,
    ],
    [
      "surrounding spaces",
      `  https://app.example/invite#token=${token}\n`,
      `https://app.example/invite#token=${token}`,
    ],
    [
      "dot segments",
      `https://app.example/a/../invite#token=${token}`,
      `https://app.example/invite#token=${token}`,
    ],
    [
      "an empty query mark (dropped: the link is rebuilt)",
      `https://app.example/invite?#token=${token}`,
      `https://app.example/invite#token=${token}`,
    ],
    [
      "other fragment parameters (dropped)",
      `https://app.example/invite#x=1&token=${token}&y=%3Cb%3E`,
      `https://app.example/invite#token=${token}`,
    ],
    [
      "a default port (dropped by the parser)",
      `https://app.example:443/invite#token=${token}`,
      `https://app.example/invite#token=${token}`,
    ],
  ])(
    "%s: the link rebuilt from origin and token is returned, not the raw string",
    (_name, link, href) => {
      expect(checkedInviteLink(link)).toBe(href);
    },
  );
});

test("inviteLinkFor builds what the invitation page parses back", () => {
  const token = "Ab-_09".repeat(5);
  const link = inviteLinkFor("http://localhost:5173", token);
  expect(link).toBe(`http://localhost:5173/invite#token=${token}`);
  expect(tokenFromHash(new URL(link).hash)).toBe(token);
  expect(checkedInviteLink(link)).toBe(link);
});
