---
name: "security-pr-review"
description: "Run a security review of a PR touching auth, sessions, CSRF, RLS, secrets or tenant isolation: independent reviewer, verify findings, fix with tests, log results. Use before merging such a PR."
---

# Security review of a PR

Use for any PR that touches authentication, sessions, CSRF, RLS/tenancy, secrets,
user-provided API keys, or invitations. The goal is a second pair of eyes with a clean
context, then verification by you; the human still reviews and merges.

## 1. Prepare
- Working tree must be clean (commit or stash first; `.claude/` local files aside).
  Never run `git checkout` or `git restore` over uncommitted work.
- Compute the diff WITHOUT switching branches: `git diff <base>...<branch>`.
  For a stacked PR the base is the parent branch: `gh pr view <N> --json baseRefName`.
- The reviewer reads files from the working tree. If you keep working while it runs,
  do it in a separate worktree (`git worktree add ../<dir> -b <branch> <base>`, then
  `uv sync` there), not by switching branches under it.

## 2. Independent review
- Run `security-reviewer` as an independent subagent with a fresh context and read-only instructions per `docs/codex-workflow.md`. Pass the exact diff, relevant ADR sections, and focus areas.
- Required report format: severity, file:line, what is wrong, how to exploit it,
  suggested fix, and what could not be verified.

## 3. Verify every finding yourself
Read the code for each finding. Mark it CONFIRMED or FALSE POSITIVE with a one-line reason.
Sort by severity. Report to the human before changing anything.

## 4. Fix (after the human agrees)
- One commit per finding, each with a test that fails without the fix.
- Break-test: temporarily break the protection and see the new test fail, then restore.
  Use a disposable test checkout and restore the test fixture from its verified copy.
- Typical checks: no secrets/tokens/passwords/e-mails in logs or error messages; SQL
  parameters not leaked in errors (engine has `hide_parameters=True`); membership check
  before any tenant query; CSRF on every unsafe route (`tests/test_routes.py`); tests run
  as the non-privileged app role `benchpress_app`; counters and pool usage tested with
  parallel requests (`tests/test_concurrency.py`).
- If the fix changes the API: `pnpm --filter api-client generate` and commit the client.

## 5. Finish
- Run the full backend gate from AGENTS.md:
  `uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest`.
- Update the PR description with the findings and what was fixed.
- Entry in `docs/journal/YYYY-MM-DD-<topic>.md` (see the adr-and-journal skill): findings by severity, how
  many were real, what the human review found that the agent missed (and the reverse),
  cost if measured.
- Do not merge; the human decides.
