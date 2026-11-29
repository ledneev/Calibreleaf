"""Adapt the existing BenchPress checks to Codex local hook events."""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude" / "hooks"))
import guard as checks

PATCH_HEADERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")
GIT_WITH_DIRECTORY = re.compile(r"""\bgit(?:\.exe)?\s+-C\s+(?:"[^"]*"|'[^']*')""")


def patch_paths(command: str, cwd: Path) -> list[Path]:
    paths = [
        (cwd / line.removeprefix(header)).resolve()
        for line in command.splitlines()
        for header in PATCH_HEADERS
        if line.startswith(header) and line != header
    ]
    if not paths:
        raise ValueError("No file paths found in the patch")
    return paths


def git_root(cwd: Path) -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=cwd,
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return Path(result.stdout.strip()).resolve()


def run(mode: str, event: dict[str, Any]) -> str:
    tool = event["tool_name"]
    tool_input = event["tool_input"]
    command = tool_input["command"]
    cwd = Path(event["cwd"]).resolve()
    if tool == "Bash" and tool_input.get("workdir"):
        cwd = (cwd / tool_input["workdir"]).resolve()
    root = git_root(cwd)
    notes = io.StringIO()
    with contextlib.redirect_stderr(notes):
        if tool == "Bash":
            if mode == "post":
                checks.post_bash(event, root)
            # Classify the Git operation regardless of a quoted target directory.
            elif checks.classify_git(GIT_WITH_DIRECTORY.sub("git -C .", command)):
                print(
                    "Destructive Git requires the owner's approval and operator terminal.",
                    file=sys.stderr,
                )
        elif tool == "apply_patch":
            handler = checks.pre_edit if mode == "pre" else checks.post_edit
            for path in patch_paths(command, cwd):
                relative = checks.relative_path(root, str(path))
                protected = (
                    relative is None
                    or relative.casefold()
                    in {
                        "agents.md",
                        "claude.md",
                        ".mcp.json",
                    }
                    or relative.casefold().startswith((".codex/", ".agents/", ".claude/"))
                )
                if protected:
                    if mode == "pre":
                        print(
                            "Patch touches a protected path or leaves this worktree.",
                            file=sys.stderr,
                        )
                        break
                    continue
                if handler({"tool_input": {"file_path": str(path)}}, root) and mode == "pre":
                    break
        else:
            raise ValueError("Unsupported Codex tool name")
    return notes.getvalue().strip()


def main() -> int:
    mode = sys.argv[1]
    try:
        note = run(mode, json.loads(sys.stdin.buffer.read()))
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        note = f"BenchPress hook could not check the tool input ({type(exc).__name__})."
    if note and mode == "pre":
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": note,
                    }
                }
            )
        )
    elif note:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "additionalContext": note,
                    }
                }
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
