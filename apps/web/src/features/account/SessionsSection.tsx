import { cn } from "@/shared/lib/cn";
import { useQueryClient } from "@tanstack/react-query";
import {
  getListSessionsQueryKey,
  type SessionInfo,
  useListSessions,
  useRevokeOtherSessions,
  useRevokeSession,
} from "api-client";
import { useRef, useState } from "react";
import { accountErrorMessage, errorMessage } from "@/shared/api/errors";
import { useLeaveSignedOut } from "@/shared/auth/leave-signed-out";
import { peekSessionEnd } from "@/shared/auth/session-end";
import { forgetSessionAndAskAgain, isSessionAlreadyGone } from "@/shared/auth/session-gone";
import { Alert } from "@/shared/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDestructive,
  AlertDialogFooter,
} from "@/shared/ui/alert-dialog";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { closeUnlessBusy } from "@/shared/ui/close-guard";
import { Spinner } from "@/shared/ui/spinner";
import {
  FROM_MD,
  HEADER_FROM_MD,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableMeta,
  TableRow,
} from "@/shared/ui/table";

const when = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });

type Confirming = { kind: "one"; session: SessionInfo } | { kind: "others" } | null;

/**
 * The user's live sessions (`GET /sessions`, the current one marked by the server). Ending one,
 * or all others, goes through a confirmation. Ending this tab's own session is signing out: the
 * wrapper drops the token on its `204`, and the page leaves the way the account menu does
 * (useLeaveSignedOut, Р-2b-11). Device and address are shown as text only.
 */
export function SessionsSection() {
  const queryClient = useQueryClient();
  const sessions = useListSessions();
  const revokeOne = useRevokeSession<unknown>({ mutation: { gcTime: 0 } });
  const revokeOthers = useRevokeOtherSessions({ mutation: { gcTime: 0 } });
  const leave = useLeaveSignedOut();
  const [confirming, setConfirming] = useState<Confirming>(null);
  const [error, setError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const busy = revokeOne.isPending || revokeOthers.isPending;

  const reloadList = () => {
    void queryClient.invalidateQueries({ queryKey: getListSessionsQueryKey() });
  };
  const ask = (next: Confirming) => {
    setError(null);
    setConfirming(next);
  };

  const confirm = () => {
    if (confirming === null) return;
    setError(null);
    if (confirming.kind === "others") {
      revokeOthers.mutate(undefined, {
        onSuccess: () => {
          revokeOthers.reset();
          setConfirming(null);
          reloadList();
        },
        onError: (failure) => {
          revokeOthers.reset();
          if (isSessionAlreadyGone(failure)) return;
          setError(accountErrorMessage("revoke_others", failure));
          reloadList();
        },
      });
      return;
    }
    const own = confirming.session.current;
    revokeOne.mutate(
      { sessionId: confirming.session.id },
      {
        onSuccess: () => {
          revokeOne.reset();
          if (own) {
            leave();
            return;
          }
          setConfirming(null);
          reloadList();
        },
        onError: (failure) => {
          revokeOne.reset();
          if (isSessionAlreadyGone(failure)) {
            // As on sign-out: an event already sent the guard to sign-in; without one, ask.
            if (peekSessionEnd() === null) forgetSessionAndAskAgain(queryClient);
            return;
          }
          setError(accountErrorMessage("revoke", failure));
          reloadList();
        },
      },
    );
  };

  const others = sessions.data?.filter((session) => !session.current) ?? [];

  return (
    <section aria-labelledby="sessions-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2
          id="sessions-heading"
          ref={heading}
          tabIndex={-1}
          className="text-title font-semibold outline-none"
        >
          Sessions
        </h2>
        {others.length > 0 && (
          <Button
            variant="secondary"
            onClick={() => {
              ask({ kind: "others" });
            }}
          >
            Sign out all other sessions…
          </Button>
        )}
      </div>
      <SessionsTable
        sessions={sessions.data}
        isPending={sessions.isPending}
        error={sessions.error}
        onRetry={() => {
          void sessions.refetch();
        }}
        onRevoke={(session) => {
          ask({ kind: "one", session });
        }}
      />
      <AlertDialog
        open={confirming !== null}
        onOpenChange={closeUnlessBusy(busy, () => {
          setConfirming(null);
          setError(null);
        })}
      >
        {confirming !== null && (
          <AlertDialogContent
            title={confirmTitle(confirming)}
            description={confirmDescription(confirming)}
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              heading.current?.focus();
            }}
          >
            {error !== null && <Alert variant="destructive">{error}</Alert>}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={busy || undefined} />
              <AlertDialogDestructive busy={busy} onClick={confirm}>
                {confirming.kind === "others" ? "Sign out other sessions" : "Sign out session"}
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </section>
  );
}

function confirmTitle(confirming: NonNullable<Confirming>): string {
  if (confirming.kind === "others") return "Sign out all other sessions?";
  return confirming.session.current ? "Sign out on this device?" : "Sign out this session?";
}

function confirmDescription(confirming: NonNullable<Confirming>): string {
  if (confirming.kind === "others") return "Every session except this one ends at once.";
  return confirming.session.current
    ? "This is the session you are using now: you will be signed out here."
    : "That device will have to sign in again.";
}

function SessionsTable({
  sessions,
  isPending,
  error,
  onRetry,
  onRevoke,
}: {
  sessions: SessionInfo[] | undefined;
  isPending: boolean;
  error: unknown;
  onRetry: () => void;
  onRevoke: (session: SessionInfo) => void;
}) {
  if (sessions === undefined) {
    if (isPending) {
      return (
        <div aria-busy="true" className="flex items-center gap-2 text-label text-muted-foreground">
          <Spinner />
          <span>Loading…</span>
        </div>
      );
    }
    return (
      <Alert variant="destructive">
        <span>{errorMessage(error)}</span>
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Try again
        </Button>
      </Alert>
    );
  }
  if (sessions.length === 0) {
    return <p className="text-muted-foreground">No active sessions.</p>;
  }
  return (
    <Table aria-labelledby="sessions-heading" className="md:table-fixed">
      <TableHeader className={HEADER_FROM_MD}>
        <TableRow>
          <TableHead className="md:w-2/5">Device</TableHead>
          <TableHead className={FROM_MD}>Address</TableHead>
          <TableHead className={FROM_MD}>Signed in</TableHead>
          <TableHead className={FROM_MD}>Last active</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {sessions.map((session) => (
          <TableRow key={session.id}>
            {/* Below md the layout is auto: the device takes all the room the button leaves
                (w-full) and still truncates (max-w-0). From md the layout is fixed. */}
            <TableCell className="max-md:w-full max-md:max-w-0">
              <div className="flex min-w-0 items-center gap-2">
                {/* Sent by the client: text only, cut to one line, the whole of it in the title. */}
                <span
                  data-testid="session-device"
                  className="min-w-0 truncate"
                  title={session.user_agent ?? undefined}
                >
                  {session.user_agent ?? "Unknown device"}
                </span>
                {session.current && <Badge>This device</Badge>}
              </div>
              <TableMeta
                values={[
                  session.ip ?? "Unknown",
                  `Signed in ${when.format(new Date(session.created_at))}`,
                  `Last active ${when.format(new Date(session.last_seen_at))}`,
                ]}
              />
            </TableCell>
            <TableCell className={cn("truncate font-data", FROM_MD)}>
              {session.ip ?? "Unknown"}
            </TableCell>
            <TableCell className={cn("font-data", FROM_MD)}>
              {when.format(new Date(session.created_at))}
            </TableCell>
            <TableCell className={cn("font-data", FROM_MD)}>
              {when.format(new Date(session.last_seen_at))}
            </TableCell>
            <TableCell className="text-right">
              <Button
                variant="ghost"
                size="sm"
                aria-label={
                  session.current
                    ? "Sign out on this device"
                    : `Sign out the session on ${session.user_agent ?? "an unknown device"}`
                }
                onClick={() => {
                  onRevoke(session);
                }}
              >
                Sign out…
              </Button>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
