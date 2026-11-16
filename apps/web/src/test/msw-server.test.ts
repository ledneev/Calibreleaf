import { getGetSessionUrl, getSession, type SessionOut } from "api-client";
import { http, HttpResponse } from "msw/http";
import { server, takeUnhandledRequests } from "./msw-server";

const session: SessionOut = {
  user: { id: "u1", email: "alice@example.com" },
  organizations: [],
  csrf_token: "t1",
  reauthentication_remaining_seconds: 600,
};

describe("MSW test server", () => {
  it("answers a generated client call through a typed handler", async () => {
    let calls = 0;
    server.use(
      http.get<never, never, SessionOut>(getGetSessionUrl(), () => {
        calls += 1;
        return HttpResponse.json(session);
      }),
    );
    await expect(getSession()).resolves.toEqual(session);
    expect(calls).toBe(1);
  });

  it("records a request no handler answered", async () => {
    await expect(getSession()).rejects.toBeInstanceOf(TypeError);
    // Taken here so the check in test-setup.ts does not fail this test; any other test with an
    // unhandled request fails in afterEach.
    expect(takeUnhandledRequests()).toEqual([`GET ${location.origin}/api/auth/session`]);
  });
});
