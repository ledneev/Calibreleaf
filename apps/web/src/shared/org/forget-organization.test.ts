import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { forgetOrganization } from "./forget-organization";

const A = "0a000000-0000-4000-8000-00000000000a";
const B = "0b000000-0000-4000-8000-00000000000b";

test("drops one organization's queries, resets the observed ones, leaves the rest", () => {
  const queryClient = new QueryClient();
  for (const key of [
    `/api/orgs/${A}`,
    `/api/orgs/${A}/members`,
    `/api/orgs/${A}/invitations`,
    `/api/orgs/${B}`,
    `/api/orgs/${A}0`, // another id that only starts like A's
    "/api/auth/session",
  ]) {
    queryClient.setQueryData([key], { key });
  }
  const observer = new QueryObserver(queryClient, {
    queryKey: [`/api/orgs/${A}/members`],
    enabled: false,
  });
  const unsubscribe = observer.subscribe(() => undefined);

  forgetOrganization(queryClient, A);

  const cache = queryClient.getQueryCache();
  expect(cache.find({ queryKey: [`/api/orgs/${A}`] })).toBeUndefined();
  expect(cache.find({ queryKey: [`/api/orgs/${A}/invitations`] })).toBeUndefined();
  const observed = cache.find({ queryKey: [`/api/orgs/${A}/members`] });
  expect(observed?.state.data).toBeUndefined();
  for (const kept of [`/api/orgs/${B}`, `/api/orgs/${A}0`, "/api/auth/session"]) {
    expect(queryClient.getQueryData([kept])).toEqual({ key: kept });
  }
  unsubscribe();
});
