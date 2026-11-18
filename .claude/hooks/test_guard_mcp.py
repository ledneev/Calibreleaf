"""Tests for guard.py pre-mcp. Run:  uv run --no-project --with pytest pytest .claude/hooks"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

import pytest

import guard

GUARD = Path(guard.__file__)
HOOKS = GUARD.parent
SNAPSHOT = HOOKS / "testdata" / f"playwright-mcp-{guard.PLAYWRIGHT_MCP_VERSION}-tools.json"
P = guard.MCP_TOOL_PREFIX


def load_snapshot() -> dict[str, set[str]]:
    data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert data["package"] == f"@playwright/mcp@{guard.PLAYWRIGHT_MCP_VERSION}"
    return {t["name"]: set(t["inputSchema"].get("properties", {})) for t in data["tools"]}


def blocked(tool: object, tool_input: object) -> bool:
    return guard.mcp_block_reason(tool, tool_input) is not None


# ------------------------------------------------------------------ tool table vs snapshot


def test_table_matches_the_pinned_snapshot() -> None:
    snapshot = load_snapshot()
    assert set(guard.MCP_TOOL_PARAMS) == set(snapshot)
    for tool, params in snapshot.items():
        assert guard.MCP_TOOL_PARAMS[tool] == params, tool


# Parameters whose name or description mentions a file, path, URL or directory but which are
# not one: a new parameter that matches the heuristic fails this test until someone classifies it.
NOT_PATH_OR_URL = {
    ("browser_drop", "data"),  # MIME map, the tool is denied anyway
    ("browser_network_requests", "filter"),  # URL regexp for filtering the list
    ("browser_take_screenshot", "type"),  # image format, "inferred from the filename extension"
}


def test_every_path_or_url_like_parameter_is_classified() -> None:
    data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    for tool in data["tools"]:
        for name, schema in tool["inputSchema"].get("properties", {}).items():
            text = f"{name} {schema.get('description', '')}".lower()
            if not any(word in text for word in ("file", "path", "url", "uri", "dir")):
                continue
            classified = name in guard.MCP_PATH_PARAMS | guard.MCP_URL_PARAMS
            assert classified or (tool["name"], name) in NOT_PATH_OR_URL, (tool["name"], name)


def load_settings() -> dict[str, object]:
    return cast(
        "dict[str, object]", json.loads((HOOKS.parent / "settings.json").read_text("utf-8"))
    )


def settings_deny() -> list[str]:
    permissions = cast("dict[str, list[str]]", load_settings()["permissions"])
    return permissions["deny"]


# Secret env files, at the project root and in any nested directory. `//` anchors at the
# filesystem root: the only form that also covers other worktrees. .env.example stays readable.
# Verified on Claude Code 2.1.327 (docs/browser-mcp.md): Read and `cat` through Bash blocked.
ENV_DENY_RULES = {
    "Read(//**/.env)",
    "Read(//**/.env.local)",
    "Read(//**/.env.*.local)",
    "Read(//**/.env.production*)",
}


def test_settings_deny_the_same_mcp_tools_as_the_hook() -> None:
    # Second layer: a deny rule blocks the call even if the hook is not run or allows it.
    mcp = {rule for rule in settings_deny() if rule.startswith("mcp__")}
    assert mcp == {P + tool for tool in guard.MCP_DENIED_TOOLS}


def test_settings_deny_secret_env_files_only() -> None:
    reads = {rule for rule in settings_deny() if rule.startswith("Read(")}
    assert reads == ENV_DENY_RULES
    assert len(settings_deny()) == len(set(settings_deny())), "duplicate deny rule"


def test_denied_tools_are_exactly_the_agreed_set() -> None:
    # The same list is in the permissions of .claude/settings.json; change both together.
    assert {
        "browser_run_code_unsafe",
        "browser_evaluate",
        "browser_file_upload",
        "browser_drop",
        "browser_tabs",
        "browser_network_request",
    } == guard.MCP_DENIED_TOOLS


# browser_network_requests stays allowed. Every parameter of the 0.0.85 schema is classified;
# the handler prints only `[METHOD] url => [status] text` per request (renderRequestLine),
# never headers, cookies or bodies. A new parameter fails test_table_matches_the_pinned_snapshot.
NETWORK_LIST_PARAMS = {
    "static": True,  # include static resources in the list
    "filter": "/api/.*",  # URL regexp
    "all": True,  # since the session start, not the last navigation
}


def test_network_list_parameters_are_all_classified() -> None:
    assert load_snapshot()["browser_network_requests"] == {*NETWORK_LIST_PARAMS, "filename"}


@pytest.mark.parametrize(("param", "value"), sorted(NETWORK_LIST_PARAMS.items()))
def test_network_list_parameter_is_allowed(param: str, value: object) -> None:
    assert not blocked(P + "browser_network_requests", {param: value})


def test_network_list_filename_is_blocked() -> None:
    assert blocked(P + "browser_network_requests", {"filename": "net.log"})


@pytest.mark.parametrize(
    "tool_input",
    [
        {"index": 1},  # full details: request and response headers
        {"index": 1, "part": "request-headers"},
        {"index": 1, "part": "response-headers"},
        {"index": 1, "part": "request-body"},
        {"index": 1, "part": "response-body"},
    ],
)
def test_network_request_details_are_denied(tool_input: dict[str, object]) -> None:
    reason = guard.mcp_block_reason(P + "browser_network_request", tool_input)
    assert reason == "browser_network_request is denied in this project"


# ------------------------------------------------------------------ decisions


@pytest.mark.parametrize("tool", sorted(guard.MCP_DENIED_TOOLS))
@pytest.mark.parametrize("tool_input", [{}, {"element": "x", "target": "e1"}])
def test_denied_tools_are_blocked_whatever_the_input(
    tool: str, tool_input: dict[str, object]
) -> None:
    assert blocked(P + tool, tool_input)


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "expected_blocked"),
    [
        # allowed: known tool, known parameters, no path or URL
        (P + "browser_click", {"element": "Save", "target": "e4"}, False),
        (P + "browser_close", {}, False),
        (P + "browser_snapshot", {}, False),
        (P + "browser_snapshot", {"depth": 3, "boxes": True}, False),
        (P + "browser_take_screenshot", {"type": "png", "fullPage": True}, False),
        (P + "browser_resize", {"width": 375, "height": 812}, False),
        (P + "browser_emulate_media", {"colorScheme": "dark"}, False),
        (P + "browser_press_key", {"key": "Escape"}, False),
        # not this server, or not a string
        ("mcp__other__browser_click", {}, True),
        ("mcp__playwright_evil__browser_click", {}, True),
        ("browser_click", {}, True),
        (None, {}, True),
        (42, {}, True),
        # unknown tool (e.g. added by a newer version)
        (P + "browser_install", {}, True),
        (P + "", {}, True),
        # unknown parameter, also when the value is harmless
        (P + "browser_click", {"element": "x", "outputPath": "a"}, True),
        (P + "browser_close", {"x": None}, True),
        # the input is not an object
        (P + "browser_close", None, True),
        (P + "browser_close", [], True),
        (P + "browser_close", "x", True),
    ],
)
def test_mcp_decisions(tool_name: object, tool_input: object, expected_blocked: bool) -> None:
    assert blocked(tool_name, tool_input) is expected_blocked


# ------------------------------------------------------------------ server name (M1)

# Names a Playwright server gets when it is not registered as "playwright".
OTHER_PLAYWRIGHT_SERVERS = [
    "mcp__plugin_playwright_playwright__browser_navigate",  # marketplace plugin
    "mcp__playwright-mcp__browser_evaluate",  # claude mcp add playwright-mcp
    "mcp__Playwright__browser_click",
    "mcp__my_playwright__browser_take_screenshot",
    "mcp__playwright_evil__browser_click",
]


def matcher_matches(tool_name: str) -> bool:
    # Claude Code may anchor the matcher or search with it; both must agree.
    pattern = re.compile(guard.MCP_HOOK_MATCHER)
    return bool(pattern.fullmatch(tool_name)) and bool(pattern.search(tool_name))


@pytest.mark.parametrize("tool_name", [P + "browser_navigate", *OTHER_PLAYWRIGHT_SERVERS])
def test_matcher_sends_every_playwright_server_to_the_hook(tool_name: str) -> None:
    assert matcher_matches(tool_name)


@pytest.mark.parametrize("tool_name", OTHER_PLAYWRIGHT_SERVERS)
def test_other_playwright_server_is_blocked_with_a_hint(tool_name: str) -> None:
    reason = guard.mcp_block_reason(tool_name, {})
    assert reason and "register the Playwright MCP server as 'playwright'" in reason


def test_server_name_is_parsed_from_the_tool_name() -> None:
    reason = guard.mcp_block_reason("mcp__plugin_playwright_playwright__browser_click", {})
    assert reason and "MCP server 'plugin_playwright_playwright'" in reason


# ------------------------------------------------------------------ path parameters


def path_tools() -> list[tuple[str, str]]:
    """(tool, path parameter) for every allowed tool of the snapshot that has one."""
    return sorted(
        (tool, param)
        for tool, params in load_snapshot().items()
        if tool not in guard.MCP_DENIED_TOOLS
        for param in params & guard.MCP_PATH_PARAMS
    )


def test_path_tools_are_the_expected_ones() -> None:
    # Guards the parametrization below against an empty list.
    assert path_tools() == [
        ("browser_console_messages", "filename"),
        ("browser_find", "filename"),
        ("browser_network_requests", "filename"),
        ("browser_snapshot", "filename"),
        ("browser_take_screenshot", "filename"),
    ]


@pytest.mark.parametrize(("tool", "param"), path_tools())
@pytest.mark.parametrize(
    "value",
    [
        "shot.png",
        ".claude/reports/screens/shot.png",  # even inside the output dir
        "D:/repo/.env",
        "..\\..\\guard.py",
        "",
        None,
        ["a.png"],
    ],
)
def test_path_parameter_present_is_blocked(tool: str, param: str, value: object) -> None:
    reason = guard.mcp_block_reason(P + tool, {param: value})
    assert reason is not None and "path parameter" in reason


@pytest.mark.parametrize(("tool", "param"), path_tools())
def test_path_parameter_absent_is_allowed(tool: str, param: str) -> None:
    assert not blocked(P + tool, {})


# ------------------------------------------------------------------ URL parameters

BS, NL, TAB = chr(92), chr(10), chr(9)  # built, not typed: tool input mangles such escapes
ORIGIN = "http://localhost:5173"

ALLOWED_URLS = [
    ORIGIN,
    ORIGIN + "/",
    ORIGIN + "/orgs/acme/members?tab=invitations",
    ORIGIN + "/invite#token=abc_DEF-123",
    ORIGIN + "?x=1",
    ORIGIN + "#top",
]
# Blocked by both layers unless the comment names one.
BLOCKED_URLS = [
    "https://localhost:5173/",
    "HTTP://localhost:5173/",  # regex only; stricter than browsers on purpose
    "http://LOCALHOST:5173/",
    "http://localhost/",
    "http://localhost:80/",
    "http://localhost:5174/",
    "http://localhost:05173/",
    "http://localhost:+5173/",
    "http://localhost:0/",
    "http://localhost:99999/",
    "http://localhost:/",
    "http://127.0.0.1:5173/",
    "http://[::1]:5173/",
    "http://localhost.:5173/",
    "http://localhost.evil.com:5173/",
    "http://localhost:5173.evil.com/",
    "http://localhost:5173@evil.com/",
    "http://evil.com@localhost:5173/",
    "http://user:pw@localhost:5173/",
    ORIGIN + BS + "@evil.com/",
    ORIGIN + "/" + BS + "evil.com",  # regex only: a browser reads it as //evil.com on the same host
    ORIGIN + "/ a",  # regex only
    ORIGIN + "/" + NL,  # regex only
    ORIGIN + "/a" + TAB + "b",  # regex only
    ORIGIN + "/путь",  # regex only
    "http://lоcalhost:5173/",  # Cyrillic o
    "http://%6cocalhost:5173/",
    "http:/localhost:5173/",
    "http:localhost:5173/",
    "//localhost:5173/",
    "localhost:5173",
    " " + ORIGIN,  # regex only: urlsplit strips leading whitespace
    "http://127.1:5173/",
    "http://0x7f.0.0.1:5173/",
    "file:///C:/repo/.env",
    "data:text/html,<script>alert(1)</script>",
    "javascript:alert(1)",
    "about:blank",
    "view-source:" + ORIGIN + "/",
    "",
]
# Rows where the regex alone decides; every other blocked row is also blocked by the parser.
REGEX_ONLY = {
    "HTTP://localhost:5173/",
    ORIGIN + "/" + BS + "evil.com",
    ORIGIN + "/ a",
    ORIGIN + "/" + NL,
    ORIGIN + "/a" + TAB + "b",
    ORIGIN + "/путь",
    " " + ORIGIN,
}


@pytest.mark.parametrize("url", ALLOWED_URLS)
def test_allowed_urls_pass_both_layers(url: str) -> None:
    assert guard.url_matches_allowed_origin(url)
    assert guard.url_parts_are_local(url)
    assert not blocked(P + "browser_navigate", {"url": url})


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_blocked_urls_fail_the_regex(url: str) -> None:
    assert not guard.url_matches_allowed_origin(url)
    assert blocked(P + "browser_navigate", {"url": url})


@pytest.mark.parametrize("url", [u for u in BLOCKED_URLS if u not in REGEX_ONLY])
def test_blocked_urls_fail_the_parser_too(url: str) -> None:
    assert not guard.url_parts_are_local(url)


@pytest.mark.parametrize("value", [None, 5173, ["http://localhost:5173"], {"href": ORIGIN}])
def test_non_string_url_is_blocked(value: object) -> None:
    assert blocked(P + "browser_navigate", {"url": value})


def test_navigate_without_url_is_allowed() -> None:
    # Nothing to navigate to; the server rejects the call itself.
    assert not blocked(P + "browser_navigate", {})


def test_allowed_origin_matches_the_plan() -> None:
    assert guard.MCP_ALLOWED_ORIGIN == "http://localhost:5173"


def test_dev_server_never_moves_off_the_allowed_port() -> None:
    # Without --strictPort a second Vite (another worktree) silently takes 5174, and the
    # allowed origin then serves whichever process holds 5173.
    package = json.loads((HOOKS.parents[1] / "apps" / "web" / "package.json").read_text("utf-8"))
    args = cast("str", package["scripts"]["dev"]).split()
    port = str(urlsplit(guard.MCP_ALLOWED_ORIGIN).port)
    assert args[0] == "vite"
    assert "--strictPort" in args
    assert args[args.index("--port") + 1] == port


# ------------------------------------------------------------------ wiring in settings.json


def test_settings_run_pre_mcp_for_every_playwright_tool_and_block_on_failure() -> None:
    settings = json.loads((HOOKS.parent / "settings.json").read_text(encoding="utf-8"))
    entries = [e for e in settings["hooks"]["PreToolUse"] if e["matcher"] == guard.MCP_HOOK_MATCHER]
    assert len(entries) == 1
    (hook,) = entries[0]["hooks"]
    assert hook["type"] == "command"
    assert hook["command"].endswith('/.claude/hooks/guard.py" pre-mcp || exit 2')
    # Two independent protections. Without them a hook that crashes with exit 1 lets the call
    # run. With onFailure "block", exit 1, exit 3, an import error, a timeout and a missing uv
    # all blocked on Claude Code 2.1.327; `|| exit 2` blocks the same crashes on its own, but
    # not a timeout (see docs/browser-mcp.md).
    assert hook["onFailure"] == "block"
    assert isinstance(hook["timeout"], int) and 0 < hook["timeout"] <= 60


def pre_mcp_hook_command() -> str:
    settings = json.loads((HOOKS.parent / "settings.json").read_text(encoding="utf-8"))
    (entry,) = [e for e in settings["hooks"]["PreToolUse"] if "pre-mcp" in json.dumps(e)]
    (hook,) = entry["hooks"]
    return cast("str", hook["command"])


@pytest.mark.parametrize(
    "body",
    [
        'raise RuntimeError("escaped main")\n',  # exit 1
        "import sys\nsys.exit(3)\n",
        "import no_such_module_xyz\n",  # failure before main(): exit 1
    ],
)
def test_hook_command_turns_a_crash_into_a_block(tmp_path: Path, body: str) -> None:
    # The real command from settings.json, run by the same kind of shell Claude Code uses
    # (bash; Git Bash on Windows), against a guard.py that crashes.
    bash = shutil.which("bash")
    assert bash, "bash is required: Claude Code runs hook commands with it"
    fake = tmp_path / ".claude" / "hooks" / "guard.py"
    fake.parent.mkdir(parents=True)
    fake.write_text(body, encoding="utf-8")
    result = subprocess.run(
        [bash, "-c", pre_mcp_hook_command()],
        input=payload("browser_snapshot", {}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "CLAUDE_PROJECT_DIR": tmp_path.as_posix()},
        check=False,
    )
    assert result.returncode == 2, result.stderr


# ------------------------------------------------------------------ end to end (fail closed)


def run_hook(argv: list[str], stdin: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GUARD), *argv],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def payload(tool: str, tool_input: object) -> str:
    return json.dumps(
        {"hook_event_name": "PreToolUse", "tool_name": P + tool, "tool_input": tool_input}
    )


def test_end_to_end_allows_and_blocks() -> None:
    allowed = run_hook(["pre-mcp"], payload("browser_snapshot", {}))
    assert (allowed.returncode, allowed.stderr) == (0, "")
    denied = run_hook(["pre-mcp"], payload("browser_evaluate", {"function": "() => 1"}))
    assert denied.returncode == 2
    assert "BLOCKED" in denied.stderr and "browser_evaluate" in denied.stderr


def test_block_message_names_a_document_that_exists() -> None:
    denied = run_hook(["pre-mcp"], payload("browser_evaluate", {"function": "() => 1"}))
    named = re.search(r"\(see ([^)\s]+)\)", denied.stderr)
    assert named, denied.stderr
    assert named.group(1) == guard.MCP_DOC
    assert (HOOKS.parents[1] / named.group(1)).is_file()


@pytest.mark.parametrize(
    ("argv", "stdin"),
    [
        (["pre-mcp"], "not json"),
        (["pre-mcp"], ""),  # empty input: no tool name
        (["pre-mcp"], "[]"),  # JSON, but not an object
        (["pre-mcp"], '"text"'),
        (["pre-mcp"], '{"tool_name": "mcp__playwright__browser_close"}'),  # no tool_input
        (["pre-mcp", "extra"], payload("browser_snapshot", {})),  # bad argv
    ],
)
def test_bad_input_fails_closed(argv: list[str], stdin: str) -> None:
    result = run_hook(argv, stdin)
    assert result.returncode == 2, result.stderr


@pytest.mark.parametrize("stdin", ["[]", '"text"', "1", "null"])
def test_non_object_input_is_named(stdin: str) -> None:
    # Without the explicit check the call is still blocked (data.get raises AttributeError),
    # but the reason is lost; the reviewer must see why the hook refused.
    result = run_hook(["pre-mcp"], stdin)
    assert result.returncode == 2
    assert "TypeError" in result.stderr and "not a JSON object" in result.stderr


# ------------------------------------------------------------------ .mcp.json


def test_mcp_json_registers_the_pinned_server_the_hook_expects() -> None:
    config = json.loads((HOOKS.parents[1] / ".mcp.json").read_text(encoding="utf-8"))
    assert set(config["mcpServers"]) == {guard.MCP_SERVER_NAME}
    server = config["mcpServers"][guard.MCP_SERVER_NAME]
    args = cast("list[str]", server["args"])
    assert f"@playwright/mcp@{guard.PLAYWRIGHT_MCP_VERSION}" in args
    assert f"--allowed-origins={guard.MCP_ALLOWED_ORIGIN}" in args
    assert "--isolated" in args
