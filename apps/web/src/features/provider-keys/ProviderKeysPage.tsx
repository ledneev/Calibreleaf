import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  createProviderKey,
  deleteProviderKey,
  getGetOrganizationQueryKey,
  getGetSessionQueryKey,
  getListProviderKeysQueryKey,
  getSessionGeneration,
  listProviderKeys,
  onUnauthenticated,
  type ProviderKeyManagerView,
  type ProviderKeyMemberView,
  replaceProviderKey,
  useListProviderKeys,
} from "api-client";
import { type MouseEvent, type SyntheticEvent, useEffect, useRef, useState } from "react";
import { errorMessage } from "@/shared/api/errors";
import { useSessionData } from "@/shared/auth/use-session-data";
import { PAGE_PADDING } from "@/shared/layout/page-padding";
import { cn } from "@/shared/lib/cn";
import { useOrg } from "@/shared/org/org-context";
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
import { Dialog, DialogContent, DialogFooter } from "@/shared/ui/dialog";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Spinner } from "@/shared/ui/spinner";
import {
  FROM_MD,
  HEADER_FROM_MD,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/shared/ui/table";

type KeyAction = { kind: "add" } | { kind: "replace" | "delete"; key: ProviderKeyManagerView };

const STATUS = {
  valid: { text: "Valid", variant: "pass" },
  unverified: { text: "Unverified", variant: "neutral" },
  invalid: { text: "Invalid", variant: "failed" },
} as const;

const STALE_ACCESS = new Set(["forbidden", "not_found"]);

function managerView(row: ProviderKeyMemberView): row is ProviderKeyManagerView {
  return "id" in row;
}

export function ProviderKeysPage() {
  const org = useOrg();
  const session = useSessionData();
  if (session === undefined) return null;
  const generation = getSessionGeneration();
  return (
    <ProviderKeys
      key={JSON.stringify([org.id, org.role, session.user.id, generation])}
      orgId={org.id}
      manager={org.role === "owner" || org.role === "admin"}
      generation={generation}
      userId={session.user.id}
    />
  );
}

function ProviderKeys({
  orgId,
  manager,
  generation,
  userId,
}: {
  orgId: string;
  manager: boolean;
  generation: number;
  userId: string;
}) {
  const cache = useQueryClient();
  const [action, setAction] = useState<KeyAction | null>(null);
  const [busy, setBusy] = useState(false);
  const [accessChanged, setAccessChanged] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const pending = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const apiKeyInput = useRef<HTMLInputElement>(null);
  const list = useListProviderKeys<ProviderKeyMemberView[], unknown>(orgId, {
    query: {
      queryKey: [
        ...getListProviderKeysQueryKey(orgId),
        manager ? "manager" : "member",
        userId,
        generation,
      ],
      enabled: !accessChanged,
      gcTime: 0,
      queryFn: async ({ signal }) => {
        const rows = await listProviderKeys(orgId, { signal });
        return manager
          ? rows
          : rows.map(({ provider, status, last_used_at }) => ({ provider, status, last_used_at }));
      },
    },
  });
  const denied = list.error instanceof ApiError && list.error.status === 404;
  const serverShowsMember = manager && list.data?.some((row) => !managerView(row));
  const allowEditing = manager && !serverShowsMember && !accessChanged && !denied;

  useEffect(() => {
    const cancel = () => {
      pending.current?.abort();
      pending.current = null;
    };
    const stop = onUnauthenticated(cancel);
    return () => {
      cancel();
      stop();
    };
  }, []);

  useEffect(() => {
    if (serverShowsMember || denied) {
      void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(orgId) });
      if (denied) void cache.invalidateQueries({ queryKey: getGetSessionQueryKey() });
    }
  }, [cache, denied, orgId, serverShowsMember]);

  const openAction = (event: MouseEvent<HTMLButtonElement>, next: KeyAction) => {
    if (pending.current !== null || !allowEditing) return;
    trigger.current = event.currentTarget;
    setFeedback(null);
    setProblem(null);
    setAction(next);
  };

  const close = () => {
    if (pending.current !== null) return;
    setAction(null);
    setProblem(null);
  };

  const restoreFocus = (event: Event) => {
    event.preventDefault();
    if (trigger.current?.isConnected) trigger.current.focus();
    else heading.current?.focus();
  };

  const begin = () => {
    if (!allowEditing || pending.current !== null) return null;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setProblem(null);
    return controller;
  };

  const finish = async (
    controller: AbortController,
    request: Promise<unknown>,
    message: string,
  ) => {
    const isCurrent = () =>
      pending.current === controller &&
      !controller.signal.aborted &&
      getSessionGeneration() === generation;
    try {
      await request;
      if (!isCurrent()) return;
      await list.refetch();
      if (!isCurrent()) return;
      setFeedback(message);
      setAction(null);
    } catch (failure) {
      if (!isCurrent()) return;
      const code = failure instanceof ApiError ? failure.code : null;
      if (code !== null && STALE_ACCESS.has(code)) {
        setAccessChanged(true);
        setAction(null);
        void cache.resetQueries({ queryKey: list.queryKey, exact: true });
        void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(orgId) });
        if (code === "not_found") {
          void cache.invalidateQueries({ queryKey: getGetSessionQueryKey() });
        }
      } else if (code === "provider_key_conflict") {
        await list.refetch();
        if (!isCurrent()) return;
        setAction(null);
      } else if (failure instanceof TypeError) {
        void list.refetch();
      } else if (
        code === "provider_key_authorization_changed" ||
        code === "provider_key_reauth_expired"
      ) {
        setAction(null);
        void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(orgId) });
        void list.refetch();
      }
      setProblem(
        failure instanceof TypeError
          ? "The result is unknown. Check the current key before trying again."
          : errorMessage(failure),
      );
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        setBusy(false);
      }
    }
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (action === null || action.kind === "delete" || pending.current !== null) return;
    const input = apiKeyInput.current;
    if (input === null || input.value === "") return;
    // Keep the secret in the current request only, including its initial re-auth wait.
    // TanStack stores metadata and never sees these request variables.
    const api_key = input.value;
    input.value = "";
    const controller = begin();
    if (controller === null) return;
    const options = { signal: controller.signal, retryCsrf: false as const };
    const request =
      action.kind === "add"
        ? createProviderKey(orgId, { provider: "groq", api_key }, options)
        : replaceProviderKey(
            orgId,
            action.key.provider,
            action.key.id,
            { api_key },
            { expected_revision: action.key.revision },
            options,
          );
    void finish(controller, request, "Groq API key saved.");
  };

  const remove = (row: ProviderKeyManagerView) => {
    const controller = begin();
    if (controller === null) return;
    const request = deleteProviderKey(
      orgId,
      row.provider,
      row.id,
      { expected_revision: row.revision },
      { signal: controller.signal },
    );
    void finish(controller, request, "Groq API key removed.");
  };

  return (
    <section
      aria-labelledby="provider-keys-heading"
      className={cn("flex flex-col gap-4", PAGE_PADDING)}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1
          id="provider-keys-heading"
          ref={heading}
          tabIndex={-1}
          className="font-heading text-headline focus:outline-2 focus:outline-offset-2 focus:outline-ring"
        >
          Provider keys
        </h1>
        {allowEditing && list.data?.length === 0 && !list.isError && (
          <Button
            busy={busy}
            onClick={(event) => {
              openAction(event, { kind: "add" });
            }}
          >
            Add Groq key
          </Button>
        )}
      </div>
      {feedback !== null && <Alert role="status">{feedback}</Alert>}
      {action === null && problem !== null && <Alert variant="destructive">{problem}</Alert>}
      {list.isPending && !accessChanged ? (
        <div aria-busy="true" className="flex items-center gap-2 text-muted-foreground">
          <Spinner /> <span>Loading provider keys…</span>
        </div>
      ) : list.isError && !accessChanged ? (
        <Alert variant="destructive">
          {errorMessage(list.error)}
          {!denied && (
            <Button variant="secondary" size="sm" onClick={() => void list.refetch()}>
              Try again
            </Button>
          )}
        </Alert>
      ) : (
        !accessChanged &&
        (list.data?.length === 0 ? (
          <p className="text-body text-muted-foreground">No provider keys have been added.</p>
        ) : (
          <div className="overflow-hidden rounded-md border border-border">
            <Table aria-label="Provider keys">
              <TableHeader className={HEADER_FROM_MD}>
                <TableRow>
                  <TableHead>Provider</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Last used</TableHead>
                  {allowEditing && <TableHead>Actions</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.data?.map((row) => {
                  const controls = allowEditing && managerView(row) ? row : null;
                  const state = STATUS[row.status];
                  const lastUsed = row.last_used_at
                    ? new Date(row.last_used_at).toLocaleString()
                    : "Never used";
                  const status = <Badge variant={state.variant}>{state.text}</Badge>;
                  return (
                    <TableRow key={row.provider}>
                      <TableCell>
                        <span className="font-semibold">{controls?.label ?? "Groq"}</span>
                        {controls !== null && (
                          <span className="ml-2 font-mono text-muted-foreground">
                            <span className="sr-only">Ends in </span>••••{controls.last4}
                          </span>
                        )}
                        <div className="mt-1 flex flex-wrap items-center gap-2 text-caption text-muted-foreground md:hidden">
                          {status}
                          <span>
                            <span className="sr-only">Last used </span>
                            {lastUsed}
                          </span>
                        </div>
                      </TableCell>
                      <TableCell className={FROM_MD}>{status}</TableCell>
                      <TableCell className={cn(FROM_MD, "font-mono tabular-nums")}>
                        {lastUsed}
                      </TableCell>
                      {controls !== null && (
                        <TableCell>
                          <div className="flex flex-wrap justify-end gap-2">
                            <Button
                              variant="secondary"
                              size="sm"
                              busy={busy}
                              onClick={(event) => {
                                openAction(event, { kind: "replace", key: controls });
                              }}
                            >
                              Replace
                            </Button>
                            <Button
                              variant="destructive"
                              size="sm"
                              busy={busy}
                              onClick={(event) => {
                                openAction(event, { kind: "delete", key: controls });
                              }}
                            >
                              Remove
                            </Button>
                          </div>
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        ))
      )}
      {!accessChanged && list.data?.some(({ status }) => status === "unverified") && (
        <p className="text-caption text-muted-foreground">
          The key is saved. Groq could not confirm it.
        </p>
      )}
      {allowEditing && (action?.kind === "add" || action?.kind === "replace") && (
        <Dialog open onOpenChange={closeUnlessBusy(busy, close)}>
          <DialogContent
            title={action.kind === "add" ? "Add Groq key" : "Replace Groq key"}
            description={
              action.kind === "add"
                ? "BenchPress checks this key with Groq before saving it."
                : "Saving replaces the current key for this organization."
            }
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              apiKeyInput.current?.focus();
            }}
            onCloseAutoFocus={restoreFocus}
            onInteractOutside={(event) => {
              event.preventDefault();
            }}
          >
            <form className="flex flex-col gap-4" onSubmit={submit}>
              <Field label="Groq API key">
                {(props) => (
                  <Input
                    {...props}
                    ref={apiKeyInput}
                    type={
                      typeof CSS !== "undefined" && CSS.supports("-webkit-text-security", "disc")
                        ? "text"
                        : "password"
                    }
                    className="[-webkit-text-security:disc]"
                    autoComplete="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    name="api_key"
                    required
                    readOnly={busy}
                  />
                )}
              </Field>
              {problem !== null && <Alert variant="destructive">{problem}</Alert>}
              <DialogFooter>
                <Button variant="secondary" aria-disabled={busy || undefined} onClick={close}>
                  Cancel
                </Button>
                <Button type="submit" busy={busy}>
                  Save key
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
      )}
      {allowEditing && action?.kind === "delete" && (
        <AlertDialog open onOpenChange={closeUnlessBusy(busy, close)}>
          <AlertDialogContent
            title="Remove Groq key?"
            description={
              <>
                The key ending in <span className="font-mono">{action.key.last4}</span> will be
                removed from this organization. This cannot be undone.
              </>
            }
            onCloseAutoFocus={restoreFocus}
          >
            {problem !== null && <Alert variant="destructive">{problem}</Alert>}
            <AlertDialogFooter>
              <AlertDialogCancel aria-disabled={busy || undefined} />
              <AlertDialogDestructive
                busy={busy}
                onClick={() => {
                  remove(action.key);
                }}
              >
                Remove key
              </AlertDialogDestructive>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </section>
  );
}
