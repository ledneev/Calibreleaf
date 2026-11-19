import { useQueryClient } from "@tanstack/react-query";
import {
  getGetSessionQueryKey,
  onUnauthenticated,
  ReauthenticationCancelled,
  setReauthenticationHandler,
  useReauthenticate,
} from "api-client";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { errorMessage, MESSAGES } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogClose, DialogContent, DialogFooter } from "@/shared/ui/dialog";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

interface Pending {
  resolve: () => void;
  reject: (error: unknown) => void;
}

/**
 * The re-authentication dialog (ADR-0006, "The fetch wrapper"). Mounted inside RequireSession,
 * so it goes away with the protected routes and its cleanup unregisters the handler, which makes
 * the wrapper reject the pending wait.
 *
 * Every way out settles the wait: success resolves it (the wrapper repeats the request); ×,
 * Cancel and Escape reject it with `ReauthenticationCancelled`; a session end of any kind
 * closes the dialog without sending the password, and so does the wrapper's cancel signal when it
 * gives the wait up without an event (a sign-in, a sign-out, revoking this tab's session, another
 * handler: F4). A click outside does nothing (Р3).
 */
/** Why the wrapper gave the wait up; an Error either way. */
function cancelReason(signal: AbortSignal): Error {
  return signal.reason instanceof Error ? signal.reason : new ReauthenticationCancelled();
}

export function ReauthDialog() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const pending = useRef<Pending | null>(null);
  const previousFocus = useRef<Element | null>(null);
  const passwordInput = useRef<HTMLInputElement>(null);
  const confirm = useReauthenticate<unknown>({ mutation: { gcTime: 0 } });

  // Registered once with a function that reads and writes only refs and state setters, so a
  // re-render of the open dialog never replaces the handler and never cancels its own wait
  // (#17 R-L3, F5; fact check, item 4).
  useEffect(
    () =>
      setReauthenticationHandler(
        (signal) =>
          new Promise<void>((resolve, reject) => {
            // Given up before the dialog opened: nothing to show.
            if (signal.aborted) {
              reject(cancelReason(signal));
              return;
            }
            // The wrapper calls again while the dialog is open only after it gave up the first
            // wait (a sign-in, an erased token). That wait ends here, so no promise of this
            // dialog is ever left pending; the focus to return to stays the one from before the
            // dialog opened, not a control inside it.
            const previous = pending.current;
            if (previous === null) previousFocus.current = document.activeElement;
            else previous.reject(new ReauthenticationCancelled());
            const wait = { resolve, reject };
            pending.current = wait;
            signal.addEventListener(
              "abort",
              () => {
                // The wrapper has rejected its side already; close only if this wait is still
                // the one on screen. Refs and state setters only: the handler is registered once.
                if (pending.current !== wait) return;
                pending.current = null;
                setOpen(false);
                setPassword("");
                setError(null);
                wait.reject(cancelReason(signal));
              },
              { once: true },
            );
            setPassword("");
            setError(null);
            setOpen(true);
          }),
      ),
    [],
  );

  function finish(outcome: { error: unknown } | null): void {
    const wait = pending.current;
    pending.current = null;
    setOpen(false);
    setPassword("");
    setError(null);
    if (outcome === null) wait?.resolve();
    else wait?.reject(outcome.error);
  }

  // `onOpenChange` does not fire when the component itself sets open=false, so the session end
  // rejects explicitly (fact check, item 3). The wrapper has rejected its shared wait already.
  const onSessionEnd = useEffectEvent(() => {
    if (pending.current !== null) finish({ error: new ReauthenticationCancelled() });
  });
  useEffect(() => onUnauthenticated(onSessionEnd), []);

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        // ×, Cancel (DialogClose) and Escape.
        if (!next) finish({ error: new ReauthenticationCancelled() });
      }}
    >
      <DialogContent
        stacked
        title="Confirm your password"
        description={MESSAGES.reauthentication_required}
        onInteractOutside={(event) => {
          event.preventDefault();
        }}
        onOpenAutoFocus={(event) => {
          // The dialog asks for one thing; Radix would focus the first control, the × button.
          event.preventDefault();
          passwordInput.current?.focus();
        }}
        onCloseAutoFocus={(event) => {
          // No Trigger: Radix would move focus to <body>. Back to what the user was on.
          event.preventDefault();
          const target = previousFocus.current;
          previousFocus.current = null;
          if (target instanceof HTMLElement) target.focus();
        }}
      >
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            // The wait this password is for. If the wrapper gives it up while the request runs
            // and a new one opens, a late success must not confirm the new one (F4).
            const wait = pending.current;
            confirm.mutate(
              { data: { password } },
              {
                onSuccess: () => {
                  confirm.reset();
                  if (pending.current === wait) finish(null);
                  void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
                },
                onError: (failure) => {
                  // Keep the text, drop the mutation state: its variables hold the password.
                  setError(failure);
                  confirm.reset();
                },
              },
            );
          }}
        >
          <Field label="Password">
            {(control) => (
              <Input
                {...control}
                ref={passwordInput}
                type="password"
                name="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => {
                  setPassword(event.target.value);
                }}
              />
            )}
          </Field>
          {error !== null && <Alert variant="destructive">{errorMessage(error)}</Alert>}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="secondary">Cancel</Button>
            </DialogClose>
            <Button type="submit" busy={confirm.isPending}>
              Confirm
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
