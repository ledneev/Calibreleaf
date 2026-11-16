import { useGetSession } from "api-client";
import { useEffect, useState } from "react";
import { Navigate, useSearchParams } from "react-router";
import { errorMessage } from "@/shared/api/errors";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { sessionEndNotice } from "./notice";
import { safeNext } from "./routes";
import { clearSessionEnd, peekSessionEnd } from "./session-end";
import { useSignIn } from "./use-sign-in";

/** `/sign-in`, public. */
export function SignInPage() {
  const [searchParams] = useSearchParams();
  // The reason is copied once and the store emptied after mount: a pure read in the initializer
  // (StrictMode calls it twice), the clear in an effect (fact check, item 2). Coming back to
  // this page later shows no notice.
  const [notice] = useState(() => sessionEndNotice(peekSessionEnd()));
  useEffect(() => {
    clearSessionEnd();
  }, []);

  const session = useGetSession();
  const signIn = useSignIn();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  // The error is kept here, not in the mutation: its state is reset after a failure because its
  // variables hold the password (decision Р10).
  const [error, setError] = useState<unknown>(null);

  // Already signed in and nothing to tell: go where the user wanted to be (decision Р1). With a
  // notice the page stays until the user signs in; sign-in navigates by itself.
  if (notice === null && session.data !== undefined && signIn.isIdle) {
    return <Navigate to={safeNext(searchParams.get("next"), window.location.origin)} replace />;
  }

  return (
    <main className="mx-auto flex max-w-sm flex-col gap-4 p-6">
      <h1 className="font-heading text-headline">Sign in</h1>
      {notice !== null && <Alert role="alert">{notice}</Alert>}
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          setError(null);
          signIn.mutate(
            { data: { email, password } },
            {
              onError: (failure) => {
                setError(failure);
                signIn.reset();
              },
            },
          );
        }}
      >
        <Field label="E-mail">
          {(control) => (
            <Input
              {...control}
              type="email"
              name="email"
              autoComplete="username"
              required
              value={email}
              onChange={(event) => {
                setEmail(event.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Password">
          {(control) => (
            <Input
              {...control}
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
        <Button type="submit" busy={signIn.isPending}>
          Sign in
        </Button>
      </form>
    </main>
  );
}
