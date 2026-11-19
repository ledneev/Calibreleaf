import { useQueryClient } from "@tanstack/react-query";
import { ApiError, getGetSessionQueryKey, IdentityChanged, useGetOrganization } from "api-client";
import { useEffect } from "react";
import { Outlet, useParams } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { NotFoundPage } from "@/shared/layout/NotFoundPage";
import { isCanonicalUuid } from "@/shared/lib/uuid";
import { OrgContext } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Spinner } from "@/shared/ui/spinner";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/**
 * Layout route over every page of `/orgs/:orgId` (decision Р-2b-2). The organization and the
 * user's role in it come from `GET /api/orgs/{orgId}` and reach the pages through `useOrg()`.
 * In order:
 * 1. An id the API would not write (not a lower-case UUID): not found, no request.
 * 2. `404`: not found, also when older data is cached (the user was removed meanwhile, plan
 *    review M6). The API answers the same for a missing organization and a foreign one. Nothing
 *    is removed from the cache here: removing a query this component observes rebuilds it on
 *    the next render and asks again (fact check of plan v2, (a)).
 * 3. `401` or another user: the session guard above takes over; wait for it.
 * 4. Data: the pages. A failed background refetch (5xx, network) keeps them (decision Р7).
 * 5. No data yet: loading; an error without data: an error with a retry.
 */
export function RequireMembership() {
  const { orgId } = useParams();
  if (!isCanonicalUuid(orgId)) return <NotFoundPage kind="organization" />;
  return <Membership orgId={orgId} />;
}

function Membership({ orgId }: { orgId: string }) {
  // No placeholderData: the role of the previous organization must never show under this one.
  const org = useGetOrganization(orgId);
  const { error } = org;
  const notFound = error instanceof ApiError && error.status === 404;

  // A 404 means the session's list of organizations may be out of date (the user was removed or
  // left): ask for a fresh session, so "/" and the switcher stop naming this one (PR-2b-1
  // security review L2). Invalidating removes nothing, so no observer rebuilds a query.
  const queryClient = useQueryClient();
  useEffect(() => {
    if (notFound) void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
  }, [notFound, orgId, queryClient]);

  if (notFound) {
    return <NotFoundPage kind="organization" />;
  }
  if ((error instanceof ApiError && error.status === 401) || error instanceof IdentityChanged) {
    return <OrgLoading />;
  }
  if (org.data !== undefined) {
    // The pages get only the organization the URL names: an answer for another id (a cache entry
    // under the wrong key, a proxy mix-up) is not found, never shown under this address
    // (PR-2b-1 security review I4).
    if (org.data.id !== orgId) return <NotFoundPage kind="organization" />;
    return (
      <OrgContext value={org.data}>
        <Outlet />
      </OrgContext>
    );
  }
  if (org.isPending) return <OrgLoading />;
  return (
    <div className={PAGE_PADDING}>
      <Alert variant="destructive">
        <span>{errorMessage(error)}</span>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => {
            void org.refetch();
          }}
        >
          Try again
        </Button>
      </Alert>
    </div>
  );
}

function OrgLoading() {
  return (
    <div
      aria-busy="true"
      className={cn("flex items-center gap-2 text-label text-muted-foreground", PAGE_PADDING)}
    >
      <Spinner />
      <span>Loading…</span>
    </div>
  );
}
