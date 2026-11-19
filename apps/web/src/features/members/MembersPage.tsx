import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  getGetOrganizationQueryKey,
  getGetSessionQueryKey,
  getListInvitationsQueryKey,
  getListMembersQueryKey,
  type MemberOut,
  type Role,
  useChangeMemberRole,
  useLeaveOrganization,
  useListMembers,
  useRemoveMember,
} from "api-client";
import { useRef, useState } from "react";
import { useNavigate } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { forgetOrganization } from "@/shared/org/forget-organization";
import { useOrg } from "@/shared/org/org-context";
import { Alert } from "@/shared/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
} from "@/shared/ui/alert-dialog";
import { Button } from "@/shared/ui/button";
import { closeUnlessBusy } from "@/shared/ui/close-guard";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";
import { blockOpeningWhile } from "@/shared/ui/menu-trigger";
import { Spinner } from "@/shared/ui/spinner";
import {
  FROM_MD,
  HEADER_FROM_MD,
  MAIN_CELL,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableMeta,
  TableRow,
} from "@/shared/ui/table";
import { InvitationsSection } from "./InvitationsSection";
import { ROLE_LABEL, rowActions } from "./permissions";
import { cn } from "@/shared/lib/cn";
import { PAGE_PADDING } from "@/shared/layout/page-padding";

/** The server refused because what the page showed is out of date (Р-2b-13, I2, M2, M3). */
const STALE_CODES = new Set(["forbidden", "not_found", "last_owner"]);

const joined = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

/**
 * Members of the organization in the URL. Actions follow the user's role from `useOrg()` and the
 * target's role, as the server's rules do (permissions.ts); a refusal anyway (roles changed in
 * the meantime) shows a text on the page and reloads the organization, the members, its
 * invitations and the session, so the buttons follow the fresh roles. Role change and removal are
 * sensitive: the fetch wrapper asks for the password and repeats them.
 */
export function MembersPage() {
  const org = useOrg();
  const me = useSessionData()?.user.id;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const members = useListMembers<MemberOut[], unknown>(org.id);

  const changeRole = useChangeMemberRole<unknown>({ mutation: { gcTime: 0 } });
  const removeMember = useRemoveMember<unknown>({ mutation: { gcTime: 0 } });
  const leave = useLeaveOrganization<unknown>({ mutation: { gcTime: 0 } });

  const [pageError, setPageError] = useState<unknown>(null);
  // A refused invitation action: kept here, the invitations section may vanish with the role.
  const [invitationNotice, setInvitationNotice] = useState<string | null>(null);
  const [removing, setRemoving] = useState<MemberOut | null>(null);
  const [leaving, setLeaving] = useState(false);
  const [dialogError, setDialogError] = useState<unknown>(null);
  // Where focus goes when a confirmation closes: its trigger is a menu item that is gone by then
  // (fact check 2 of the PR-2b-2 plan, 2e).
  const heading = useRef<HTMLHeadingElement>(null);

  const reloadAfterChange = () => {
    void queryClient.invalidateQueries({ queryKey: getListMembersQueryKey(org.id) });
    // A demotion or removal revokes the target's invitations above their new role (L2).
    void queryClient.invalidateQueries({ queryKey: getListInvitationsQueryKey(org.id) });
    void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
  };
  const reloadAfterRefusal = (error: unknown) => {
    reloadAfterChange();
    if (error instanceof ApiError && STALE_CODES.has(error.code)) {
      // The user's own role (or membership) may have changed: the guard asks again.
      void queryClient.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
    }
  };

  const setRole = (member: MemberOut, role: Role) => {
    setPageError(null);
    changeRole.mutate(
      { orgId: org.id, userId: member.user_id, data: { role } },
      {
        onSuccess: () => {
          changeRole.reset();
          reloadAfterChange();
        },
        onError: (error) => {
          changeRole.reset();
          setPageError(error);
          reloadAfterRefusal(error);
        },
      },
    );
  };

  const confirmRemove = () => {
    if (removing === null) return;
    setDialogError(null);
    removeMember.mutate(
      { orgId: org.id, userId: removing.user_id },
      {
        onSuccess: () => {
          removeMember.reset();
          setRemoving(null);
          reloadAfterChange();
        },
        onError: (error) => {
          removeMember.reset();
          setDialogError(error);
          reloadAfterRefusal(error);
        },
      },
    );
  };

  const confirmLeave = () => {
    setDialogError(null);
    leave.mutate(
      { orgId: org.id },
      {
        onSuccess: () => {
          leave.reset();
          // The session lists the organizations "/" chooses from: ask again, without waiting
          // ("/" waits for it). The organization's queries go once its pages are gone (L1).
          void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
          void Promise.resolve(navigate("/", { replace: true })).then(() => {
            forgetOrganization(queryClient, org.id);
          });
        },
        onError: (error) => {
          leave.reset();
          setDialogError(error);
        },
      },
    );
  };

  // Remove and leave stay open while on their way: a refusal must land in the open dialog.
  const dialogBusy = removeMember.isPending || leave.isPending;
  const closeDialogs = () => {
    setRemoving(null);
    setLeaving(false);
    setDialogError(null);
  };

  return (
    <section aria-labelledby="members-heading" className={cn("flex flex-col gap-4", PAGE_PADDING)}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1
          id="members-heading"
          ref={heading}
          tabIndex={-1}
          className="font-heading text-headline outline-none"
        >
          Members
        </h1>
        <Button
          variant="secondary"
          onClick={() => {
            setDialogError(null);
            setLeaving(true);
          }}
        >
          Leave organization…
        </Button>
      </div>
      {pageError !== null && <Alert variant="destructive">{errorMessage(pageError)}</Alert>}
      {invitationNotice !== null && <Alert variant="destructive">{invitationNotice}</Alert>}
      <MembersTable
        state={members}
        actorRole={org.role}
        me={me}
        busyUserId={changeRole.isPending ? changeRole.variables.userId : undefined}
        // One observer per mutation for the whole page: a second mutate() replaces the callbacks
        // of a call still on its way (query-core MutationObserver.mutate), and its answer, a
        // refusal included, would be lost. So no row's menu opens while any change is pending.
        menusBlocked={changeRole.isPending || removeMember.isPending || leave.isPending}
        onRole={setRole}
        onRemove={(member) => {
          setDialogError(null);
          setRemoving(member);
        }}
      />

      <InvitationsSection onRefused={setInvitationNotice} />

      <AlertDialog
        open={removing !== null || leaving}
        onOpenChange={closeUnlessBusy(dialogBusy, closeDialogs)}
      >
        {removing !== null ? (
          <AlertDialogContent
            title={`Remove ${removing.email}?`}
            description="They lose access to this organization at once. To bring them back, invite them again."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
            }}
          >
            {dialogError !== null && (
              <Alert variant="destructive">{errorMessage(dialogError)}</Alert>
            )}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={dialogBusy || undefined} />
              <AlertDialogDestructive busy={removeMember.isPending} onClick={confirmRemove}>
                Remove member
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        ) : (
          <AlertDialogContent
            title={`Leave ${org.name}?`}
            description="You lose access to its projects and datasets at once. To come back, you need a new invitation."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
            }}
          >
            {dialogError !== null && (
              <Alert variant="destructive">{errorMessage(dialogError)}</Alert>
            )}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={dialogBusy || undefined} />
              <AlertDialogDestructive busy={leave.isPending} onClick={confirmLeave}>
                Leave organization
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </section>
  );
}

function MembersTable({
  state,
  actorRole,
  me,
  busyUserId,
  menusBlocked,
  onRole,
  onRemove,
}: {
  state: UseQueryResult<MemberOut[], unknown>;
  actorRole: Role;
  me: string | undefined;
  busyUserId: string | undefined;
  menusBlocked: boolean;
  onRole: (member: MemberOut, role: Role) => void;
  onRemove: (member: MemberOut) => void;
}) {
  if (state.data === undefined) {
    if (state.isPending) {
      return (
        <div aria-busy="true" className="flex items-center gap-2 text-label text-muted-foreground">
          <Spinner />
          <span>Loading…</span>
        </div>
      );
    }
    return (
      <Alert variant="destructive">
        <span>{errorMessage(state.error)}</span>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => {
            void state.refetch();
          }}
        >
          Try again
        </Button>
      </Alert>
    );
  }
  // A member list is never empty for a member (the user is in it); the case is still handled.
  if (state.data.length === 0) return <p className="text-muted-foreground">No members.</p>;
  return (
    <Table>
      <TableHeader className={HEADER_FROM_MD}>
        <TableRow>
          <TableHead>E-mail</TableHead>
          <TableHead className={FROM_MD}>Role</TableHead>
          <TableHead className={FROM_MD}>Joined</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {state.data.map((member) => {
          const self = member.user_id === me;
          const actions = rowActions(actorRole, member.role, self);
          const offered = actions.roles.length > 0 || actions.canRemove;
          return (
            <TableRow key={member.user_id}>
              <TableCell className={MAIN_CELL}>
                {member.email}
                {self && <span className="text-muted-foreground"> (you)</span>}
                <TableMeta
                  values={[
                    ROLE_LABEL[member.role],
                    `Joined ${joined.format(new Date(member.joined_at))}`,
                  ]}
                />
              </TableCell>
              <TableCell className={FROM_MD}>{ROLE_LABEL[member.role]}</TableCell>
              <TableCell className={cn("font-data", FROM_MD)}>
                {joined.format(new Date(member.joined_at))}
              </TableCell>
              <TableCell className="text-right">
                {offered && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild {...blockOpeningWhile(menusBlocked)}>
                      <Button
                        variant="ghost"
                        size="sm"
                        busy={busyUserId === member.user_id}
                        aria-label={`Actions for ${member.email}`}
                      >
                        Actions ▾
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent>
                      {actions.roles.length > 0 && (
                        <>
                          <DropdownMenuLabel>Role</DropdownMenuLabel>
                          <DropdownMenuRadioGroup
                            value={member.role}
                            onValueChange={(value) => {
                              const role = actions.roles.find((r) => r === value);
                              if (role !== undefined) onRole(member, role);
                            }}
                          >
                            {[member.role, ...actions.roles].map((role) => (
                              <DropdownMenuRadioItem key={role} value={role}>
                                {ROLE_LABEL[role]}
                              </DropdownMenuRadioItem>
                            ))}
                          </DropdownMenuRadioGroup>
                        </>
                      )}
                      {actions.canRemove && (
                        <>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            destructive
                            onSelect={() => {
                              onRemove(member);
                            }}
                          >
                            Remove from organization…
                          </DropdownMenuItem>
                        </>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
