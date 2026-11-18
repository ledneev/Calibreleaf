#!/usr/bin/env python3
"""Claude Code hook guards for this repository.

Usage (wired in .claude/settings.json):
    guard.py pre-edit    PreToolUse  Edit|Write|MultiEdit  block edits to protected files
    guard.py post-edit   PostToolUse Edit|Write|MultiEdit  detect broken encoding (mojibake)
    guard.py pre-bash    PreToolUse  Bash                  stop destructive git on a dirty tree
    guard.py post-bash   PostToolUse Bash                  review pnpm-workspace.yaml after pnpm
    guard.py pre-mcp     PreToolUse  mcp__.*[Pp]laywright.* allow only safe Playwright MCP calls

The hook JSON arrives on stdin. Exit codes:
    0  allow / nothing to say
    2  block (pre hooks) or feed the message back to Claude (post hooks); stderr is shown to Claude
    1  internal error of this script (non-blocking, visible in the transcript)

pre-mcp fails closed: an internal error or unreadable input gives 2, not 1. Its settings.json
entry adds two protections for failures outside main(): the command ends with `|| exit 2`
(a crash, an import error or a missing uv exits non-zero) and `onFailure: "block"` with a
timeout (also covers a hook that hangs).

Standard library only. Runs the same on Windows, macOS and Linux.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

# ---------------------------------------------------------------- configuration

MIGRATIONS_DIR = "apps/api/migrations/versions/"
LOCKFILES = {"pnpm-lock.yaml", "uv.lock"}
ENV_ALLOWED = {".env.example", ".env.sample"}
# Generated code that must never be edited by hand: `pnpm --filter api-client generate`
# writes the OpenAPI schema and the orval client (packages/api-client/package.json).
GENERATED_DIRS: tuple[str, ...] = (
    "packages/api-client/src/generated/",
    "packages/api-client/openapi.json",
)
# The hooks and their wiring: an agent that could edit them could switch every guard off
# (disableAllHooks, a removed matcher, a guard.py that always exits 0). Edit, Write and
# MultiEdit on them are blocked unless the human started Claude Code with
# BENCHPRESS_GUARD_MAINTENANCE=1; the hook reads it from its own process environment, which
# it inherits from the claude process. Bash still bypasses this: it raises the bar only.
# To be extended with .mcp.json and .claude/agents/ui-reviewer.md in PR 2.
HOOK_CONFIG_DIRS: tuple[str, ...] = (".claude/hooks/",)
HOOK_CONFIG_FILES: tuple[str, ...] = (".claude/settings.json", ".claude/settings.local.json")
MAINTENANCE_ENV = "BENCHPRESS_GUARD_MAINTENANCE"

# Files that contain mojibake samples on purpose (patterns, test data). Still checked for
# valid UTF-8.
MOJIBAKE_SAMPLES = {".claude/hooks/guard.py", ".claude/hooks/test_guard.py"}

TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".txt",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".sql",
    ".ini",
    ".cfg",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".css",
    ".html",
    ".sh",
}

# Playwright MCP (pre-mcp). The table mirrors `tools/list` of the pinned version, snapshot in
# .claude/hooks/testdata/playwright-mcp-<version>-tools.json (made by tools/dump_mcp_tools.mjs).
# A version bump re-dumps the snapshot and updates this table; test_guard_mcp.py fails until
# both agree. Unknown tools and unknown parameters are blocked, so drift cannot slip through.
PLAYWRIGHT_MCP_VERSION = "0.0.85"
MCP_DOC = "docs/browser-mcp.md"  # named in every block message
MCP_SERVER_NAME = "playwright"
MCP_TOOL_PREFIX = f"mcp__{MCP_SERVER_NAME}__"
# The settings.json matcher is wider than the prefix: a Playwright server registered under
# another name (a plugin, `claude mcp add playwright-mcp`, a user-scope entry, `Playwright`)
# still reaches this hook and is blocked with a hint instead of running unchecked. A server
# renamed without "playwright" in its name is not covered (residual risk, docs/browser-mcp.md).
MCP_HOOK_MATCHER = "mcp__.*[Pp]laywright.*"
# Denied whatever the arguments; repeated in the permissions of .claude/settings.json.
# run_code_unsafe runs code in the server process, evaluate runs JS in the page instead of
# acting as a user, file_upload and drop read local files, tabs opens extra pages,
# network_request returns request and response headers (session cookie, CSRF token) and
# bodies (a login request carries the password). The list (browser_network_requests:
# method, URL, status) stays allowed.
MCP_DENIED_TOOLS = frozenset(
    {
        "browser_run_code_unsafe",
        "browser_evaluate",
        "browser_file_upload",
        "browser_drop",
        "browser_tabs",
        "browser_network_request",
    }
)
# Parameters that name a local file. The server writes or reads it inside the workspace root,
# which is the repository: a call with one could overwrite any tracked file, bypassing the
# Edit/Write hooks.
MCP_PATH_PARAMS = frozenset({"filename", "paths"})
MCP_URL_PARAMS = frozenset({"url"})
# The only origin the browser may be sent to: the Vite dev server, started with --strictPort so
# it never moves to another port. Same value as --allowed-origins in .mcp.json.
MCP_ALLOWED_ORIGIN = "http://localhost:5173"
# Anything after the origin must start with / ? or # and be printable ASCII without a backslash:
# WHATWG URL parsers treat a backslash as a slash, Python's urlsplit does not.
_URL_TAIL_CHARS = "".join(chr(c) for c in range(0x21, 0x7F) if chr(c) != chr(92))
MCP_URL_RE = re.compile(
    re.escape(MCP_ALLOWED_ORIGIN) + "(?:[/?#][" + re.escape(_URL_TAIL_CHARS) + "]*)?"
)
MCP_TOOL_PARAMS: dict[str, frozenset[str]] = {
    "browser_click": frozenset({"element", "target", "doubleClick", "button", "modifiers"}),
    "browser_close": frozenset(),
    "browser_console_messages": frozenset({"level", "all", "filename"}),
    "browser_drag": frozenset({"startElement", "startTarget", "endElement", "endTarget"}),
    "browser_drop": frozenset({"element", "target", "paths", "data"}),
    "browser_emulate_media": frozenset(
        {"colorScheme", "reducedMotion", "forcedColors", "contrast", "media"}
    ),
    "browser_evaluate": frozenset({"element", "target", "function", "filename"}),
    "browser_file_upload": frozenset({"paths"}),
    "browser_fill_form": frozenset({"fields"}),
    "browser_find": frozenset({"text", "regex", "maxResults", "filename"}),
    "browser_handle_dialog": frozenset({"accept", "promptText"}),
    "browser_hover": frozenset({"element", "target"}),
    "browser_navigate": frozenset({"url"}),
    "browser_navigate_back": frozenset(),
    "browser_network_request": frozenset({"index", "part", "filename"}),
    "browser_network_requests": frozenset({"static", "filter", "all", "filename"}),
    "browser_press_key": frozenset({"key"}),
    "browser_resize": frozenset({"width", "height"}),
    "browser_run_code_unsafe": frozenset({"code", "filename"}),
    "browser_select_option": frozenset({"element", "target", "values"}),
    "browser_snapshot": frozenset({"target", "filename", "depth", "boxes"}),
    "browser_tabs": frozenset({"action", "index", "url", "isolatedContext"}),
    "browser_take_screenshot": frozenset(
        {"element", "target", "type", "filename", "fullPage", "scale"}
    ),
    "browser_type": frozenset({"element", "target", "text", "submit", "slowly"}),
    "browser_wait_for": frozenset({"time", "text", "textGone"}),
}

# ---------------------------------------------------------------- pure helpers


def protected_reason(rel: str, in_main: bool) -> str | None:
    """Return why `rel` (posix path relative to repo root) must not be edited, else None."""
    name = rel.rsplit("/", 1)[-1]
    if name == ".env" or (name.startswith(".env.") and name not in ENV_ALLOWED):
        return "environment files with secrets must not be edited by the agent"
    if name in LOCKFILES:
        return "lockfiles are changed only by the package manager (uv / pnpm), never by hand"
    if rel.startswith(MIGRATIONS_DIR) and in_main:
        return (
            "this migration already exists on main; never edit applied migrations, "
            "add a new revision instead"
        )
    for directory in GENERATED_DIRS:
        if rel.startswith(directory):
            return "generated code; regenerate it with the project command instead"
    return None


def hook_config_reason(rel: str, maintenance: bool) -> str | None:
    """Return why `rel` (posix path relative to repo root) is hook config the agent must not
    edit, else None. Case-insensitive: Windows and macOS file systems are."""
    if maintenance:
        return None
    folded = rel.casefold()
    if folded in HOOK_CONFIG_FILES or folded.startswith(HOOK_CONFIG_DIRS):
        return (
            "the Claude Code hooks and their settings are changed only in a maintenance "
            f"session: the human starts claude with {MAINTENANCE_ENV}=1"
        )
    return None


# UTF-8 Cyrillic text decoded with the wrong code page looks like "РџР°СЂРѕР»Рё" (cp1251)
# or "Ð¿Ð°Ñ€Ð¾Ð»Ð¸" (cp1252). The lead byte shows up as Р/С or Ð/Ñ followed by a character
# from the 0x80-0xBF range of that code page.
def _high_chars(codec: str) -> str:
    return bytes(range(0x80, 0xC0)).decode(codec, errors="ignore")


_MOJIBAKE_PATTERNS = (
    re.compile("[РС][" + re.escape(_high_chars("cp1251")) + "]"),
    re.compile("[ÐÑ][" + re.escape(_high_chars("cp1252")) + "]"),
)


def looks_like_mojibake(text: str) -> bool:
    if "�" in text:
        return True
    # Three or more hits: a lone legitimate word such as "Рёбра" must not trigger.
    return any(len(p.findall(text)) >= 3 for p in _MOJIBAKE_PATTERNS)


# Arguments of the same command: stop at ; & | and line ends, so `git checkout main && ls .`
# is not read as `git checkout .`.
_ARGS = r"[^;&|\n]*?"
_GIT_DESTRUCTIVE = re.compile(
    r"\bgit\b(?:\s+-C\s+\S+)?\s+(?P<verb>"
    # `checkout -- f`, `checkout HEAD -- f`, `checkout .`, `checkout -f main`
    r"checkout\b" + _ARGS + r"\s(?:--(?=\s|$)|\.(?=\s|$)|-f\b|--force\b)"
    r"|switch\b" + _ARGS + r"\s(?:-f|--force|--discard-changes)\b"
    r"|restore\b"
    r"|reset\b" + _ARGS + r"\s--(?:hard|merge)\b"
    r"|clean\b" + _ARGS + r"\s(?:-\w*f\w*|--force)\b"
    r"|stash\s+(?:drop|clear)\b)"
)

# Text that is data, not commands: quoted strings (commit messages, sed scripts, echo) and
# heredocs that feed a commit message, a file or gh. Without this, a commit message that
# mentions a destructive command is blocked. Still checked: a quoted string that a shell
# runs (`bash -c '...'`, `pwsh -Command "..."`, `eval`, `iex`) and a heredoc fed to a shell.
_QUOTED = re.compile(
    r"""(?P<run>(?:\s-c|\s-Command|\beval|\biex|\bInvoke-Expression)\s+)?"""
    r"""(?P<q>"(?:[^"\\]|\\.)*"|'[^']*')""",
    re.I,
)
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)
_DATA_HEREDOC_LINE = re.compile(r"\bgit\s+(?:commit|tag)\b|\bcat\s*>|\bgh\b")


def _without_data(command: str) -> str:
    def heredoc(match: re.Match[str]) -> str:
        line_start = command.rfind("\n", 0, match.start()) + 1
        intro = command[line_start : match.start()]
        return " " if _DATA_HEREDOC_LINE.search(intro) else match.group(0)

    def quoted(match: re.Match[str]) -> str:
        return match.group(0) if match.group("run") else " Q "

    return _QUOTED.sub(quoted, _HEREDOC.sub(heredoc, command))


def classify_git(command: str) -> str | None:
    """Return 'worktree' if the command can discard uncommitted work, 'untracked' if it can
    delete untracked files, 'stash' if it can destroy a stash, else None."""
    match = _GIT_DESTRUCTIVE.search(_without_data(command))
    if not match:
        return None
    verb = match.group("verb")
    if verb.startswith("stash"):
        return "stash"
    if verb.startswith("clean"):
        return "untracked"
    # `git restore --staged` only touches the index.
    if (
        verb.startswith("restore")
        and "--staged" in command
        and "--worktree" not in command
        and " -W" not in command
    ):
        return None
    return "worktree"


_PNPM_CHANGES_DEPS = re.compile(r"\bpnpm\b.*?\b(?:add|install|i|update|up|upgrade|remove|rm)\b")


def is_pnpm_dependency_command(command: str) -> bool:
    return bool(_PNPM_CHANGES_DEPS.search(command))


# ---------------------------------------------------------------- git helpers


def url_matches_allowed_origin(url: str) -> bool:
    """First layer: the raw string is the allowed origin plus an optional ASCII tail."""
    return MCP_URL_RE.fullmatch(url) is not None


def url_parts_are_local(url: str) -> bool:
    """Second layer, independent of the regex: a URL parser agrees on scheme and authority.

    An exact netloc also rules out userinfo, another host and another port.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "http" and parts.netloc == MCP_ALLOWED_ORIGIN.removeprefix("http://")


def mcp_url_allowed(url: object) -> bool:
    return isinstance(url, str) and url_matches_allowed_origin(url) and url_parts_are_local(url)


def mcp_block_reason(tool_name: object, tool_input: object) -> str | None:
    """Return why a Playwright MCP call must be blocked, else None. Anything unexpected blocks."""
    if not isinstance(tool_name, str):
        return f"{tool_name!r} is not a tool name"
    if not tool_name.startswith(MCP_TOOL_PREFIX):
        server = tool_name.removeprefix("mcp__").split("__", 1)[0]
        return (
            f"{tool_name!r} comes from MCP server {server!r}, not {MCP_SERVER_NAME!r}: register "
            f"the Playwright MCP server as {MCP_SERVER_NAME!r} (.mcp.json), or add this server "
            "to the table in guard.py after a review"
        )
    tool = tool_name.removeprefix(MCP_TOOL_PREFIX)
    if tool in MCP_DENIED_TOOLS:
        return f"{tool} is denied in this project"
    known = MCP_TOOL_PARAMS.get(tool)
    if known is None:
        return (
            f"{tool} is not in the tool table for @playwright/mcp@{PLAYWRIGHT_MCP_VERSION}; "
            "update the table and its snapshot first"
        )
    if not isinstance(tool_input, dict):
        return "the tool input is not an object"
    params = set(cast("dict[str, object]", tool_input))  # JSON object keys are strings
    unknown = sorted(params - known)
    if unknown:
        return f"unknown parameter(s) {', '.join(unknown)} for {tool}"
    paths = sorted(params & MCP_PATH_PARAMS)
    if paths:  # whatever the value: no path is validated, none is needed
        return (
            f"path parameter(s) {', '.join(paths)} are not allowed: the server writes them into "
            "the repository. Omit them; a screenshot without filename is saved to the MCP "
            "output directory and returned in the answer"
        )
    values = cast("dict[str, object]", tool_input)
    for name in sorted(params & MCP_URL_PARAMS):
        if not mcp_url_allowed(values[name]):
            return (
                f"{name} {values[name]!r} is not allowed: only {MCP_ALLOWED_ORIGIN} with an "
                "optional path, query or fragment"
            )
    return None


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def exists_on_main(root: Path, rel: str) -> bool:
    has_origin = run_git(root, "rev-parse", "--verify", "-q", "origin/main").returncode == 0
    ref = "origin/main" if has_origin else "HEAD"
    return run_git(root, "cat-file", "-e", f"{ref}:{rel}").returncode == 0


def tree_is_dirty(root: Path, *, untracked: bool = False) -> bool:
    """Uncommitted changes to tracked files; with `untracked`, untracked files count too."""
    mode = "--untracked-files=normal" if untracked else "--untracked-files=no"
    result = run_git(root, "status", "--porcelain", mode)
    return result.returncode == 0 and bool(result.stdout.strip())


# ---------------------------------------------------------------- hook handlers


def relative_path(root: Path, file_path: str) -> str | None:
    try:
        return Path(file_path).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def candidate_roots(root: Path, file_path: str) -> list[Path]:
    """Every root the file is checked against: CLAUDE_PROJECT_DIR and each listed worktree that
    contains the file.

    Hooks run with root = CLAUDE_PROJECT_DIR, the checkout the session started in; a file in
    another worktree (`git worktree add`) lies outside it. The worktree list is built from
    .git/worktrees/*/gitdir, which an edit can plant, so a listed worktree may only ADD a
    root: callers block if any root blocks, and never drop CLAUDE_PROJECT_DIR.
    """
    roots = [root] if relative_path(root, file_path) is not None else []
    try:
        listing = run_git(root, "worktree", "list", "--porcelain")
    except OSError:
        return roots
    for line in listing.stdout.splitlines() if listing.returncode == 0 else []:
        if line.startswith("worktree "):
            candidate = Path(line.removeprefix("worktree "))
            if candidate not in roots and relative_path(candidate, file_path) is not None:
                roots.append(candidate)
    return roots


def pre_edit(data: dict, root: Path) -> int:
    file_path = (data.get("tool_input") or {}).get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return 0
    maintenance = os.environ.get(MAINTENANCE_ENV) == "1"
    for base in candidate_roots(root, file_path):
        rel = relative_path(base, file_path)
        if rel is None:
            continue
        needs_git = rel.startswith(MIGRATIONS_DIR)
        reason = hook_config_reason(rel, maintenance=maintenance) or protected_reason(
            rel, in_main=exists_on_main(base, rel) if needs_git else False
        )
        if reason:
            print(
                f"BLOCKED: {rel}: {reason}. Ask the human if you believe this edit is required.",
                file=sys.stderr,
            )
            return 2
    return 0


def post_edit(data: dict, root: Path) -> int:
    file_path = (data.get("tool_input") or {}).get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return 0
    path = Path(file_path)
    if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
        return 0
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        print(
            f"ENCODING: {file_path} is not valid UTF-8. Rewrite it as UTF-8 without BOM "
            "(do not edit files through PowerShell).",
            file=sys.stderr,
        )
        return 2
    # A sample file only if every root agrees (and there is at least one root).
    rels = [relative_path(base, file_path) for base in candidate_roots(root, file_path)]
    if rels and all(rel in MOJIBAKE_SAMPLES for rel in rels):
        return 0
    if looks_like_mojibake(text):
        print(
            f"ENCODING: {file_path} contains garbled text (mojibake, for example "
            "'РџР°СЂРѕР»Рё' instead of 'Пароли'). Restore the original text and rewrite the "
            "file as UTF-8 using the Edit/Write tools, not PowerShell.",
            file=sys.stderr,
        )
        return 2
    return 0


def pre_bash(data: dict, root: Path) -> int:
    command = (data.get("tool_input") or {}).get("command") or ""
    kind = classify_git(command)
    if kind is None:
        return 0
    if kind == "stash":
        print(
            "BLOCKED: this command permanently deletes a stash. Ask the human first.",
            file=sys.stderr,
        )
        return 2
    if kind == "untracked":
        if tree_is_dirty(root, untracked=True):
            print(
                "BLOCKED: git clean deletes untracked files and there are some. List them "
                "with `git clean -n` and ask the human, or remove specific files by name.",
                file=sys.stderr,
            )
            return 2
        return 0
    if tree_is_dirty(root):
        print(
            "BLOCKED: this git command can discard uncommitted changes and the working tree "
            "is dirty. Commit or `git stash` first, or do the experiment in a separate "
            "`git worktree`. Never revert files with uncommitted work.",
            file=sys.stderr,
        )
        return 2
    return 0


def post_bash(data: dict, root: Path) -> int:
    command = (data.get("tool_input") or {}).get("command") or ""
    if not is_pnpm_dependency_command(command):
        return 0
    result = run_git(root, "diff", "--", "pnpm-workspace.yaml")
    if result.returncode != 0 or not result.stdout.strip():
        return 0
    diff = result.stdout[:3000]
    print(
        "REVIEW: pnpm changed pnpm-workspace.yaml. Unexpected entries (for example "
        "minimumReleaseAgeExclude or build-script allowances) weaken supply-chain "
        "protection. Do not keep them without the human's approval: show this diff, revert "
        "unwanted lines, and pick an older package version instead.\n" + diff,
        file=sys.stderr,
    )
    return 2


def pre_mcp(data: dict[str, object], root: Path) -> int:
    reason = mcp_block_reason(data.get("tool_name"), data.get("tool_input"))
    if reason:
        print(
            f"BLOCKED: {reason}. Playwright MCP calls are restricted by .claude/hooks/guard.py "
            f"(see {MCP_DOC}). Ask the human if you believe this call is required.",
            file=sys.stderr,
        )
        return 2
    return 0


HANDLERS = {
    "pre-edit": pre_edit,
    "post-edit": post_edit,
    "pre-bash": pre_bash,
    "post-bash": post_bash,
    "pre-mcp": pre_mcp,
}
# Modes that must fail closed: any internal error or unreadable input blocks the call.
FAIL_CLOSED = {"pre-mcp"}


def main(argv: list[str]) -> int:
    fail = 2 if argv[1:2] and argv[1] in FAIL_CLOSED else 1
    if len(argv) != 2 or argv[1] not in HANDLERS:
        print(f"usage: guard.py {{{'|'.join(HANDLERS)}}}", file=sys.stderr)
        return fail
    try:
        for stream in (sys.stdin, sys.stderr):
            with contextlib.suppress(AttributeError, ValueError):
                stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        parsed: object = json.loads(sys.stdin.read() or "{}")
        if not isinstance(parsed, dict):
            raise TypeError("hook input is not a JSON object")
        data = cast("dict[str, object]", parsed)
        cwd = data.get("cwd")
        root = Path(
            os.environ.get("CLAUDE_PROJECT_DIR") or (cwd if isinstance(cwd, str) else ".") or "."
        )
        return HANDLERS[argv[1]](data, root)
    except Exception as exc:  # fail open (1), except for FAIL_CLOSED modes (2)
        verdict = "BLOCKED (fails closed)" if fail == 2 else "non-blocking"
        print(f"guard.py internal error ({type(exc).__name__}): {exc}; {verdict}", file=sys.stderr)
        return fail


if __name__ == "__main__":
    sys.exit(main(sys.argv))
