import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { getGetSessionQueryKey, type MyOrganization } from "api-client";
import type { PropsWithChildren } from "react";
import { sessionOf, USER_A, USER_B } from "@/test/harness";
import { OrgContext } from "./org-context";
import { useOrgRequest } from "./use-org-request";

const { session } = vi.hoisted(() => ({ session: { generation: 1 } }));
vi.mock("api-client", async (original) => ({
  ...(await original<typeof import("api-client")>()),
  getSessionGeneration: () => session.generation,
}));

const org: MyOrganization = { id: "org-a", name: "Acme", role: "admin" };

it.each(["organization", "role", "user", "generation", "unmount"] as const)(
  "invalidates an in-flight continuation after changing %s",
  (change) => {
    const client = new QueryClient();
    client.setQueryData(getGetSessionQueryKey(), sessionOf(USER_A, "test"));
    let currentOrg = org;
    const { result, rerender, unmount } = renderHook(useOrgRequest, {
      wrapper: ({ children }: PropsWithChildren) => (
        <QueryClientProvider client={client}>
          <OrgContext value={currentOrg}>{children}</OrgContext>
        </QueryClientProvider>
      ),
    });
    const inFlight = result.current();
    expect(inFlight.current()).toBe(true);
    switch (change) {
      case "organization":
        currentOrg = { ...org, id: "org-b" };
        rerender();
        break;
      case "role":
        currentOrg = { ...org, role: "member" };
        rerender();
        break;
      case "user":
        act(() => {
          client.setQueryData(getGetSessionQueryKey(), sessionOf(USER_B, "test"));
        });
        rerender();
        break;
      case "generation":
        session.generation += 1;
        break;
      case "unmount":
        unmount();
        break;
    }
    expect(inFlight.current()).toBe(false);
  },
);
