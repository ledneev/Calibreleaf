# Frontend rules (apps/web)

Read this and docs/adr/0006-frontend-architecture.md before changing `apps/web`.
If a rule is wrong or blocks you, say so and ask; do not work around it.

## Structure
- Code goes to `src/features/<feature>/` or `src/shared/`. A feature never imports another
  feature; shared code moves to `shared`. The lint rule enforces this.
- Components render; logic lives in hooks and plain functions.
- The organization comes from the URL (`/orgs/:orgId/...`), never from hidden global state.

## Data and API
- Use the generated hooks from `packages/api-client`. Never edit generated files. Never call
  `fetch` directly in components. A request that must be abortable per call (the dataset upload)
  uses its own `useMutation` around the generated function, which takes `{ signal }`.
- ESLint forbids direct network calls in `apps/web/src` (`fetch`, `XMLHttpRequest`,
  `sendBeacon`, `WebSocket`, `EventSource`, reached directly, through any object, by a string or
  template-literal key, by destructuring or `Reflect`). The ban is best effort: it catches
  mistakes, not deliberate workarounds (`globalThis[name]`, `new Image().src`), and the list of
  patterns is not extended further. Review is the boundary; the fetch wrapper is the only
  network code.
- Server state only in TanStack Query. Persist nothing sensitive in localStorage or sessionStorage.
- The controls of the app shell (organization switcher, navigation, account menu) never fetch
  the session or the current organization: they read the guards' data without fetching
  (`useSessionData()`, or the generated hook with `enabled: false`). They stay on screen and
  re-render during a sign-out, and a fetching observer would ask again after `clear()`. A page
  may subscribe with the generated hook as usual when it needs the library's refetch of stale
  data on mount (`/` does). The organization's role comes from `useOrg()`. Never remove a query
  a mounted component observes: it is rebuilt and fetched again on the next render (ADR-0006,
  "The organization guard").
- A public page that shows the session subscribes to `onUnauthenticated` and renders again on an
  event: no guard is above it, and the event's `clear()` removes its session query silently
  (ADR-0006, "The route guard").
- Secrets (an invitation token, a password, an invitation link) never sit in a mutation's state
  while the page is mounted: `gcTime: 0` plus `reset()` in the `mutate()` callbacks, or a direct
  call kept in component state. Test it after the request settled, with the page still mounted.
- When this tab's own session ends by the user's choice (sign-out, revoking this session), leave
  through `useLeaveSignedOut` (`src/shared/auth`); the page does not call `queryClient.clear()`
  itself there. Sign-in (`adopt-session.ts`: `clear()` before `setQueryData`) and `SessionEvents`
  keep their own `clear()`.
- Callbacks given to `useMutation(...)` (hook level) still run after `queryClient.clear()`: the
  clear removes the mutation from the cache but does not cancel its request, so a response that
  arrives after a sign-in, sign-out, expiry or identity change would write the previous user's
  data into the new user's cache. Write to the cache only from callbacks given to `mutate(...)`
  (they do not run once the component is gone), or check in a hook-level callback that the cache
  generation is still the one the mutation started in. Queries need no such check: `clear()`
  cancels them silently.
- Errors: map `error.code` to messages in the single error module. Do not show raw server text.
- Do not hard-code server limits or windows (upload size, rows, re-authentication minutes) in UI
  text; read them from the API or generated constants, or leave a TODO.

## Every screen
- Has designed loading, empty and error states, and a keyboard path.
- Never conveys a state by color alone; always add a text label.
- Destructive actions use a confirmation dialog; sensitive actions can trigger the
  re-authentication dialog (handled by the fetch wrapper, not per screen).
- Actions the server would refuse for the user's role are hidden, with the rule mirrored from the
  service and tested row by row; a refusal that still comes shows a text and reloads the
  organization and the affected lists.
- A dialog waiting for its request's answer (a link shown once, a refusal's text) cannot be
  closed while the request is on its way: use `closeUnlessBusy` (`src/shared/ui/close-guard.ts`)
  as its `onOpenChange` and mark Cancel `aria-disabled`. The one exception is stopping an upload
  (ADR-0006, "Projects and datasets"): its outcome is then unknown, so the page says so and
  reloads the list.
- Lengths the server limits are counted as it counts them: `textProblem` in
  `src/shared/lib/text-limit.ts` (NFC, trimmed, code points and UTF-8 bytes), never `.length`.
- One `use*` mutation hook serves many controls (rows of a table): a second `mutate()` replaces
  the callbacks of the first, still on its way. While it is pending, block every control that
  could call it again (busy, `blockOpeningWhile`), not only the one that started it.
- A busy button keeps focus and is not disabled: `busy` sets `aria-disabled` and ignores clicks
  and the implicit submit of its form. A control that opens something on `pointerdown` or on
  keys (a menu trigger) needs `blockOpeningWhile(busy)` (`shared/ui/menu-trigger.ts`) too; a new
  menu trigger with busy needs a reopen test (pointerdown, Enter, Space, arrows) and a test that
  Tab still leaves it.

## Design system
- Use tokens (CSS variables) only. No raw hex, no arbitrary colors.
- Olive = primary action and pass; mustard (`highlight`) = best-value row and pill only; rust =
  destructive and failed.
- Fonts: Plex Sans for UI, Plex Mono (tabular figures) for data, small uppercase mono for
  overlines and table headers, Fraunces only for headings of 24px and larger.
- Radius 4px controls, 6px cards and dialogs. Shadows only on popovers, menus and dialogs.
- Build new UI from `src/shared/ui` components. Add a component there (with its styleguide entry
  and test) instead of styling one-offs inside a feature.
- The shadcn CLI is not used. Write components by hand following shadcn/ui patterns.

## Security
- Render user data as text. Never use `dangerouslySetInnerHTML`. Client-sent strings (a user
  agent) are shown cut to one line, never as markup.
- A link from the API shown to the user is checked to be a plain web link (`http:`/`https:`, no
  user name or password) and is rebuilt from what was checked: the invitation link is
  `inviteLinkFor(origin, token)` (`src/shared/auth/invite-link.ts`), never the raw string or its
  parsed `href`.
- A one-time secret shown on screen (an invitation link) goes into a read-only input with Copy,
  never an `<a href>`, and is gone when its dialog closes. Copy reports success only when the
  clipboard call resolved.
- New-password fields: `autocomplete="new-password"`, emptied after every server answer, never in
  URLs, caches or logs.
- An invitation token from the URL fragment is read, cleared with `history.replaceState`, and sent
  only in a POST body.
- No external scripts, fonts or runtime network calls besides the API. After a production build,
  grep `dist/` for external URLs.
- New dependencies only after approval. After every `pnpm add/install`, run
  `git diff pnpm-workspace.yaml` and reject unexpected entries (for example
  `minimumReleaseAgeExclude`).

## Tests and checks
- Component tests for variants and ARIA; interaction tests for dialogs and menus (focus trap,
  Escape, focus return).
- The contrast test must pass; do not weaken it to make a token fit. Change the token.
- One Playwright smoke scenario at the end of stage 1.

## Commands
- Check everything: `pnpm --filter web lint && pnpm --filter web typecheck && pnpm --filter web test`
- Styleguide: run the dev server and open `/dev/styleguide` (dev only).
- Regenerate the API client: see CLAUDE.md.

## Definition of done (frontend)
1. Lint, typecheck and tests pass; the contrast test passes.
2. All states of the new screen or component are visible in the styleguide or covered by tests.
3. Checked in light and dark themes.
4. The author can explain every changed part.
5. A short journal entry if something non-obvious happened with the agent.
