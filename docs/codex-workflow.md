# Calibreleaf development with Codex

Calibreleaf retains the earlier BenchPress name in commands and packages.
See [Quick start](../README.md#quick-start), [development and testing](development.md) and [operations and safeguards](operations.md).

Start Codex in a trusted local Calibreleaf checkout. Use a dedicated checkout when another session is active. The project selects full filesystem and network access under the local account and disables Codex command approval prompts. Keep credentials and tool configuration protected. Shell environment filtering limits inherited variables. Codex retains the local account's access to credential files and services. Use disposable test data and keep real secret values out of agent inputs, logs, diffs, and evidence.

## Development

- The owner approves the plan and merge. Work through the approved plan in the local session, including edits, Alembic revisions, package-manager updates, client generation, Docker, and tests. Include any new dependency in the approved plan. Destructive operations and changes to product security policy also require explicit owner approval.
- Change lockfiles with uv or pnpm, generate the client with the project command, and add an Alembic revision for changes to migrations already on main. Use a dedicated Compose project and a free localhost port on shared machines. Keep existing dev volumes. Run Alembic as the database owner role and verify RLS as the application role.
- Stage explicit paths, commit, push the branch, and open the PR. Verify CI for the published head and follow branch protection. Give the owner the result and verification limits before merge.

## Independent review

Start each reviewer as a subagent in the local session with a fresh context and the corresponding role from `.codex/agents`. Provide the exact base and revision, the plan or diff, review scope, relevant ADR excerpts, acceptance criteria, and bounded evidence. Have reviewers return findings to the caller. Reviewers inherit the session's permissions. Read-only behavior comes from their instructions.

Reviewers may inspect the supplied material and use only read-only tools needed by their role. Plan review uses the supplied evidence without shell or MCP calls. For factual review, supply official source excerpts and their URLs. The caller runs tests, starts services, collects UI evidence, applies approved fixes, stages, commits, and publishes.

Project browser tools and Playwright MCP are disabled. Keep unrelated user MCP integrations outside BenchPress work and review. Use the existing Playwright smoke and local browser checks on disposable data. Give the UI reviewer evidence for light and dark themes, desktop and narrow widths, keyboard focus, and feedback. Keep screenshots and traces in ignored outputs and treat test login and invitation traces as sensitive.

## Hooks

Use `/hooks` to inspect and trust the project hooks. `PreToolUse` checks patch paths and rejects recognized destructive Git commands. The patch checks protect secret dotenv files and enforce package-manager lockfile edits, client regeneration, and new revisions for migrations already on main. `PostToolUse` reports encoding and pnpm policy issues. Hook coverage depends on trust and tool routing. Run both the Codex and Claude hook tests when changing the adapter.
