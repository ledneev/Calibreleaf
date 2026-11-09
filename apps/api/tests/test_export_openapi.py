import json
from pathlib import Path

from benchpress_api.export_openapi import main, render_schema
from benchpress_api.main import create_app
from benchpress_api.settings import Settings


def test_export_writes_schema_with_lf_endings(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"

    assert main([str(out)]) == 0

    raw = out.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    assert json.loads(raw) == create_app(Settings(environment="dev")).openapi()


def test_render_is_deterministic() -> None:
    assert render_schema() == render_schema()


def test_export_requires_output_path() -> None:
    assert main([]) == 2
