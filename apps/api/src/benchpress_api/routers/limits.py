"""Limits the web app checks before sending a form (step e1 of the stage 1 plan).

Every value comes from `Settings` or the constants the validators use, so the form and the
server cannot drift apart. The server still checks everything: these numbers are a hint.
"""

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from benchpress_api import validation
from benchpress_api.auth import CurrentSessionDep, RunSettingsDep, SettingsDep
from benchpress_api.security import passwords
from benchpress_api.services import checks
from benchpress_api.services.budget import ROW_CAP

router = APIRouter(prefix="/api/limits", tags=["limits"])

_CHARS = (
    "Unicode code points (not UTF-16 units, not graphemes), counted after surrounding "
    "whitespace is stripped, both before and after NFC normalization: a client that sends "
    "the NFC-normalized, trimmed value only needs to count it once."
)
_BYTES = "UTF-8 bytes of the NFC-normalized, trimmed value."


class TextLimit(BaseModel):
    max_chars: int = Field(description=f"Maximum length in {_CHARS}")
    max_bytes: int = Field(description=f"Maximum size in {_BYTES}")


class NameLimits(BaseModel):
    project_name: TextLimit
    project_description: TextLimit
    dataset_name: TextLimit
    column_name: TextLimit = Field(
        description="A key of a dataset item. Normalized to NFC first, then trimmed."
    )


class DatasetLimits(BaseModel):
    max_bytes: int = Field(
        description="Maximum size of the upload request body in bytes: the UTF-8 JSON "
        "text of {name, items} as sent, not the size of the source file."
    )
    max_rows: int = Field(description="Maximum number of items.")
    max_columns: int = Field(description="Maximum number of distinct column names.")
    max_value_chars: int = Field(
        description="Maximum length of a string value in Unicode code points, as sent "
        "(values are not normalized or trimmed)."
    )


class PasswordPolicy(BaseModel):
    min_length: int = Field(
        description="Minimum length of a new password in Unicode code points, as typed "
        "(not normalized, not trimmed). Common passwords are refused by the server only."
    )
    max_length: int = Field(description="Maximum length in Unicode code points, as typed.")


def password_policy() -> PasswordPolicy:
    return PasswordPolicy(min_length=passwords.MIN_LENGTH, max_length=passwords.MAX_LENGTH)


class RunLimits(BaseModel):
    max_checks_per_experiment: int
    experiment_body_max_bytes: int
    check_profile: checks.Profile
    schema_keywords: list[str]
    json_answer_max_depth: int
    schema_max_enum_values: int
    max_weight_product: int
    max_number_chars: int
    max_abs_exponent: int
    max_combining_run: int
    max_cells_per_experiment: int
    max_calls_per_experiment: int
    row_authorization_cap: int
    rendered_prompt_max_bytes: int
    stored_output_max_bytes: int
    org_storage_quota_bytes: int
    max_output_tokens_cap: int = Field(
        description="Highest max_output_tokens of an experiment; a model's own limit "
        "(GET /api/models) can be lower."
    )
    prompt_text_max_bytes: int = Field(
        description="Maximum size of a prompt's system text and of its user template, "
        "each, in UTF-8 bytes as sent (not normalized, not trimmed)."
    )


class LimitsOut(BaseModel):
    dataset: DatasetLimits
    names: NameLimits
    password: PasswordPolicy = Field(description="Policy for a new password.")
    run: RunLimits


@router.get("")
async def get_limits(
    _current: CurrentSessionDep,
    settings: SettingsDep,
    run_settings: RunSettingsDep,
    response: Response,
) -> LimitsOut:
    """For signed-in users only (decision e-R4, docs/journal/2026-11-16-step-e-decisions.md)."""
    response.headers["Cache-Control"] = "private"
    name = TextLimit(max_chars=validation.NAME_MAX_CHARS, max_bytes=validation.NAME_MAX_BYTES)
    return LimitsOut(
        dataset=DatasetLimits(
            max_bytes=settings.dataset_max_bytes,
            max_rows=settings.dataset_max_rows,
            max_columns=settings.dataset_max_columns,
            max_value_chars=settings.dataset_max_value_chars,
        ),
        names=NameLimits(
            project_name=name,
            project_description=TextLimit(
                max_chars=validation.DESCRIPTION_MAX_CHARS,
                max_bytes=validation.DESCRIPTION_MAX_BYTES,
            ),
            dataset_name=name,
            column_name=TextLimit(
                max_chars=validation.COLUMN_NAME_MAX_CHARS,
                max_bytes=validation.COLUMN_NAME_MAX_BYTES,
            ),
        ),
        password=password_policy(),
        run=RunLimits(
            max_checks_per_experiment=run_settings.max_checks_per_experiment,
            experiment_body_max_bytes=checks.BODY_BYTES,
            check_profile=checks.Profile.from_settings(run_settings),
            schema_keywords=sorted(checks.KEYWORDS),
            json_answer_max_depth=checks.ANSWER_DEPTH,
            schema_max_enum_values=checks.ENUM_VALUES,
            max_weight_product=checks.WEIGHT_PRODUCT,
            max_number_chars=checks.NUMBER_CHARS,
            max_abs_exponent=checks.ABS_EXPONENT,
            max_combining_run=checks.COMBINING_RUN,
            max_cells_per_experiment=run_settings.max_cells_per_experiment,
            max_calls_per_experiment=run_settings.max_calls_per_experiment,
            row_authorization_cap=ROW_CAP,
            rendered_prompt_max_bytes=run_settings.rendered_prompt_max_bytes,
            stored_output_max_bytes=run_settings.stored_output_max_bytes,
            org_storage_quota_bytes=run_settings.org_storage_quota_bytes,
            max_output_tokens_cap=run_settings.max_output_tokens_cap,
            prompt_text_max_bytes=run_settings.prompt_text_max_bytes,
        ),
    )
