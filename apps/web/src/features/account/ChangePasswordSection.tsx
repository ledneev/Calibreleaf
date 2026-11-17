import { useQueryClient } from "@tanstack/react-query";
import { getListSessionsQueryKey, useChangePassword, useGetLimits } from "api-client";
import { type SyntheticEvent, useRef, useState } from "react";
import { ACCOUNT_MESSAGES, accountErrorMessage, WEAK_PASSWORD_MESSAGES } from "@/shared/api/errors";
import { lengthProblem, passwordHint } from "@/shared/lib/password";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

/**
 * A new password, typed twice (the server asks no current password and there is no reset yet:
 * a typo would lock the person out). Needs a recent password entry: the fetch wrapper opens the
 * re-authentication dialog and repeats the same request. Both fields are emptied after every
 * answer; the mutation keeps nothing (gcTime 0, reset()). On success the server ended every
 * other session and kept this one (services/auth.py change_password): the cookie and the CSRF
 * token stay, only the sessions list is asked again.
 */
export function ChangePasswordSection() {
  const queryClient = useQueryClient();
  const limits = useGetLimits();
  const change = useChangePassword<unknown>({ mutation: { gcTime: 0 } });
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [passwordProblem, setPasswordProblem] = useState<string | null>(null);
  const [repeatProblem, setRepeatProblem] = useState<string | null>(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const policy = limits.data?.password;
  const repeatInput = useRef<HTMLInputElement>(null);

  const forget = () => {
    setPassword("");
    setRepeat("");
  };

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    setResult(null);
    const problem = policy === undefined ? null : lengthProblem(password, policy);
    setPasswordProblem(problem === null ? null : WEAK_PASSWORD_MESSAGES[problem]);
    // Exactly as typed: no trimming, the server takes the password as it is.
    const differ = password !== repeat;
    setRepeatProblem(differ ? ACCOUNT_MESSAGES.passwords_differ : null);
    // A mismatch keeps both fields (decision 2026-11-18): the text is tied to the repeat field
    // (aria-invalid, aria-describedby, role=alert in Field), and focus goes there.
    if (problem === null && differ) repeatInput.current?.focus();
    if (problem !== null || differ) return;
    change.mutate(
      { data: { new_password: password } },
      {
        onSuccess: () => {
          change.reset();
          forget();
          setResult({ ok: true, text: ACCOUNT_MESSAGES.password_changed });
          void queryClient.invalidateQueries({ queryKey: getListSessionsQueryKey() });
        },
        onError: (failure) => {
          change.reset();
          forget();
          setResult({ ok: false, text: accountErrorMessage("password", failure) });
        },
      },
    );
  };

  return (
    <section aria-labelledby="password-heading" className="flex max-w-sm flex-col gap-3">
      <h2 id="password-heading" className="text-title font-semibold">
        Password
      </h2>
      <form className="flex flex-col gap-4" onSubmit={submit}>
        <Field
          label="New password"
          hint={policy === undefined ? undefined : passwordHint(policy)}
          error={passwordProblem}
        >
          {(control) => (
            <Input
              {...control}
              type="password"
              name="new-password"
              autoComplete="new-password"
              required
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Repeat new password" error={repeatProblem}>
          {(control) => (
            <Input
              {...control}
              type="password"
              ref={repeatInput}
              name="repeat-new-password"
              autoComplete="new-password"
              required
              value={repeat}
              onChange={(event) => {
                setRepeat(event.target.value);
              }}
            />
          )}
        </Field>
        {result !== null && (
          <Alert variant={result.ok ? "info" : "destructive"}>{result.text}</Alert>
        )}
        <Button type="submit" busy={change.isPending} className="self-start">
          Change password
        </Button>
      </form>
    </section>
  );
}
