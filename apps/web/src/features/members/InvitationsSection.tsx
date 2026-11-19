import { cn } from "@/shared/lib/cn";
import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  getGetOrganizationQueryKey,
  getListInvitationsQueryKey,
  type InvitationOut,
  type Role,
  useCreateInvitation,
  useListInvitations,
  useRevokeInvitation,
} from "api-client";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import {
  errorMessage,
  INVITATION_MESSAGES,
  invitationErrorMessage,
  invitationOriginWarning,
} from "@/shared/api/errors";
import { checkedInviteLink } from "@/shared/auth/invite-link";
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
import { Dialog, DialogContent, DialogFooter } from "@/shared/ui/dialog";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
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
import { canInvite, canRevoke, ROLE_LABEL } from "./permissions";

/** A refusal that means the page is out of date: the organization (role) is asked again. */
const STALE_CODES = new Set(["forbidden", "not_found"]);
const STATUS_LABEL: Record<InvitationOut["status"], string> = {
  pending: "Pending",
  accepted: "Accepted",
  revoked: "Revoked",
  expired: "Expired",
};
const expires = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

/**
 * Invitations of the organization, for admins and owners only (the members page renders this
 * section only then, and the list query is enabled only then: a member asks nothing). Creating
 * one shows its link once; revoking goes through a confirmation. A refusal on the server's side
 * (the role changed meanwhile) is reported to the page (`onRefused`), which keeps the text even
 * when this section disappears with the role (plan review M8).
 */
export function InvitationsSection({ onRefused }: { onRefused: (text: string) => void }) {
  const org = useOrg();
  const queryClient = useQueryClient();
  const allowed = canInvite(org.role);
  const list = useListInvitations<InvitationOut[], unknown>(org.id, {
    query: { enabled: allowed },
  });
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<InvitationOut | null>(null);
  const [revokeError, setRevokeError] = useState<unknown>(null);
  const revoke = useRevokeInvitation<unknown>({ mutation: { gcTime: 0 } });
  const heading = useRef<HTMLHeadingElement>(null);

  const reloadList = () => {
    void queryClient.invalidateQueries({ queryKey: getListInvitationsQueryKey(org.id) });
  };
  const reloadAfterRefusal = (error: unknown) => {
    reloadList();
    if (error instanceof ApiError && STALE_CODES.has(error.code)) {
      void queryClient.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
    }
  };

  // The list answering 403 means the role is no longer enough: let the guard ask again (M8).
  const listError = list.error;
  useEffect(() => {
    if (listError instanceof ApiError && listError.status === 403) {
      void queryClient.invalidateQueries({ queryKey: getGetOrganizationQueryKey(org.id) });
    }
  }, [listError, org.id, queryClient]);

  if (!allowed) return null;

  const confirmRevoke = () => {
    if (revoking === null) return;
    setRevokeError(null);
    revoke.mutate(
      { orgId: org.id, invitationId: revoking.id },
      {
        onSuccess: () => {
          revoke.reset();
          setRevoking(null);
          reloadList();
        },
        onError: (error) => {
          revoke.reset();
          setRevokeError(error);
          reloadAfterRefusal(error);
        },
      },
    );
  };

  return (
    <section aria-labelledby="invitations-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2
          id="invitations-heading"
          ref={heading}
          tabIndex={-1}
          className="text-title font-semibold outline-none"
        >
          Invitations
        </h2>
        <Button
          onClick={() => {
            setCreating(true);
          }}
        >
          Invite…
        </Button>
      </div>
      <InvitationsTable
        state={list}
        actorRole={org.role}
        onRevoke={(invitation) => {
          setRevokeError(null);
          setRevoking(invitation);
        }}
      />
      {creating && (
        <InviteDialog
          orgId={org.id}
          onClose={() => {
            setCreating(false);
          }}
          onCreatedOrUnknown={reloadList}
          onRefused={(error) => {
            setCreating(false);
            onRefused(invitationErrorMessage("create", error));
            reloadAfterRefusal(error);
          }}
        />
      )}
      <AlertDialog
        open={revoking !== null}
        onOpenChange={closeUnlessBusy(revoke.isPending, () => {
          setRevoking(null);
          setRevokeError(null);
        })}
      >
        {revoking !== null && (
          <AlertDialogContent
            title={`Revoke the invitation for ${revoking.email}?`}
            description="Its link stops working at once. To invite them again, create a new invitation."
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
            }}
          >
            {revokeError !== null && (
              <Alert variant="destructive">{invitationErrorMessage("revoke", revokeError)}</Alert>
            )}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={revoke.isPending || undefined} />
              <AlertDialogDestructive busy={revoke.isPending} onClick={confirmRevoke}>
                Revoke invitation
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </section>
  );
}

function InvitationsTable({
  state,
  actorRole,
  onRevoke,
}: {
  state: UseQueryResult<InvitationOut[], unknown>;
  actorRole: Role;
  onRevoke: (invitation: InvitationOut) => void;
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
  if (state.data.length === 0) {
    return <p className="text-muted-foreground">No invitations. Invite someone to join.</p>;
  }
  return (
    <Table aria-labelledby="invitations-heading">
      <TableHeader className={HEADER_FROM_MD}>
        <TableRow>
          <TableHead>E-mail</TableHead>
          <TableHead className={FROM_MD}>Role</TableHead>
          <TableHead className={FROM_MD}>Status</TableHead>
          <TableHead className={FROM_MD}>Expires</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {state.data.map((invitation) => (
          <TableRow key={invitation.id}>
            <TableCell className={MAIN_CELL}>
              {invitation.email}
              <TableMeta
                values={[
                  ROLE_LABEL[invitation.role],
                  STATUS_LABEL[invitation.status],
                  `Expires ${expires.format(new Date(invitation.expires_at))}`,
                ]}
              />
            </TableCell>
            <TableCell className={FROM_MD}>{ROLE_LABEL[invitation.role]}</TableCell>
            {/* The server's status (by its clock), not a comparison with this computer's. */}
            <TableCell className={FROM_MD}>{STATUS_LABEL[invitation.status]}</TableCell>
            <TableCell className={cn("font-data", FROM_MD)}>
              {expires.format(new Date(invitation.expires_at))}
            </TableCell>
            <TableCell className="text-right">
              {invitation.status === "pending" && canRevoke(actorRole, invitation.role) && (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={`Revoke the invitation for ${invitation.email}`}
                  onClick={() => {
                    onRevoke(invitation);
                  }}
                >
                  Revoke…
                </Button>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

type CopyState = "idle" | "copied" | "failed";

/**
 * Create an invitation. While the request is on its way the dialog cannot be closed (its link
 * would be lost). The link comes only from the callback given to `mutate()`, lives in this
 * dialog's state, is shown once as read-only text (not a link to follow) and is gone when the
 * dialog closes; the mutation keeps nothing (gcTime 0, reset()).
 */
function InviteDialog({
  orgId,
  onClose,
  onCreatedOrUnknown,
  onRefused,
}: {
  orgId: string;
  onClose: () => void;
  onCreatedOrUnknown: () => void;
  onRefused: (error: unknown) => void;
}) {
  const create = useCreateInvitation<unknown>({ mutation: { gcTime: 0 } });
  const [email, setEmail] = useState("");
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copy, setCopy] = useState<CopyState>("idle");
  // The link's origin when it is not this page's (a misconfigured allowed_origin).
  const [elsewhere, setElsewhere] = useState<string | null>(null);
  const busy = create.isPending;

  const close = () => {
    if (busy) return;
    setLink(null);
    onClose();
  };

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    setError(null);
    create.mutate(
      { orgId, data: { email } },
      {
        onSuccess: (created) => {
          create.reset();
          onCreatedOrUnknown();
          const checked = checkedInviteLink(created.link);
          if (checked === null) {
            setError(INVITATION_MESSAGES.unreadable_link);
            return;
          }
          // Shown anyway (it exists and cannot be shown again), with a warning (decision 2026-11-17).
          const origin = new URL(checked).origin;
          setElsewhere(origin === window.location.origin ? null : origin);
          setLink(checked);
        },
        onError: (failure) => {
          create.reset();
          if (failure instanceof TypeError) {
            // No answer: it may exist without a link anyone can see. The list tells.
            onCreatedOrUnknown();
            setError(INVITATION_MESSAGES.unconfirmed);
            return;
          }
          if (failure instanceof ApiError && STALE_CODES.has(failure.code)) {
            onRefused(failure);
            return;
          }
          setError(invitationErrorMessage("create", failure));
        },
      },
    );
  };

  const copyLink = () => {
    if (link === null) return;
    navigator.clipboard.writeText(link).then(
      () => {
        setCopy("copied");
      },
      () => {
        setCopy("failed");
      },
    );
  };

  return (
    <Dialog open onOpenChange={closeUnlessBusy(busy, close)}>
      <DialogContent
        title="Invite to the organization"
        description={
          link === null
            ? "They get a link to join as a member; change their role on this page once they have joined. The link is shown only once."
            : "Copy the link now and send it yourself: it is not shown again."
        }
        onEscapeKeyDown={(event) => {
          if (busy) event.preventDefault();
        }}
        onInteractOutside={(event) => {
          event.preventDefault();
        }}
      >
        {link === null ? (
          <form className="flex flex-col gap-4" onSubmit={submit}>
            <Field label="E-mail">
              {(control) => (
                <Input
                  {...control}
                  type="email"
                  name="email"
                  autoComplete="off"
                  required
                  value={email}
                  onChange={(event) => {
                    setEmail(event.target.value);
                  }}
                />
              )}
            </Field>
            {error !== null && <Alert variant="destructive">{error}</Alert>}
            <DialogFooter>
              <Button variant="secondary" aria-disabled={busy || undefined} onClick={close}>
                Cancel
              </Button>
              <Button type="submit" busy={busy}>
                Create invitation
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <div className="flex flex-col gap-4">
            <Field label="Invitation link">
              {(control) => (
                <Input
                  {...control}
                  readOnly
                  value={link}
                  onFocus={(event) => {
                    event.target.select();
                  }}
                />
              )}
            </Field>
            {elsewhere !== null && <Alert>{invitationOriginWarning(elsewhere)}</Alert>}
            {copy === "copied" && <p role="status">Copied.</p>}
            {copy === "failed" && (
              <Alert variant="destructive">
                Could not copy. Select the link and copy it manually.
              </Alert>
            )}
            <DialogFooter>
              <Button variant="secondary" onClick={copyLink}>
                Copy link
              </Button>
              <Button onClick={close}>Done</Button>
            </DialogFooter>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
