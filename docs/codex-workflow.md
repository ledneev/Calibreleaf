# BenchPress development with Codex

Start a local Codex session in the intended Git worktree. Confirm the active branch, session profile, trusted hook source, and exposed MCP servers. Codex CLI 0.172.0 on Windows is the migration baseline. Repeat the permission probes when changing the client, sandbox backend, checkout layout, or tool configuration.

## Development and review

- Use `benchpress-dev` for normal implementation. Keep only one writable project worktree in the session. Keep real credentials and secret environment files outside all roots available to the agent. `.env` deny patterns are a second layer for existing files. Windows can snapshot matching paths at process startup, so a long-running process may miss a newly created file. `.env.example` may contain placeholders.
- Use a fresh `benchpress-review` session for independent review. Set `default_permissions="benchpress-review"` in that invocation and verify effective settings. Reviewers receive the exact revision and base, scope, acceptance conditions, and bounded supporting material. Use `git --no-optional-locks status` in read-only sessions. Capture tests outside the review session when they require writable caches or Docker.
- With a separate read-only session, use the instructions in the corresponding `.codex/agents` file if the client cannot enforce the intersection of the subagent and parent capabilities. The plan reviewer reads local evidence. The facts reviewer uses official web sources. Use shell with an isolated read-only session for Git or file reads when a dedicated reader is unavailable. Server, connector, browser, and shell permissions apply through separate controls. Verify exposed tools in each reviewer session. Only the caller stages, commits, publishes, and makes approved fixes.
- The project config disables Playwright and built-in browser surfaces. User-level MCP servers can still be inherited. Before starting a BenchPress session, inspect `codex mcp list` from the worktree and disable unrelated servers for that invocation with `-c mcp_servers.<name>.enabled=false`. Verify the result using the same override with `codex mcp list`. Keep personal server settings outside the repository. An organization with managed Codex policy can enforce a server allowlist across sessions.
- In parallel, the ChatGPT context-preparation session uses read-only evidence from Git, ADRs, and the journal. Keep its output in ChatGPT or a separate local destination outside both active worktrees. The migration checkout is reserved for migration changes.

## Protected operations

The development profile protects Git metadata, instructions, Claude and Codex configuration, existing migration directories, lockfiles, and generated client paths. Run pre-authorized Git metadata operations, dependency changes, migration creation, and code generation in the operator terminal with the exact working directory, paths, and command. Save the exit status and verify the resulting diff. Merge, history rewriting, permanent deletion, and changes that weaken protections require the owner's decision. Do not grant the review session access to the host Docker socket, GitHub credentials, or externally writable tools.

Use the operator terminal for local service lifecycle, tests requiring Docker, and publication. For example, run `docker desktop start --timeout 60`, check `docker version --format '{{.Server.Version}}'`, and use a dedicated Compose project and free localhost port for shared machines. Verify PostgreSQL role and RLS behavior with the application role and use Alembic with the owner role. Keep the existing dev volume. Check GitHub access with `gh auth status`, push the reviewed branch explicitly, open the PR with the reviewed description, and watch `gh pr checks` for its current head.

## Hooks and UI evidence

The local `PreToolUse` hook validates patch paths and checks Git commands with the existing Python policies. The `PostToolUse` hook reports encoding and pnpm policy problems after an operation. A hook denial returned by the script is explicit. Failure to start the hook, a timeout, untrusted configuration, or unsupported tool routing can leave a call unchecked. Filesystem restrictions and tool availability enforce critical boundaries independently. Follow the client's hook-trust flow after checking the file diff. Run `uv run pytest .codex/hooks` and the existing Claude hook tests when changing hook logic.

Playwright MCP is disabled in the project profile. Use the existing Playwright smoke and a separate manual local browser check on disposable data. The UI reviewer reads the diff and supplied evidence, checks light and dark themes, desktop and narrow viewports, keyboard focus and feedback, and identifies what was observed by the human. Store test screenshots and traces in ignored outputs. Invitation and login traces can contain test credentials.

## Migration integration order

1. Review the tooling-only `chore/codex-migration` PR against `main` and its CI at the final head. The owner approves merge and accepts the operating profiles first.
2. Verify that `feat/stage2-first-run-a` remains at the saved baseline. With the owner's approval, merge the updated `main` into the product branch and check that all eight original commits remain reachable. Verify the three-dot diff from the updated `main`, resolve any unexpected product conflicts with the owner, and compare product paths with the saved baseline.
3. Run the PR-2a cycle on its final SHA, including the full Python suite, web checks, contract generation, smoke, and the Run, Queued, Stop, Cancelled demo. Use signed-off findings and current check results for the product PR. PR-2b remains a separate decision.
