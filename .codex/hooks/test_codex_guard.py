import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = Path(__file__).with_name("guard.py")


def call(
    command: str, *, mode: str = "pre", cwd: Path = ROOT, tool: str = "apply_patch"
) -> dict[str, object]:
    result = subprocess.run(
        [sys.executable, str(GUARD), mode],
        input=json.dumps({"cwd": str(cwd), "tool_name": tool, "tool_input": {"command": command}}),
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout or "{}")


def declined(result: dict[str, object]) -> None:
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert output["permissionDecision"] == "deny"


@pytest.mark.parametrize("heading", ["Add File", "Update File", "Delete File", "Move to"])
def test_every_patch_header_is_checked(heading: str) -> None:
    declined(
        call(f"*** Begin Patch\n*** Update File: README.md\n*** {heading}: .codex/config.toml")
    )


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "pnpm-lock.yaml",
        "uv.lock",
        "packages/api-client/openapi.json",
        "apps/api/migrations/versions/0001_baseline.py",
        "../outside.txt",
    ],
)
def test_protected_paths_follow_a_regular_file_in_the_patch(path: str) -> None:
    declined(call(f"*** Begin Patch\n*** Update File: README.md\n*** Update File: {path}"))


def test_safe_patches_from_root_and_subdirectory() -> None:
    assert call("*** Add File: example.txt\n+*** Update File: .env") == {}
    assert call("*** Add File: example.txt", cwd=ROOT / "apps" / "web") == {}
    declined(call("*** Add File: ../../.env", cwd=ROOT / "apps" / "web"))


def test_malformed_patch_returns_an_explicit_denial() -> None:
    declined(call("invalid patch"))


def test_destructive_git_is_rejected_even_for_a_clean_checkout(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    declined(call("git clean -fd", cwd=tmp_path, tool="Bash"))
    declined(call('git -C "other checkout" reset --hard HEAD', cwd=tmp_path, tool="Bash"))
    assert call("git clean -nd", cwd=tmp_path, tool="Bash") == {}
    assert call("git status --short", cwd=tmp_path, tool="Bash") == {}


def test_post_hook_reports_encoding_without_claiming_rollback(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "broken.txt").write_bytes(b"\xff")
    result = call("*** Add File: broken.txt", mode="post", cwd=tmp_path)
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert "UTF-8" in output["additionalContext"]
    assert (tmp_path / "broken.txt").exists()
