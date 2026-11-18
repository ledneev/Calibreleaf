"""Tests for guard.py. Run:  uv run --no-project --with pytest pytest .claude/hooks"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import guard

GUARD = Path(guard.__file__)


# ------------------------------------------------------------------ pure functions


@pytest.mark.parametrize(
    ("rel", "in_main", "blocked"),
    [
        (".env", False, True),
        (".env.local", False, True),
        (".env.example", False, False),
        ("uv.lock", False, True),
        ("pnpm-lock.yaml", False, True),
        ("apps/api/migrations/versions/0002_tenancy_core.py", True, True),
        ("apps/api/migrations/versions/0009_new.py", False, False),
        ("apps/api/src/benchpress_api/errors.py", False, False),
    ],
)
def test_protected_reason(rel: str, in_main: bool, blocked: bool) -> None:
    assert (guard.protected_reason(rel, in_main) is not None) is blocked


def test_generated_dirs_are_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "GENERATED_DIRS", ("packages/api-client/src/generated/",))
    assert guard.protected_reason("packages/api-client/src/generated/x.ts", False)
    assert guard.protected_reason("packages/api-client/orval.config.ts", False) is None


SENTENCE = "Пароль пользователя должен содержать не менее двенадцати символов"


def test_mojibake_detected_for_cp1251_and_cp1252() -> None:
    assert guard.looks_like_mojibake("РџР°СЂРѕР»Рё")
    assert guard.looks_like_mojibake(SENTENCE.encode("utf-8").decode("cp1251", errors="ignore"))
    assert guard.looks_like_mojibake(SENTENCE.encode("utf-8").decode("cp1252", errors="ignore"))
    assert guard.looks_like_mojibake("broken � char")


def test_clean_text_is_not_flagged() -> None:
    assert not guard.looks_like_mojibake(SENTENCE)
    assert not guard.looks_like_mojibake("plain ascii text, café, naïve")
    assert not guard.looks_like_mojibake("Рёбра и Сёмга")  # a couple of legitimate words


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git checkout -- apps/api/x.py", "worktree"),
        ("git checkout .", "worktree"),
        ("git checkout -f main", "worktree"),
        ("git checkout feat/x", None),
        ("git restore apps/api/x.py", "worktree"),
        ("git restore --staged apps/api/x.py", None),
        ("git restore --staged --worktree x.py", "worktree"),
        ("git reset --hard HEAD~1", "worktree"),
        ("git reset --soft HEAD~1", None),
        ("git clean -fd", "untracked"),
        ("git clean -n", None),
        ("git stash drop", "stash"),
        ("git stash", None),
        ("git status && git checkout -- a.py", "worktree"),
        ("git -C repo checkout -- a.py", "worktree"),
        ("git commit -m 'checkout . later'", None),
        # forms the first version missed
        ("git checkout HEAD -- a.py", "worktree"),
        ("git checkout main -- a.py", "worktree"),
        ("git switch -f main", "worktree"),
        ("git switch --discard-changes main", "worktree"),
        ("git switch main", None),
        ("git reset --merge", "worktree"),
        ("git clean -d -f", "untracked"),
        ("git clean -xfd", "untracked"),
        ("git checkout main && ls .", None),
        ("git checkout -- a.py; git status", "worktree"),
        # commit messages are data, not commands
        ('git commit -qm "a `git checkout -- <file>` discarded changes"', None),
        ("git commit -q -F - <<'EOF'\nnever git reset --hard\nEOF", None),
        ("cat > notes.md <<'EOF'\ngit checkout -- x\nEOF", None),
        ("git commit -am 'never git reset --hard'", None),
        ("sed -i 's/git clean -fd/x/' notes.md", None),
        ("git checkout -- 'file with spaces.py'", "worktree"),
        # ...but text a shell runs is a command
        ("bash <<'EOF'\ngit checkout -- x\nEOF", "worktree"),
        ("bash -c 'git checkout -- x'", "worktree"),
        ('pwsh -Command "git reset --hard"', "worktree"),
        ("git commit -m msg && git checkout -- a.py", "worktree"),
    ],
)
def test_classify_git(command: str, expected: str | None) -> None:
    assert guard.classify_git(command) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("pnpm add zod", True),
        ("pnpm install", True),
        ("pnpm --filter web add react-router", True),
        ("pnpm remove zod", True),
        ("pnpm --filter web test", False),
        ("pnpm turbo run build", False),
    ],
)
def test_pnpm_detection(command: str, expected: bool) -> None:
    assert guard.is_pnpm_dependency_command(command) is expected


# ------------------------------------------------------------------ end to end


def run_hook(
    mode: str, payload: dict, root: Path, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    # Tests may run inside a maintenance session; the variable must come only from extra_env.
    env = {k: v for k, v in os.environ.items() if k != guard.MAINTENANCE_ENV}
    env.update({"CLAUDE_PROJECT_DIR": str(root), **(extra_env or {})})
    return subprocess.run(
        [sys.executable, str(GUARD), mode],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    migrations = tmp_path / "apps/api/migrations/versions"
    migrations.mkdir(parents=True)
    (migrations / "0001_base.py").write_text("# base\n", encoding="utf-8")
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - apps/*\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_pre_edit_blocks_committed_migration_and_allows_new_one(repo: Path) -> None:
    old = str(repo / "apps/api/migrations/versions/0001_base.py")
    new = str(repo / "apps/api/migrations/versions/0002_new.py")
    assert run_hook("pre-edit", {"tool_input": {"file_path": old}}, repo).returncode == 2
    assert run_hook("pre-edit", {"tool_input": {"file_path": new}}, repo).returncode == 0


def test_pre_bash_blocks_destructive_git_only_when_dirty(repo: Path) -> None:
    payload = {"tool_input": {"command": "git checkout -- a.py"}}
    assert run_hook("pre-bash", payload, repo).returncode == 0  # clean tree
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    result = run_hook("pre-bash", payload, repo)
    assert result.returncode == 2
    assert "worktree" in result.stderr or "stash" in result.stderr


def test_pre_bash_blocks_git_clean_only_with_untracked_files(repo: Path) -> None:
    payload = {"tool_input": {"command": "git clean -fd"}}
    assert run_hook("pre-bash", payload, repo).returncode == 0  # nothing to delete
    (repo / "new_work.py").write_text("y = 1\n", encoding="utf-8")
    result = run_hook("pre-bash", payload, repo)
    assert result.returncode == 2
    assert "untracked" in result.stderr


def test_post_edit_flags_mojibake_and_invalid_utf8(repo: Path) -> None:
    good = repo / "good.md"
    good.write_text("Пароли и сессии\n", encoding="utf-8")
    bad = repo / "bad.md"
    bad.write_text("РџР°СЂРѕР»Рё Рё СЃРµСЃСЃРёРё\n", encoding="utf-8")
    raw = repo / "raw.md"
    raw.write_bytes("Пароли".encode("cp1251"))
    assert run_hook("post-edit", {"tool_input": {"file_path": str(good)}}, repo).returncode == 0
    assert run_hook("post-edit", {"tool_input": {"file_path": str(bad)}}, repo).returncode == 2
    assert run_hook("post-edit", {"tool_input": {"file_path": str(raw)}}, repo).returncode == 2


def test_post_edit_skips_mojibake_check_for_sample_files(repo: Path) -> None:
    hooks = repo / ".claude/hooks"
    hooks.mkdir(parents=True)
    sample = hooks / "guard.py"
    sample.write_text("# 'РџР°СЂРѕР»Рё' is what the pattern looks for\n", encoding="utf-8")
    other = repo / "notes.py"
    other.write_text("# 'РџР°СЂРѕР»Рё'\n", encoding="utf-8")
    assert run_hook("post-edit", {"tool_input": {"file_path": str(sample)}}, repo).returncode == 0
    assert run_hook("post-edit", {"tool_input": {"file_path": str(other)}}, repo).returncode == 2
    sample.write_bytes("Пароли".encode("cp1251"))  # invalid UTF-8 is still reported
    assert run_hook("post-edit", {"tool_input": {"file_path": str(sample)}}, repo).returncode == 2


@pytest.fixture()
def worktree(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A second worktree of `repo`, outside it, as `git worktree add` makes for a PR."""
    path = tmp_path_factory.mktemp("wt") / "second"
    git(repo, "worktree", "add", "-q", "-b", "side", str(path))
    return path


def test_post_edit_skips_sample_files_in_another_worktree(repo: Path, worktree: Path) -> None:
    # The session (CLAUDE_PROJECT_DIR) is `repo`; the edited file is in the other worktree.
    hooks = worktree / ".claude/hooks"
    hooks.mkdir(parents=True)
    sample = hooks / "guard.py"
    sample.write_text("# 'РџР°СЂРѕР»Рё' is what the pattern looks for\n", encoding="utf-8")
    other = worktree / "notes.py"
    other.write_text("# 'РџР°СЂРѕР»Рё'\n", encoding="utf-8")
    assert run_hook("post-edit", {"tool_input": {"file_path": str(sample)}}, repo).returncode == 0
    assert run_hook("post-edit", {"tool_input": {"file_path": str(other)}}, repo).returncode == 2


def test_pre_edit_protects_files_in_another_worktree(repo: Path, worktree: Path) -> None:
    env = str(worktree / ".env")
    migration = str(worktree / "apps/api/migrations/versions/0001_base.py")
    assert run_hook("pre-edit", {"tool_input": {"file_path": env}}, repo).returncode == 2
    assert run_hook("pre-edit", {"tool_input": {"file_path": migration}}, repo).returncode == 2
    free = str(worktree / "a.py")
    assert run_hook("pre-edit", {"tool_input": {"file_path": free}}, repo).returncode == 0


def test_a_planted_git_file_does_not_move_the_root(repo: Path) -> None:
    # Only git's own worktree list counts: a `.git` file written next to a migration must not
    # turn apps/api into a "root" where the migration path no longer matches.
    (repo / "apps/api/.git").write_text("gitdir: /nowhere\n", encoding="utf-8")
    migration = str(repo / "apps/api/migrations/versions/0001_base.py")
    assert run_hook("pre-edit", {"tool_input": {"file_path": migration}}, repo).returncode == 2


def test_file_outside_every_worktree_keeps_the_old_behaviour(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outside = tmp_path_factory.mktemp("elsewhere") / ".env"
    assert run_hook("pre-edit", {"tool_input": {"file_path": str(outside)}}, repo).returncode == 0


def test_post_bash_reports_workspace_change_after_pnpm(repo: Path) -> None:
    payload = {"tool_input": {"command": "pnpm add orval"}}
    assert run_hook("post-bash", payload, repo).returncode == 0
    (repo / "pnpm-workspace.yaml").write_text(
        "packages:\n  - apps/*\nminimumReleaseAgeExclude:\n  - orval\n", encoding="utf-8"
    )
    result = run_hook("post-bash", payload, repo)
    assert result.returncode == 2
    assert "minimumReleaseAgeExclude" in result.stderr
    # an unrelated command does not trigger the check
    other = {"tool_input": {"command": "pnpm --filter web test"}}
    assert run_hook("post-bash", other, repo).returncode == 0


def test_bad_input_fails_open() -> None:
    result = subprocess.run(
        [sys.executable, str(GUARD), "pre-edit"],
        input="not json",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1


# ------------------------------------------------------------------ hook config (L1)

HOOKS_DIR = GUARD.parent
REPO = HOOKS_DIR.parents[1]


def test_hook_config_list_matches_real_files() -> None:
    assert guard.HOOK_CONFIG_DIRS == (".claude/hooks/",)
    assert (REPO / ".claude/hooks/guard.py").is_file()
    assert guard.HOOK_CONFIG_FILES == (".claude/settings.json", ".claude/settings.local.json")
    assert (REPO / ".claude/settings.json").is_file()
    # settings.local.json is per developer and gitignored, so it may be absent here.
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".claude/settings.local.json" in ignored


def test_hook_config_list_documents_its_extension_in_pr_2() -> None:
    source = GUARD.read_text(encoding="utf-8")
    note = "# To be extended with .mcp.json and .claude/agents/ui-reviewer.md in PR 2."
    assert note in source
    assert "extended with `.mcp.json` and `.claude/agents/ui-reviewer.md` in PR 2" in (
        REPO / "docs/browser-mcp.md"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("rel", "blocked"),
    [
        (".claude/hooks/guard.py", True),
        (".claude/hooks/test_guard.py", True),
        (".claude/hooks/new_mode.py", True),  # a new file in the directory too
        (".claude/hooks/testdata/playwright-mcp-0.0.85-tools.json", True),
        (".claude/settings.json", True),
        (".claude/settings.local.json", True),
        (".Claude/Settings.json", True),  # case-insensitive file systems
        (".CLAUDE/HOOKS/guard.py", True),
        (".claude/agents/plan-reviewer.md", False),
        (".claude/reports/x.md", False),
        (".claude/hooks", False),  # the directory entry itself is not a file edit
        ("apps/web/.claude/settings.json", False),
        ("docs/browser-mcp.md", False),
    ],
)
def test_hook_config_reason(rel: str, blocked: bool) -> None:
    assert (guard.hook_config_reason(rel, maintenance=False) is not None) is blocked
    assert guard.hook_config_reason(rel, maintenance=True) is None


@pytest.mark.parametrize("target", [".claude/hooks/guard.py", ".claude/settings.json"])
def test_pre_edit_blocks_hook_config_without_maintenance(repo: Path, target: str) -> None:
    payload = {"tool_input": {"file_path": str(repo / target)}}
    result = run_hook("pre-edit", payload, repo)
    assert result.returncode == 2
    assert guard.MAINTENANCE_ENV in result.stderr


@pytest.mark.parametrize(
    ("value", "allowed"), [("1", True), ("0", False), ("true", False), ("", False)]
)
def test_maintenance_variable_must_be_exactly_1(repo: Path, value: str, allowed: bool) -> None:
    payload = {"tool_input": {"file_path": str(repo / ".claude/settings.json")}}
    result = run_hook("pre-edit", payload, repo, {guard.MAINTENANCE_ENV: value})
    assert (result.returncode == 0) is allowed


def test_maintenance_does_not_lift_other_protections(repo: Path) -> None:
    payload = {"tool_input": {"file_path": str(repo / ".env")}}
    result = run_hook("pre-edit", payload, repo, {guard.MAINTENANCE_ENV: "1"})
    assert result.returncode == 2


def test_planted_worktrees_do_not_lift_protection(repo: Path) -> None:
    # Two files under .git/worktrees (writable with Write) make git list fake worktrees at
    # .claude and at the migrations directory; protection must stay.
    for name, target in (("x", ".claude"), ("y", "apps/api/migrations")):
        admin = repo / ".git/worktrees" / name
        admin.mkdir(parents=True)
        (admin / "gitdir").write_text(f"{(repo / target / '.git').as_posix()}\n", encoding="utf-8")
    settings = {"tool_input": {"file_path": str(repo / ".claude/settings.json")}}
    migration = {
        "tool_input": {"file_path": str(repo / "apps/api/migrations/versions/0001_base.py")}
    }
    assert run_hook("pre-edit", settings, repo).returncode == 2
    assert run_hook("pre-edit", migration, repo).returncode == 2


def test_planted_worktree_does_not_exempt_a_file_from_the_mojibake_check(repo: Path) -> None:
    admin = repo / ".git/worktrees/z"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{(repo / 'apps/x/.git').as_posix()}\n", encoding="utf-8")
    fake = repo / "apps/x/.claude/hooks/guard.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("# 'РџР°СЂРѕР»Рё'\n", encoding="utf-8")
    assert run_hook("post-edit", {"tool_input": {"file_path": str(fake)}}, repo).returncode == 2
