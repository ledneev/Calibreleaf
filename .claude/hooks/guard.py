#!/usr/bin/env python3
"""Claude Code hook guards for this repository.

Usage (wired in .claude/settings.json):
    guard.py pre-edit    PreToolUse  Edit|Write|MultiEdit  block edits to protected files
    guard.py post-edit   PostToolUse Edit|Write|MultiEdit  detect broken encoding (mojibake)
    guard.py pre-bash    PreToolUse  Bash                  stop destructive git on a dirty tree
    guard.py post-bash   PostToolUse Bash                  review pnpm-workspace.yaml after pnpm

The hook JSON arrives on stdin. Exit codes:
    0  allow / nothing to say
    2  block (pre hooks) or feed the message back to Claude (post hooks); stderr is shown to Claude
    1  internal error of this script (non-blocking, visible in the transcript)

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


def pre_edit(data: dict, root: Path) -> int:
    file_path = (data.get("tool_input") or {}).get("file_path")
    if not file_path:
        return 0
    rel = relative_path(root, file_path)
    if rel is None:
        return 0
    needs_git = rel.startswith(MIGRATIONS_DIR)
    reason = protected_reason(rel, in_main=exists_on_main(root, rel) if needs_git else False)
    if reason:
        print(
            f"BLOCKED: {rel}: {reason}. Ask the human if you believe this edit is required.",
            file=sys.stderr,
        )
        return 2
    return 0


def post_edit(data: dict, root: Path) -> int:
    file_path = (data.get("tool_input") or {}).get("file_path")
    if not file_path:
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
    if relative_path(root, file_path) in MOJIBAKE_SAMPLES:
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


HANDLERS = {
    "pre-edit": pre_edit,
    "post-edit": post_edit,
    "pre-bash": pre_bash,
    "post-bash": post_bash,
}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in HANDLERS:
        print(f"usage: guard.py {{{'|'.join(HANDLERS)}}}", file=sys.stderr)
        return 1
    for stream in (sys.stdin, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    try:
        data = json.loads(sys.stdin.read() or "{}")
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".")
        return HANDLERS[argv[1]](data, root)
    except Exception as exc:  # fail open: a broken guard must not freeze the session
        print(f"guard.py internal error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
