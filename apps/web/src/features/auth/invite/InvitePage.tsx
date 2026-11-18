import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  getGetSessionQueryKey,
  IdentityChanged,
  type InvitationPreview,
  onUnauthenticated,
  useAcceptInvitation,
  useAcceptInvitationNewAccount,
  useGetSession,
  useLogin,
} from "api-client";
import { type ReactNode, type SyntheticEvent, useEffect, useReducer, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { errorMessage, MESSAGES, WEAK_PASSWORD_MESSAGES } from "@/shared/api/errors";
import { tokenFromHash } from "@/shared/auth/invite-link";
import { SIGN_IN_PATH } from "@/shared/auth/paths";
import { emptyCache, isSessionAlreadyGone } from "@/shared/auth/session-gone";
import { lengthProblem, passwordHint } from "@/shared/lib/password";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Field } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { SegmentedControl } from "@/shared/ui/segmented-control";
import { Spinner } from "@/shared/ui/spinner";
import { adoptSession } from "../adopt-session";
import { useSignOut } from "../use-sign-out";
import { useInvitationPreview } from "./use-invitation-preview";

const ROLE: Record<string, string> = { owner: "an owner", admin: "an admin", member: "a member" };

type Way = "new" | "existing";
const WAYS = [
  { value: "new", label: "Set a password" },
  { value: "existing", label: "Sign in and accept" },
] as const;

/**
 * `/invite#token=...` (public). The token is read in the first render, the fragment is removed
 * from the address right after, and the token goes only into POST bodies (ADR-0006). The page
 * asks `GET /session` (decision Р-2b-3): signed in, it offers to accept as that account or to
 * sign out and use another one without losing the token (plan review H1); a guest sets a
 * password for a new account (the e-mail is typed, decision Р-2b-6) or signs in and accepts.
 *
 * Every mutation lives here, at page level: a callback given to `mutate()` runs only while its
 * component is mounted, and the forms change as the session changes. The token and passwords are
 * in no cache: gcTime 0 and reset() in every callback (plan review M4).
 */
export function InvitePage() {
  const location = useLocation();
  const navigate = useNavigate();
  // The router was created with the fragment, so the first render still sees it (fact check B4).
  // A second link pasted into this tab is a fragment-only navigation: same page, no reload. A
  // token in the fragment that differs from the current one replaces it (state adjusted during
  // render, the React docs' pattern for a value derived from a changed input), and the key below
  // mounts the invitation afresh, preview included. An empty fragment after our own removal,
  // `#foo` or `#token=` keep the current token and the page.
  const tokenInUrl = tokenFromHash(location.hash);
  const [token, setToken] = useState(tokenInUrl);
  if (tokenInUrl !== null && tokenInUrl !== token) setToken(tokenInUrl);
  useEffect(() => {
    // Keep path and query, drop only the fragment: replaceState on this entry (fact check B1).
    // The check makes StrictMode's second run a no-op (B3).
    if (location.hash !== "") {
      void navigate(
        { pathname: location.pathname, search: location.search, hash: "" },
        { replace: true },
      );
    }
  }, [location, navigate]);

  return <InvitationByToken key={token ?? ""} token={token} />;
}

/** One invitation: its preview, then the forms. Mounted afresh for every new token. */
function InvitationByToken({ token }: { token: string | null }) {
  const { state, retry, markInvalid } = useInvitationPreview(token);

  if (state.status === "invalid" || token === null) return <InvalidInvitation />;
  if (state.status === "loading") return <PageLoading />;
  if (state.status === "error") {
    return (
      <Page title="Invitation">
        <Alert variant="destructive">
          <span>{errorMessage(state.error)}</span>
          <Button variant="secondary" size="sm" onClick={retry}>
            Try again
          </Button>
        </Alert>
      </Page>
    );
  }
  return <Invitation token={token} preview={state.preview} onInvalid={markInvalid} />;
}

function Invitation({
  token,
  preview,
  onInvalid,
}: {
  token: string;
  preview: InvitationPreview;
  onInvalid: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const session = useGetSession();
  const { error: sessionError, refetch: refetchSession } = session;

  const [way, setWay] = useState<Way>("new");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [passwordProblem, setPasswordProblem] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const accept = useAcceptInvitation<unknown>({ mutation: { gcTime: 0 } });
  const acceptNew = useAcceptInvitationNewAccount<unknown>({ mutation: { gcTime: 0 } });
  const login = useLogin<unknown>({ mutation: { gcTime: 0 } });

  /** A guest again, with the same token: empty the cache, ask GET /session once more. */
  const backToGuest = () => {
    emptyCache(queryClient, { except: getGetSessionQueryKey() });
    void queryClient.resetQueries({ queryKey: getGetSessionQueryKey(), exact: true });
  };
  // Stays on this page after a 204, unlike the account menu (plan review M9, H1).
  const signOut = useSignOut(backToGuest);

  // A session end reported by the wrapper (an expiry, another user signed in from another tab):
  // SessionEvents clears the cache, which removes the session query this page observes without
  // telling it, and on a public page no guard takes over. Render again: the observer rebuilds the
  // query and asks GET /session, so the page shows whoever is signed in now, or the guest forms
  // (plan v2, rows IdentityChanged and 401; the token stays).
  const [, renderAgain] = useReducer((n: number) => n + 1, 0);
  useEffect(() => onUnauthenticated(renderAgain), []);

  const goToOrganization = (orgId: string) => {
    void navigate(`/orgs/${orgId}/projects`, { replace: true });
  };

  const failed = (failure: unknown) => {
    if (failure instanceof ApiError && failure.status === 404) {
      onInvalid();
      return;
    }
    if (isSessionAlreadyGone(failure)) backToGuest();
    setError(failure);
  };

  const acceptAsSignedIn = () => {
    setError(null);
    accept.mutate(
      { data: { token } },
      {
        onSuccess: (organization) => {
          accept.reset();
          void queryClient.invalidateQueries({ queryKey: getGetSessionQueryKey() });
          goToOrganization(organization.id);
        },
        onError: (failure) => {
          accept.reset();
          failed(failure);
        },
      },
    );
  };

  const createAccount = (event: SyntheticEvent) => {
    event.preventDefault();
    setError(null);
    const problem = lengthProblem(password, preview.password_policy);
    setPasswordProblem(problem === null ? null : WEAK_PASSWORD_MESSAGES[problem]);
    if (problem !== null) return;
    acceptNew.mutate(
      { data: { token, email, password } },
      {
        onSuccess: (newSession) => {
          acceptNew.reset();
          setPassword("");
          adoptSession(queryClient, newSession);
          goToOrganization(preview.organization.id);
        },
        onError: (failure) => {
          acceptNew.reset();
          if (failure instanceof ApiError && failure.code === "email_taken") {
            // The account exists: the same e-mail, the other form (plan v2, row email_taken).
            setWay("existing");
            setPassword("");
          }
          failed(failure);
        },
      },
    );
  };

  const signInAndAccept = (event: SyntheticEvent) => {
    event.preventDefault();
    setError(null);
    login.mutate(
      { data: { email, password } },
      {
        onSuccess: (newSession) => {
          login.reset();
          setPassword("");
          adoptSession(queryClient, newSession);
          // Now signed in: a refusal (another e-mail, already a member) shows in that mode.
          acceptAsSignedIn();
        },
        onError: (failure) => {
          login.reset();
          setError(failure);
        },
      },
    );
  };

  const intro = (
    <p className="text-muted-foreground">
      <span className="text-foreground">{preview.organization.name}</span> invited{" "}
      <span className="text-foreground">{preview.email}</span> to join as {ROLE[preview.role]}.
    </p>
  );
  // On this page csrf_invalid means the cookie changed hands in another tab (the wrapper's refresh
  // found another user, and the page now shows them). The usual advice to reload would lose the
  // token: the fragment is gone (security review INFO-6 of PR-2b-2a).
  const errorText =
    error instanceof ApiError && error.code === "csrf_invalid"
      ? MESSAGES.session_changed
      : errorMessage(error);
  const errorAlert = error !== null && <Alert variant="destructive">{errorText}</Alert>;

  if (session.data !== undefined) {
    return (
      <Page title={`Join ${preview.organization.name}`}>
        {intro}
        <p>
          Signed in as <span className="font-medium">{session.data.user.email}</span>.
        </p>
        {errorAlert}
        {signOut.isError && !isSessionAlreadyGone(signOut.error) && (
          <Alert variant="destructive">{errorMessage(signOut.error)}</Alert>
        )}
        <div className="flex flex-wrap gap-2">
          <Button busy={accept.isPending} onClick={acceptAsSignedIn}>
            Accept invitation
          </Button>
          <Button variant="secondary" busy={signOut.isPending} onClick={signOut.signOut}>
            Sign out to use another account
          </Button>
        </div>
      </Page>
    );
  }

  const guest = sessionError instanceof ApiError && sessionError.status === 401;
  if (!guest) {
    if (session.isPending || sessionError instanceof IdentityChanged) return <PageLoading />;
    // Not a guest, only not known: no form that would create an account (plan review M4).
    return (
      <Page title={`Join ${preview.organization.name}`}>
        <Alert variant="destructive">
          <span>{errorMessage(sessionError)}</span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              void refetchSession();
            }}
          >
            Try again
          </Button>
        </Alert>
      </Page>
    );
  }

  return (
    <Page title={`Join ${preview.organization.name}`}>
      {intro}
      <SegmentedControl
        label="How to join"
        options={WAYS}
        value={way}
        onValueChange={(next) => {
          setWay(next);
          setError(null);
          setPasswordProblem(null);
        }}
      />
      <form
        className="flex flex-col gap-3"
        onSubmit={way === "new" ? createAccount : signInAndAccept}
      >
        <Field label="E-mail" hint="The full address the invitation was sent to.">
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
        <Field
          label="Password"
          hint={way === "new" ? passwordHint(preview.password_policy) : undefined}
          error={way === "new" ? passwordProblem : undefined}
        >
          {(control) => (
            <Input
              {...control}
              type="password"
              name="password"
              autoComplete={way === "new" ? "new-password" : "current-password"}
              required
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
              }}
            />
          )}
        </Field>
        {errorAlert}
        <Button type="submit" busy={acceptNew.isPending || login.isPending || accept.isPending}>
          {way === "new" ? "Create account and join" : "Sign in and accept"}
        </Button>
      </form>
    </Page>
  );
}

function Page({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-4 p-6">
      <h1 className="font-heading text-headline">{title}</h1>
      {children}
    </main>
  );
}

function InvalidInvitation() {
  return (
    <Page title="Invitation not available">
      <p className="text-muted-foreground">{MESSAGES.invitation_invalid}</p>
      <Link to={SIGN_IN_PATH} className="self-start text-primary-text underline underline-offset-2">
        Go to sign in
      </Link>
    </Page>
  );
}

function PageLoading() {
  return (
    <main aria-busy="true" className="flex items-center gap-2 p-6 text-label text-muted-foreground">
      <Spinner />
      <span>Loading…</span>
    </main>
  );
}
