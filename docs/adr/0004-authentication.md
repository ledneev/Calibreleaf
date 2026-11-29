# ADR-0004: Authentication and tenant isolation

Status: accepted
Date: 2026-11-08 (library facts checked on this date, sources in brackets)

Revision 2026-11-08, fixes after review:
- the CSRF token is an HMAC of the session instead of a stored hash;
- policies for "my organizations" and `organizations`, a mandatory `org_id`
  in every tenant-scoped table;
- invitations without `BYPASSRLS`;
- the client IP behind a reverse proxy;
- protecting the last owner from a race;
- re-authentication (`reauthenticated_at`);
- the dummy hash at startup, the order of checks at sign-in and a bounded semaphore queue;
- cleaning up `login_attempts`;
- a rule for `SECURITY DEFINER`;
- the organization context for the CLI and workers;
- requirements for the deployment platform.

## Context
The backend is FastAPI (async, SQLAlchemy 2, Pydantic v2), the frontend a React SPA. The
product is multi-tenant: a user can belong to several organizations with different roles.
Organizations hold users' provider API keys, so a compromised session or a leak between
tenants is costly. TS libraries (Better Auth, Auth.js) do not fit: authentication lives in
the Python backend (ADR-0001).

## What was verified
- **fastapi-users** is in maintenance mode: "This project is now in maintenance mode… no new
  features will be added"; the authors are preparing a replacement [1]. The last release is
  15.0.5 of 2026-03-27 [2]. The SQLAlchemy adapter `fastapi-users-db-sqlalchemy` 7.0.0 came
  out on 2025-01-04 and requires `sqlalchemy<2.1.0` [3], while the current SQLAlchemy is
  2.1.8 [4]. An issue about lifting the restriction has been open since 2026-04-17 [5].
  `DatabaseStrategy` stores the token in plain text as the primary key and knows only one
  lifetime (from `created_at`), with no idle timeout [6]. Compatibility with Pydantic v2 was
  not tested.
- **Password hashing.** `passlib` has not been updated since 2020 (1.7.4) [7] and, according
  to pwdlib, does not work on Python 3.13+ [8]. The FastAPI tutorial recommends
  `pwdlib[argon2]` [9]. pwdlib (0.3.1, 2026-08-12) is a thin wrapper around `argon2-cffi`
  [8][10]. `argon2-cffi` (25.1.0; bindings 26.1.0) is actively maintained [11]. The defaults
  in both libraries are the same: argon2id, t=3, m=64 MiB, p=4 (the RFC 9106 LOW_MEMORY
  profile), checked in the packages' code [12]. This is above the OWASP minimum (m=19 MiB,
  t=2, p=1) [13]. Rehashing is covered by `check_needs_rehash` / `verify_and_update` [12].
- **Sessions and CSRF.** Starlette's `SessionMiddleware` is a signed cookie on the client, not
  a server-side session [14]. It is not suitable for revoking sessions. OWASP:
  - for stateful applications, a synchronizer token; the stateless alternative is an HMAC
    token bound to the session value;
  - for an SPA, a token in a custom header fits;
  - `Sec-Fetch-Site` can be the primary signal, but with a mandatory fallback to `Origin`;
  - SameSite is defense in depth only;
  - the session cookie gets the `__Host-` prefix;
  - login CSRF must be closed too [15].

  `Sec-Fetch-Site` has been supported by all major browsers since March 2023 [16].
  A session ID has at least 128 bits from a CSPRNG; the ID is renewed when privileges change;
  on logout the session is invalidated on the server [17].
- **Sign-in protection.** OWASP: identical responses and identical response times (the hash is
  computed even if the user does not exist); the failure counter is tied to the account, not
  to the IP; lockout carries a DoS risk; the maximum password length is at least 64
  characters, without truncation; changing the password or e-mail requires
  re-authentication [18].
- **Row-Level Security.** Policies do not apply to superusers or to roles with `BYPASSRLS`.
  The table owner is usually not subject to policies either, unless
  `FORCE ROW LEVEL SECURITY` is enabled for the table. If RLS is enabled and there is no
  policy, default-deny applies [22]. `set_config(name, value, is_local => true)` sets the
  value only until the end of the current transaction [23].

## Options
A. **`fastapi-users`.** Rejected:
   - the project is in maintenance mode, there will be no new features [1];
   - the adapter blocks SQLAlchemy 2.1 [3][5], which ties the stack to the 2.0 branch;
   - session tokens are stored in plain text, there is no idle timeout [6];
   - organizations, roles and invitations would have to be written by us anyway.

   The time saved on sign-up and sign-in does not pay for working around these limits.

B. **A thin layer of our own on proven primitives.** Chosen: argon2-cffi, `secrets`,
   `hashlib`, server-side sessions in Postgres, an httpOnly cookie. We do not invent
   cryptography; we only write the glue between primitives, and all of it is covered by tests.

C. **Stateless JWT.** Rejected: with one backend there is no gain, and revoking tokens needs a
   denylist, that is, the same server-side state. JWT also brings risks of its own: algorithm
   choice, leaking claims, long-lived tokens.

## Decision

### Passwords
- The `argon2-cffi` library (`PasswordHasher`) with its default parameters: argon2id, t=3,
  m=64 MiB, p=4. The parameters are fixed explicitly in the settings, not taken from the
  library's defaults, so that a package upgrade does not change them unnoticed.
  We do not take pwdlib: on top of argon2-cffi it adds only a wrapper, which is an extra
  0.x dependency. If bcrypt is ever needed, pwdlib can be reconsidered.
- On a successful sign-in, run `check_needs_rehash`; if the parameters are outdated, store a
  new hash.
- Hashing and verifying are CPU-bound (~50 ms and 64 MiB per call [12][13]), so they run in
  the threadpool (`anyio.to_thread.run_sync`), not in the event loop. The number of
  concurrent hashes is limited by a semaphore, so the sign-in endpoint does not become a
  memory DoS vector. The queue for the semaphore is bounded too, otherwise it becomes a DoS
  vector itself: a request waits for a slot no longer than `hash_queue_timeout` (2 s by
  default), and if `hash_queue_limit` requests are already queued, a new one gets `503` with
  `Retry-After` at once. The values are set in the settings and tuned to the server's CPU
  and memory.
- The dummy hash for equalizing sign-in time (see "Sign-in protection") is computed at
  application startup with the same parameters as real hashes. We do not keep a precomputed
  string in the code: after a parameter change, the time of "no such user" and "wrong
  password" would diverge again.
- Password length: 12 to 128 characters, without truncation. The password is checked against
  a built-in list of common/leaked passwords (no external API in stage 1). The minimum of 12
  is a compromise between 8 (which OWASP allows with MFA) and 15 (OWASP for sign-in without
  MFA) [18]; once 2FA exists, the question can be revisited.

### Sessions
- The token is `secrets.token_urlsafe(32)` (256 bits). The database stores only the SHA-256
  of the token. A slow hash is not needed: the token has high entropy.
- The `sessions` table: `id`, `user_id`, `token_hash` (unique), `created_at`,
  `last_seen_at`, `expires_at` (absolute), `reauthenticated_at`, `revoked_at`,
  `user_agent`, `ip`. The CSRF token is not stored in the database (see "CSRF").
  `last_seen_at` is updated at most once every 5 minutes, so the database is not written on
  every request.
- **Re-authentication.** `reauthenticated_at` is the time of the last password entry in this
  session (at sign-in, the sign-in time). The database writes it (`statement_timestamp()` in
  INSERT/UPDATE), not the API process's clock. Sensitive actions (changing the password;
  creating, viewing and deleting provider API keys; creating invitations; changing roles and
  removing members) require more than 0 whole seconds to remain of the 15-minute window by
  database time (`floor`, stricter than `now() - reauthenticated_at <= 15 minutes` by less
  than 1 s). The same number is returned in `SessionOut.reauthentication_remaining_seconds`,
  so the hint in the SPA and the check on the server do not disagree (step е1). A timestamp
  more than 10 s in the future (the database clock stepped back) is not trusted, the
  remainder is 0; the number shown is never larger than the window.
  We treat the database clock as trusted. The idle and absolute session lifetimes do not rely
  on it yet: `last_seen_at` and `expires_at` are written by the API process's clock
  (`utc_now()`) and compared with it in `sessions.resolve` and `list_live`; moving them to
  database time is in the backlog. Residual risk (security review of PR #15, finding A, LOW):
  a step of the database clock back by d extends the end of the window by d. While the
  timestamp is more than 10 s in the future, the remainder is 0, but this closed gap protects
  only requests that arrive inside it; afterwards the timestamp is trusted again and the
  window ends d later. Database clock discipline (NTP with slewing, no steps back) and
  revoking all sessions after a database snapshot is restored are a question for the
  deployment ADR. If an `accept-new` transaction waits for a lock longer than 10 s, the hint
  in that response's `SessionOut` is 0, which is more cautious than the server check, which
  recomputes in the next request. The reason: the remainder for the response is computed in
  the same transaction from `now()`, that is, from its start time, while the timestamp is the
  `statement_timestamp()` of a later INSERT; whatever the transaction waited for in between
  makes the timestamp "future" relative to its own `now()`. Assumption: the window is checked
  once, at the start of the request. Writing a password change can finish later, by the
  hashing queue timeout (`hash_queue_timeout`, 2 s) plus the time of the hash itself; there
  is no second check in the UPDATE (security review of PR #15, finding 3). Otherwise the
  response is `403 reauthentication_required`, and the SPA asks for the password.
  `POST /api/auth/reauthenticate` checks the current user's password and updates
  `reauthenticated_at`. The same rate limit, the same semaphore and the same CSRF protection
  apply to this endpoint as to sign-in.
- Idle lifetime 12 hours, absolute 7 days. This is deliberately softer than the OWASP examples
  for low-risk applications (15–30 min / 4–8 h) [17]: the product is a work tool. We compensate
  with session revocation and re-authentication for sensitive actions (changing the password,
  working with provider API keys; details in the ADR on keys).
- Sign-in always creates a new session. Changing the password revokes all of the user's other
  sessions. One session or all of a user's sessions can be revoked. Logout deletes the session
  on the server, not only the cookie.
- Roles are not stored in the session: membership and role are read from the database on every
  request. So a role change takes effect at once, and no session rotation is needed for it.

### Cookie and deployment
- The SPA and the API are served from one origin: the API under `/api` behind a reverse proxy,
  in dev through the Vite proxy. Then CORS with credentials is not needed, and
  `Sec-Fetch-Site: same-origin` becomes a strict and simple rule. The specific deployment
  platform is chosen in a separate ADR, but it must allow this.
- `__Host-session`: `HttpOnly; Secure; SameSite=Strict; Path=/`, no `Domain` [15][17].
  Strict instead of the draft's Lax: the cookie is needed only for the SPA's requests to the
  API, and they are same-origin. Following an external link opens the SPA, and its own
  requests then carry the cookie.
- The `__Host-` prefix requires `Secure`. For local development over http, the cookie name
  and the `Secure` flag come from the settings (in dev `session` without `Secure`); in prod it
  is strictly `__Host-`.

### CSRF
Two independent checks for all unsafe methods (POST/PUT/PATCH/DELETE), including login,
logout and accepting an invitation:
1. **Fetch Metadata.** A request is rejected if `Sec-Fetch-Site` is not `same-origin`.
   If the header is missing, `Origin` must equal the allowed origin. If neither is present,
   the request is rejected (`Origin: null` too) [15]. This also protects login, which has no
   session yet (login CSRF).
2. **An HMAC token bound to the session, for authenticated requests** (the "HMAC CSRF Tokens"
   pattern in OWASP [15]). The token stores nothing in the database:
   - `token = b64url(r) + "." + b64url(HMAC-SHA256(csrf_secret, len(sid) || sid || len(r) || r))`;
   - `sid` is `sessions.id`. It is the row's internal identifier, not the token from the
     cookie, and it never leaves the server. It is not in the token itself: OWASP requires
     that the session value does not appear in the token in plain text [15];
   - `r` is 16 random bytes (`secrets.token_bytes`). This is the anti-collision part of the
     OWASP recommendation [15]: two tokens of one session differ;
   - the fields are encoded with a length prefix, so different `sid`/`r` pairs cannot produce
     the same HMAC input;
   - `csrf_secret` is a separate secret from the settings (`BENCHPRESS_CSRF_SECRET`),
     unrelated to other keys.

   `GET /api/auth/session` issues a new token on every call. So the SPA gets one again after
   a page reload too. Any token issued for this session is valid while the session lives.
   A new session gives a new `sid`, and old tokens stop matching automatically. The SPA sends
   the token in the `X-CSRF-Token` header. The server recomputes the HMAC for the current
   session's `sid` and the token's `r` and compares with `hmac.compare_digest`.

   Secret rotation: the settings can hold the current and the previous secret. Verification
   accepts both; tokens are issued only with the current one. After a rotation, old tokens
   stop working once the previous secret is removed; on `403 csrf_invalid` the SPA asks
   `/api/auth/session` again once and repeats the request.

Both checks are a middleware/dependency in one place, about 60 lines. We do not take
ready-made libraries:
- `starlette-csrf` is double-submit, its last commit is from 2025-03 [19];
- `fastapi-csrf-protect` is maintained [20], but implements signed double-submit on a cookie,
  while we need a token in a header, bound to a server-side session.

GET endpoints never change state; a test over the list of routes checks this.

### Sign-in protection
- Every sign-in error gets the same response, `401 invalid_credentials`. If the user is not
  found, the password is still checked against the dummy hash computed at startup (see
  "Passwords"), so the response time does not reveal whether the account exists [18] (the
  FastAPI tutorial does the same [9]).
- **Order in the sign-in endpoint**, from cheap checks to the expensive one:
  1. CSRF (Fetch Metadata / `Origin`);
  2. validation of the request body (Pydantic, length limits);
  3. rate limit by IP and by account. If the limit is exceeded, `429` with `Retry-After` at
     once, no hash is computed;
  4. hashing through the semaphore with a bounded queue (`503` if the queue is full);
  5. recording the attempt's result in the counters.
- Rate limiting by two keys: account (e-mail) and IP. The limit is exponential, with no hard
  account lockout: that way an attacker cannot lock someone else's account [18]. The counters
  are stored in Postgres: one store, tested through Testcontainers, Redis stays only the
  transport (ADR-0003 does not change). Moving them to Redis as load grows is a separate ADR.
  We do not take `slowapi`: it is built around per-IP limits through decorators, it has 122
  open issues [21], and the per-account counter would have to be written by us anyway.
- **The `login_attempts` table does not grow forever.** It holds aggregated counters, not a
  row per attempt: `(kind, key_hash, window_start) → failures`, an upsert on every failure.
  `kind` is `account` or `ip`. `key_hash` is an HMAC of the normalized e-mail or IP key, so the
  e-mails and IPs themselves are not stored. Each key gives at most one row per window. Rows
  older than the longest window (24 h) are deleted: in stage 1 in batches of 1000 rows while
  handling a sign-in, also from stage 2: the worker holds no right on any auth table
  (ADR-0003, the human's decision of 2026-11-19). Garbage from non-existent e-mails
  is bounded by the IP limit. Every failure also increments the IP counter, and requests over
  the limit are cut off at step 3, before the write at step 5. So one IP creates no more
  `account` keys per window than its IP limit allows.
- **The client IP behind a reverse proxy.** Without configuration, the application sees the
  proxy's IP, and all requests look like one client: the IP limit either limits nothing or
  blocks everyone at once. Rules:
  - uvicorn's `ProxyHeadersMiddleware` is added by the application itself in `create_app`,
    with the list of trusted proxies from the setting `BENCHPRESS_FORWARDED_ALLOW_IPS`
    (by default `127.0.0.1` and `::1` [25]). This way the tests check the same configuration
    that runs in prod (revision 2026-11-09; uvicorn flags were here before);
  - uvicorn's own header handling is off, and code turns it off, not a launch flag: the API
    is started only with the `benchpress serve` command, which calls
    `uvicorn.run(..., proxy_headers=False)`, in prod too. A flag is easy to forget, and in
    uvicorn the handling is on by default and trusts the `FORWARDED_ALLOW_IPS` environment
    variable [25]. With the value `'*'` uvicorn would substitute the leftmost,
    client-forged address before our middleware, bypassing the ban on `'*'` in the settings.
    A test builds the uvicorn stack the way `serve` does, with `FORWARDED_ALLOW_IPS=*`, and
    checks that a forged `X-Forwarded-For` is not applied; a control test shows that with
    uvicorn's default setting it would have been applied (revision 2026-11-10);
  - the middleware takes from `X-Forwarded-For` the first address from the right that is not
    among the trusted ones: each proxy appends an address at the end [26];
  - **`'*'` in the list of trusted proxies is forbidden**, the settings reject it at startup.
    In that mode uvicorn takes the leftmost address of `X-Forwarded-For` [26], which the
    client forges with one header line;
  - the reverse proxy overwrites `X-Forwarded-For` or appends to it, but never passes the
    client's value through as is when it is the first proxy;
  - IPv6 addresses are reduced to their `/64` prefix for the limit: one client usually has the
    whole subnet;
  - a test: if the connection did not come from a trusted proxy, a forged `X-Forwarded-For`
    is ignored and the limit counts the real address.

### Sign-up: by invitation only
There is no open sign-up in stage 1. No public "create account" endpoint exists, so one
cannot probe whether an e-mail is taken either.
- **The first user** is created by a CLI command on the server (`create-owner`): it creates an
  organization and its owner. There is no HTTP endpoint for this. The CLI connects as
  `benchpress_app` and works under the same policies as the application (see "Tenants → Who
  else sets the context").
- **An invitation** is created by an owner or an admin. The `invitations` table: `id`,
  `org_id`, `email`, `role`, `token_hash`, `invited_by`, `created_at`, `expires_at`,
  `accepted_at`, `revoked_at`, `email_mismatches` (since migration 0007). The token is
  `secrets.token_urlsafe(32)`; the database holds only its SHA-256. An invitation is single-use
  and can be revoked.
  Revision 2026-11-19 (PR "invitations hardening", the human's decisions Р-И-1..Р-И-5,
  an extension of option B of 2026-11-18):
  - **an invitation grants the member role only** (on acceptance the membership is always
    member, even for an old row with a higher role). Admin and owner come only from promoting
    an existing member (someone who has already joined the organization). Before, an owner could invite an owner, and a leaked
    link gave full control over the organization (a new owner can demote or remove the one
    who invited them). The body of `POST /invitations` has no `role` field, and extra fields
    give `422`: an old browser tab will not silently get a member invitation instead of an
    admin one. The checks on replacing and revoking an invitation with a role above one's own
    stay, for rows created before this change;
  - **it lives 72 hours** (was 7 days): the link may sit in someone else's mailbox, and
    inviting again is one button;
  - **a limit on wrong e-mails**: see "Acceptance";
  - **the e-mail in `preview` is masked**: the first character of the local part, `•••`, the
    whole domain (`a•••@example.com`). The invitee recognizes their address, another holder
    of the link does not learn it; guessing is bounded by the limit. Accepted risk: a
    one-letter local part is shown in full.
  Clarifications (revision 2026-11-10, step г):
  - inviting a member of the organization is not allowed: `409 already_member`;
  - a new invitation to the same e-mail revokes the active old one: the old one's link cannot
    be obtained again, and there is no other way to replace it. Replacing is revoking, so it
    needs the right to revoke the old one: an admin does not replace an invitation with the
    owner role (`403`; since 2026-11-19 such invitations remain only from old data);
  - creating an invitation is a sensitive action, like changing a role: it needs
    re-authentication. Otherwise a stolen session without the password issues an owner
    invitation, accepts it and gets an owner account of its own;
  - an invitation does not outlive the inviter's rights: when a member is demoted, their
    active invitations with a role above the new one are revoked; on removal or leaving, all
    of them, in the same transaction;
  - the list of invitations shows active ones and ended ones (revoked or expired) within the
    last invitation lifetime; accepted ones appear in the list of members; the list has no
    tokens or links.
- **Delivery.** There are no e-mails in stage 1: the link with the token is returned to the
  inviter once, in the API response, and they pass it on themselves. The link cannot be
  obtained again; only a new invitation can be created.
- **Acceptance.** If there is no account with this e-mail, the user sets a password, and the
  user, the membership and the session are created in one transaction. If the account exists,
  the user must sign in with it; the invitation is accepted only if the session's e-mail
  matches the invitation's e-mail. An invalid, expired or used token gets one and the same
  response, `404`.
  How this works in the API (revision 2026-11-10, step г):
  - **preview** is `POST /api/invitations/preview` with the token in the body, not `GET`
    with the token in the URL: URLs end up in logs and browser history. The response: the
    organization, the role, the e-mail; whether an account exists is not revealed. The
    transaction is `READ ONLY`, even though the method is POST; no session is needed, so the
    endpoint is outside the CSRF-token check, but under Fetch Metadata. The e-mail in the
    response is masked (revision 2026-11-19);
  - **two acceptance endpoints**, so that exactly one works without a CSRF token:
    `POST /api/invitations/accept-new` (`token`, `email`, `password`) for a new account,
    without a session, answers like sign-in; `POST /api/invitations/accept` (`token`) for a
    signed-in user, under CSRF;
  - the e-mail does not match the invitation (the one entered, or the session's) —
    `409 invitation_email_mismatch`; an account with this e-mail already exists —
    `409 email_taken` (only the holder of the token learns this); already a member —
    `409 already_member`. None of these refusals uses up the invitation, except for the limit
    below;
  - revision 2026-11-19, **the limit on wrong e-mails** (decisions Р-И-2, Р-И-4): on the
    `accept-new` path a wrong e-mail is counted in a short checking transaction (before
    hashing) and committed before the `409` response; the fifth
    (`invitation_max_email_mismatches`) revokes the invitation. Counting and revoking are one
    conditional `UPDATE` by `org_id` and the id of the pending invitation (under
    `invitations_tenant`, the context is set by `enter_invitation_context`), so concurrent
    requests do not lose the count and there are never more than five `409`s: an invitation
    that is no longer pending answers `404`, like a revoked one. The `accept` path does not
    count: the session's e-mail cannot be chosen, so guessing through it is impossible, and
    counting would take a second connection per request. Accepted risk: the holder of the link
    can deliberately burn the invitation with five wrong e-mails; an admin sees it in the
    list as revoked and invites again;
  - for a new account the order is: the password policy, a short check of the token and the
    e-mail (no hashing for a bad token), hashing without holding a connection, then the
    request's transaction;
  - a rate limit on preview and acceptance is not needed: the token is 256-bit, and hashing is
    already bounded by the semaphore with its queue. But at most one hash runs per token at a
    time (a set of tokens "in progress" in the process; the others get `503 hashing_busy`),
    otherwise a burst of `accept-new` with one token takes slots shared with sign-in. A
    Postgres advisory lock does not fit: it would hold a connection for the duration of the
    hash (revision 2026-11-10, security review of PR #11);
  - revision 2026-11-18, the human's decision: there is no per-IP limit in Postgres on the
    anonymous `preview` and `accept-new`; this is an **accepted risk**. Today they are
    protected only by Fetch Metadata (bypassed outside a browser), "one hash per token" and the
    shared hashing semaphore. A limit at the reverse proxy is mandatory and is set in the
    deployment ADR (`routers/invitations.py:124-177`, `security/csrf.py:28-47`, `security/in_flight.py:24-33`);
  - a `422` response does not contain the submitted values (`input` is removed for the whole
    API): otherwise a too-long password or token would be returned in the response body.
- **The limit of binding to an e-mail.** While there are no e-mails, a new user enters the
  e-mail themselves, and there is no way to confirm the address belongs to them. So for a new
  account, the e-mail match check protects only against an accidental mistake (the wrong
  address, the wrong link). In effect the link stays a bearer link: whoever received it can
  accept the invitation. The link must be passed on as a secret. This limit is lifted by the
  ADR on e-mail verification.
  Consequences we accept until that ADR (revision 2026-11-10, security review of PR #11): an
  owner or admin can invite any free address and accept the invitation themselves, that is,
  create an account on someone else's e-mail with their own password; the real owner of the
  address then gets `email_taken` and cannot recover the account. The same path shows the
  inviter whether an address has an account. The ADR on e-mail verification must decide how
  such accounts are marked and returned to their owners.

### Tenants
Two independent lines of defense: an explicit filter in the code (as CLAUDE.md requires) and
RLS in Postgres.

**Application layer**
- The organization's identifier is in the path: `/api/orgs/{org_id}/...`. The dependency
  `require_member(role)` checks membership and role before business logic and returns the
  context `OrgContext(org_id, user_id, role)`.
- A non-member of the organization gets `404`, not `403`: so one cannot probe which
  organizations exist.
- Repository methods for tenant-scoped data take `OrgContext` as a mandatory argument. They
  cannot be called without an organization at the type level, not only by convention.
- Roles at the start: owner, admin, member.
- **Protecting the last owner from a race.** If two owners demote each other at the same time,
  a naive "the owner is not the last one" check in both requests sees two owners and lets both
  through. So every change of roles and of the member list (demotion, removal, leaving the
  organization) runs in one transaction like this:
  1. `SELECT id FROM organizations WHERE id = :org_id FOR UPDATE` locks the organization's row.
     All member changes of one organization run strictly one after another;
  2. a new query, after the lock is acquired: how many owners will remain after the change;
  3. if zero, the domain error `last_owner` (`409`), otherwise the change and commit.

  Rights and the order of checks (revision 2026-11-10, step г). An owner can do everything; an
  admin changes the roles of members and admins and removes them, but does not touch owners
  and does not make anyone owner; nobody changes their own role or membership through a role
  change or removal, there is leaving the organization for oneself. Rights are checked twice:
  before the lock, by the roles the request saw (a plain `403`), and after it, by roles read
  again (a member could have lost their role while waiting for the lock). The `last_owner`
  check runs between them, so in a race of two owners the second gets exactly `last_owner`.

  Locking the organization's row is more reliable than `FOR UPDATE` on the owners' rows: it
  serializes inserts too, not only changes of existing rows. At the `READ COMMITTED` isolation
  level, the query from step 2 sees the already committed state after waiting. The race test:
  two connections at the same time demote two owners, each the other (synchronized with a
  barrier). Exactly one change goes through, the second gets `last_owner`.

**Row-Level Security from stage 1**
- **Two database roles, no `BYPASSRLS` at all.** `benchpress_owner` owns the schema and runs
  the Alembic migrations. `benchpress_app` is the role the application runs as. It has no
  `SUPERUSER` and no `BYPASSRLS`, it owns no tables, it has DML rights only. Since stage 2 a
  third, `benchpress_worker` (ADR-0003), the same kind of role with no default privileges:
  each migration grants it exactly what the background job needs. In addition,
  `ENABLE` and `FORCE ROW LEVEL SECURITY` are on for every tenant-scoped table [22]. No role in
  the schema needs `BYPASSRLS` (an early version of this ADR introduced such a role for
  invitations, see below). This is deliberate: on many managed Postgres services such a role
  cannot be created, or creating it needs special rights. Requirements for the future
  deployment platform: creating roles with `LOGIN`, `ALTER DEFAULT PRIVILEGES`,
  `CREATE POLICY` and `FORCE ROW LEVEL SECURITY` by the table owner. This must be checked when
  the deployment is chosen (a separate ADR).
- **The context is set in every transaction.** Before the queries,
  `select set_config('app.org_id', :org_id, true)` runs and, for an authenticated user,
  `select set_config('app.user_id', :user_id, true)`. Both values are bind parameters, no SQL
  built from strings. `is_local = true` is needed for the connection pool: the value lives
  only until the end of the transaction and does not carry over into someone else's request
  [23]. `app.user_id` is set by the authentication dependency after the session is checked,
  `app.org_id` by the dependency that checks membership, through this request's SQLAlchemy
  session.
- **Every tenant-scoped table stores `org_id` itself.** Belonging to an organization is not
  derived through the parent: an RLS policy sees only its own table's row, and a join in a
  policy is slow and easy to get wrong. So that a child row's `org_id` cannot differ from the
  parent's, the foreign key is composite: `(org_id, parent_id)` references the parent's
  `(org_id, id)`, and the parent has `UNIQUE (org_id, id)`.
- **A policy on every tenant-scoped table**: `USING` and `WITH CHECK` on
  `org_id = nullif(current_setting('app.org_id', true), '')::uuid`. If the context is not set,
  there are no rows: access is closed by default. `nullif` is needed because on a connection
  where the value was already set with `set_config(..., true)`, after the end of the
  transaction `current_setting` returns an empty string, not NULL. Without `nullif`, the cast
  `''::uuid` raises an error instead of giving an empty result. Checked on Postgres 18.6 [24].
  The documentation does not describe this behavior [23], so a test pins it.
- **Policies of the core tables.** Several permissive policies of one table are combined with
  `OR` [27]. A `FOR SELECT` policy does not grant writing: `INSERT`, `UPDATE` and `DELETE`
  need their own policies [27].

  | Table | Policies |
  |---|---|
  | `organizations` (key `id`, not `org_id`) | `SELECT`: `id = app.org_id` **or** the user belongs to the organization: `EXISTS (SELECT 1 FROM memberships m WHERE m.org_id = organizations.id AND m.user_id = app.user_id)`. `INSERT`/`UPDATE`/`DELETE`: `id = app.org_id` |
  | `memberships` | a common policy on `org_id = app.org_id` (all commands) **plus** `FOR SELECT` on `user_id = app.user_id` |
  | `invitations` | a common policy on `org_id = app.org_id` **plus** `FOR SELECT` on `token_hash = app.invite_token_hash` |
  | other tenant-scoped | a common policy on `org_id = app.org_id` |

  Here `app.org_id`, `app.user_id` and `app.invite_token_hash` are shorthand for
  `nullif(current_setting('app.…', true), '')` with a type cast.
- **"My organizations" without an organization context.** The list of a user's organizations
  (the switcher, the screen after sign-in) does not know the organization context yet. It is
  served by the second `memberships` policy on `user_id` and the `EXISTS` condition in
  `organizations`. This was chosen instead of a `SECURITY DEFINER` function: under
  `FORCE ROW LEVEL SECURITY` a function is subject to the policies too and can bypass them
  only with a `BYPASSRLS` owner, a role we avoid (see above). The `memberships` policy on
  `user_id` grants only reading one's own rows: writing into another organization through it
  is impossible, because writing needs the policy on `org_id`. The `memberships` policy does
  not reference `organizations`, so there is no cycle between policies.
- **Locking needs an UPDATE policy.** Rows for `SELECT ... FOR UPDATE` also go through the
  `USING` of UPDATE policies. Rows that do not pass are **silently excluded**, without an
  error [27]. So `organizations` must have an UPDATE policy on `app.org_id` (the last-owner
  protection relies on it). The code treats "the lock returned zero rows" as an error, not as
  an empty result.
- **Accepting an invitation also runs under RLS, without a bypass.** The steps, in one
  transaction:
  1. the application computes the token's SHA-256 and sets `app.invite_token_hash`;
  2. `SELECT` by `token_hash`: only the row with this hash is visible, that is, only to the
     holder of the token;
  3. the found row's `org_id` is taken and `app.org_id` is set;
  4. a conditional `UPDATE invitations SET accepted_at = now() WHERE id = :id AND accepted_at
     IS NULL AND revoked_at IS NULL AND expires_at > now()`. If not exactly one row was
     updated, `404`; single use is guaranteed by the atomicity of the `UPDATE`;
  5. inserting the membership under the ordinary policy on `org_id`.

  The separate role `benchpress_invite_acceptor` with `BYPASSRLS` from an early version of this
  ADR is no longer needed.
- **A rule for `SECURITY DEFINER` functions**, should they appear. There are none in the
  current design. If a function is needed:
  - `SET search_path` with trusted schemas and `pg_temp` last [28];
  - `REVOKE ALL ON FUNCTION … FROM PUBLIC` and granting `EXECUTE` only to the role that needs
    it, in the same transaction as `CREATE FUNCTION`: by default `EXECUTE` on a new function
    is granted to `PUBLIC` [28];
  - a test checks in `pg_proc` that `SECURITY DEFINER` functions have no `EXECUTE` for
    `PUBLIC`.
- **What is not under an organization policy.** `users`, `sessions`, `login_attempts` and
  `alembic_version` do not belong to an organization. Access to them goes through the auth
  layer, and `benchpress_app` has no excess rights on them (for example, `sessions` cannot be
  read in full without a filter on `token_hash`/`user_id` in the code).
- **Who else sets the context.** All `benchpress_app` clients work under
  `FORCE ROW LEVEL SECURITY`, not only HTTP requests:
  - **the `create-owner` CLI**: generates the organization's UUID in code, sets `app.org_id`,
    then in one transaction inserts `organizations` (passes `WITH CHECK id = app.org_id`),
    `users` and a membership with the owner role;
  - **workers (stage 2)**: decided in ADR-0003. A job is a row of `job_queue` with its
    `org_id` and no payload; the worker, as `benchpress_worker`, sees every organization's
    jobs there (role-scoped policies on a table with no tenant data) and sets `app.org_id`
    at the start of each of the job's transactions, where `job_queue.org_id` authorizes
    nothing by itself. No RLS bypass.
- **The RLS coverage test works from a list of exceptions, not from the `org_id` column.** The
  test goes over all tables of the `public` schema. Every table is either explicitly listed
  among the non-tenant tables (`users`, `sessions`, `login_attempts`, `alembic_version`) or
  has `ENABLE` and `FORCE ROW LEVEL SECURITY` and at least one policy. Searching by the
  `org_id` column would miss `organizations` (its key is `id`), and with this test a new table
  that someone forgot to classify fails CI at once.

## Out of scope for stage 1
Open sign-up, e-mail verification and sending e-mails, password reset, OAuth sign-in
(GitHub), 2FA/passkeys. Each is added by a separate ADR once the core works.

## Consequences
- New dependencies: only `argon2-cffi`. The rest is the standard library (`secrets`,
  `hashlib`, `hmac`) and the stack already chosen.
- Docker Compose and Testcontainers create the database roles `benchpress_owner` and
  `benchpress_app` (and since stage 2 `benchpress_worker`, ADR-0003); there is no role with
  `BYPASSRLS`. **Tests must run as the
  `benchpress_app` role**: a superuser bypasses RLS by default, and isolation tests would be
  green even with broken policies.
- A separate connection string for migrations (owner) and for the application (app).
- Stage 1 tests (integration, on a real Postgres):
  - sign-in and sign-out;
  - revoking a session;
  - idle and absolute expiry;
  - re-authentication: a sensitive action without a fresh password entry gets
    `403 reauthentication_required`;
  - CSRF (both lines); a token issued by a repeated `GET /api/auth/session` is valid; a token
    of another session and a token after a secret rotation are rejected;
  - identical responses at sign-in;
  - rate limit: `429` before hashing; overflowing the semaphore queue gives `503`; a forged
    `X-Forwarded-For` from an untrusted address is ignored;
  - cleaning outdated windows out of `login_attempts`;
  - the invitation life cycle, including reuse of the token;
  - tenant isolation at the API level and separately at the RLS level;
  - "my organizations" without an organization context shows only the user's organizations;
  - the RLS coverage test from the list of exceptions;
  - the last-owner protection, including the race of two simultaneous demotions.
- An audit log of security events (sign-in, role change, revocation, invitations) is stage 5.

## Sources
1. https://github.com/fastapi-users/fastapi-users (README)
2. https://github.com/fastapi-users/fastapi-users/releases (v15.0.5)
3. https://pypi.org/project/fastapi-users-db-sqlalchemy/ (7.0.0, requires `sqlalchemy[asyncio]<2.1.0,>=2.0.0`)
4. https://pypi.org/project/SQLAlchemy/ (2.1.8)
5. https://github.com/fastapi-users/fastapi-users-db-sqlalchemy/issues/25
6. https://github.com/fastapi-users/fastapi-users-db-sqlalchemy/blob/main/fastapi_users_db_sqlalchemy/access_token.py,
   https://github.com/fastapi-users/fastapi-users/blob/master/fastapi_users/authentication/strategy/db/strategy.py
7. https://pypi.org/project/passlib/ (1.7.4, 2020-10-08)
8. https://frankie567.github.io/pwdlib/
9. https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/
10. https://pypi.org/project/pwdlib/
11. https://github.com/hynek/argon2-cffi, https://pypi.org/project/argon2-cffi/
12. Checked in the code: `argon2.PasswordHasher()` and `argon2.profiles` in argon2-cffi 25.1.0,
    `pwdlib.hashers.argon2.Argon2Hasher` in pwdlib 0.3.1; https://argon2-cffi.readthedocs.io/en/stable/parameters.html
13. https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
14. https://starlette.dev/middleware/ (SessionMiddleware)
15. https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html
16. https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Sec-Fetch-Site
17. https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html
18. https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html
19. https://github.com/frankie567/starlette-csrf
20. https://github.com/aekasitt/fastapi-csrf-protect
21. https://github.com/laurentS/slowapi
22. https://www.postgresql.org/docs/current/ddl-rowsecurity.html
23. https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADMIN-SET
24. Checked on `postgres:18-alpine` (18.6) from docker-compose, 2026-11-08: before the first
    `set_config`, `current_setting('app.org_id', true)` returns NULL; after a transaction with
    `set_config(..., true)`, `''`.
25. https://uvicorn.dev/settings/ (`--proxy-headers`, `--forwarded-allow-ips`, by default `127.0.0.1` and `::1`)
26. The uvicorn 0.54.0 source, `uvicorn/middleware/proxy_headers.py`, `get_trusted_client_address`:
    walks `X-Forwarded-For` from right to left up to the first untrusted address; with `'*'`, the first (leftmost) address
27. https://www.postgresql.org/docs/current/sql-createpolicy.html (combining permissive policies with `OR`,
    policies for `SELECT FOR UPDATE`, `SELECT` policies and writing)
28. https://www.postgresql.org/docs/current/sql-createfunction.html ("Writing SECURITY DEFINER Functions Safely")
