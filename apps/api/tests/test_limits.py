"""GET /api/limits: the numbers the web app checks before sending (step e1)."""

from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import TypeAdapter, ValidationError

from benchpress_api.run_settings import RunSettings
from benchpress_api.security.passwords import MAX_LENGTH, MIN_LENGTH
from benchpress_api.services import checks
from benchpress_api.settings import Settings
from benchpress_api.validation import (
    COLUMN_NAME_MAX_BYTES,
    COLUMN_NAME_MAX_CHARS,
    DESCRIPTION_MAX_BYTES,
    DESCRIPTION_MAX_CHARS,
    NAME_MAX_BYTES,
    NAME_MAX_CHARS,
    ColumnName,
    Description,
    DisplayName,
)

from world import ClientFactory, World, sign_in

pytestmark = pytest.mark.anyio


async def _limits(client: AsyncClient) -> dict[str, Any]:
    await sign_in(client, "alice@example.com")
    response = await client.get("/api/limits")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private"
    return response.json()


async def test_limits_come_from_settings_and_validators(
    alice: World, client: AsyncClient, settings: Settings
) -> None:
    assert await _limits(client) == {
        "dataset": {
            "max_bytes": settings.dataset_max_bytes,
            "max_rows": settings.dataset_max_rows,
            "max_columns": settings.dataset_max_columns,
            "max_value_chars": settings.dataset_max_value_chars,
        },
        "names": {
            "project_name": {"max_chars": NAME_MAX_CHARS, "max_bytes": NAME_MAX_BYTES},
            "project_description": {
                "max_chars": DESCRIPTION_MAX_CHARS,
                "max_bytes": DESCRIPTION_MAX_BYTES,
            },
            "dataset_name": {"max_chars": NAME_MAX_CHARS, "max_bytes": NAME_MAX_BYTES},
            "column_name": {
                "max_chars": COLUMN_NAME_MAX_CHARS,
                "max_bytes": COLUMN_NAME_MAX_BYTES,
            },
        },
        "password": {"min_length": MIN_LENGTH, "max_length": MAX_LENGTH},
        "run": {
            "max_checks_per_experiment": RunSettings().max_checks_per_experiment,
            "experiment_body_max_bytes": 65_536,
            "check_profile": checks.Profile.from_settings(RunSettings()).model_dump(),
            "schema_keywords": sorted(checks.KEYWORDS),
            "json_answer_max_depth": 64,
            "schema_max_enum_values": 128,
            "max_weight_product": 100_000,
            "max_number_chars": 256,
            "max_abs_exponent": 1_000,
            "max_combining_run": 256,
            "max_output_tokens_cap": RunSettings().max_output_tokens_cap,
            "prompt_text_max_bytes": RunSettings().prompt_text_max_bytes,
            "max_cells_per_experiment": RunSettings().max_cells_per_experiment,
            "max_calls_per_experiment": RunSettings().max_calls_per_experiment,
            "row_authorization_cap": 9,
            "rendered_prompt_max_bytes": RunSettings().rendered_prompt_max_bytes,
            "stored_output_max_bytes": RunSettings().stored_output_max_bytes,
            "org_storage_quota_bytes": RunSettings().org_storage_quota_bytes,
        },
    }


async def test_dataset_limits_follow_settings_overrides(make_client: ClientFactory) -> None:
    client = await make_client(
        dataset_max_bytes=1234, dataset_max_rows=5, dataset_max_columns=6, dataset_max_value_chars=7
    )
    assert (await _limits(client))["dataset"] == {
        "max_bytes": 1234,
        "max_rows": 5,
        "max_columns": 6,
        "max_value_chars": 7,
    }


@pytest.mark.parametrize(
    ("field", "kind"),
    [
        ("project_name", DisplayName),
        ("project_description", Description),
        ("dataset_name", DisplayName),
        ("column_name", ColumnName),
    ],
)
async def test_published_name_limits_are_the_enforced_ones(
    alice: World, client: AsyncClient, field: str, kind: Any
) -> None:
    """Breaking check for drift: the published numbers sit exactly on the validators' edge."""
    limit = (await _limits(client))["names"][field]
    adapter: TypeAdapter[str] = TypeAdapter(kind)
    max_chars, max_bytes = limit["max_chars"], limit["max_bytes"]

    adapter.validate_python("a" * max_chars)
    with pytest.raises(ValidationError):
        adapter.validate_python("a" * (max_chars + 1))
    # U+1D11E is one code point and four UTF-8 bytes: the byte limit binds first.
    four = max_bytes // 4
    assert four <= max_chars
    adapter.validate_python("\U0001d11e" * four)
    with pytest.raises(ValidationError):
        adapter.validate_python("\U0001d11e" * four + "a" * (max_bytes - 4 * four + 1))


async def test_limits_need_a_session(alice: World, client: AsyncClient) -> None:
    response = await client.get("/api/limits")
    assert response.status_code == 401
