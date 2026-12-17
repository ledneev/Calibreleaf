"""Canonical experiment inputs, one dataset pass and a quote bound to immutable conditions."""

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from math import ceil
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import (
    Conflict,
    InvalidCheck,
    MaxOutputTokensTooLarge,
    ModelUnavailable,
    NotFound,
    PromptColumnMissing,
    RequestExceedsTpm,
    RunCapExceeded,
)
from benchpress_api.models import Dataset, PromptVersion
from benchpress_api.repositories import datasets, experiments
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import budget, checks, models_catalog, projects
from benchpress_api.services.checks import Specs
from benchpress_api.services.pricing import AMOUNT_LIMIT
from benchpress_api.services.prompt_template import PromptSize
from benchpress_api.tenancy import OrgContext

type ModelKey = tuple[str, str]
type CellKey = tuple[str, str, uuid.UUID]


@dataclass(frozen=True, slots=True)
class Selection:
    dataset_id: uuid.UUID
    models: tuple[ModelKey, ...]
    versions: tuple[uuid.UUID, ...]
    max_output_tokens: int
    checks: Specs = ()

    @property
    def size(self) -> int:
        return len(self.models) * len(self.versions)

    @property
    def combinations(self) -> list[CellKey]:
        return [(p, m, v) for p, m in sorted(self.models) for v in sorted(self.versions)]

    def check(self, rows: int, settings: RunSettings) -> None:
        if (
            not 1 <= self.size <= settings.max_cells_per_experiment
            or self.size * rows > settings.max_calls_per_experiment
            or len(set(self.models)) != len(self.models)
            or len(set(self.versions)) != len(self.versions)
        ):
            raise RunCapExceeded
        if len(self.checks) > settings.max_checks_per_experiment:
            raise InvalidCheck("duplicate_or_limit")
        if len({provider for provider, _ in self.models}) != 1:
            raise ModelUnavailable


@dataclass(slots=True)
class CellEstimate:
    version_id: uuid.UUID
    terms: budget.ReservationTerms
    reserve: Decimal = Decimal(0)
    largest: int = 0
    limiter_total: int = 0
    limiter_largest: int = 0

    def add(self, size: int) -> None:
        tokens, price = budget.estimate_size(self.terms, size)
        self.largest = max(self.largest, tokens + self.terms.max_output)
        self.reserve += price
        if self.reserve >= AMOUNT_LIMIT:
            raise RunCapExceeded
        limiter = self.terms.limiter_tokens(tokens)
        self.limiter_total += limiter
        self.limiter_largest = max(self.limiter_largest, limiter)


@dataclass(frozen=True, slots=True)
class Estimate:
    cells: dict[CellKey, CellEstimate]
    rows: int
    max_calls: int
    max_tokens: int
    reserve: Decimal
    seconds: int
    warnings: list[str]
    fingerprint: str


async def validate(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    selection: Selection,
    dataset: Dataset | None,
    environment: Literal["dev", "prod"],
    settings: RunSettings,
) -> tuple[dict[uuid.UUID, PromptVersion], dict[ModelKey, models_catalog.ModelSpec]]:
    if dataset is None or dataset.project_id != project_id:
        raise NotFound
    selection.check(dataset.row_count, settings)
    versions = await experiments.prompt_versions_in_project(db, ctx, selection.versions, project_id)
    if len(versions) != len(selection.versions):
        raise NotFound
    if any(not set(v.variables) <= set(dataset.columns) for v in versions.values()):
        raise PromptColumnMissing
    catalog = {
        (m.provider, m.model): m for m in models_catalog.available_models(environment, settings)
    }
    for key in selection.models:
        spec = catalog.get(key)
        if spec is None:
            raise ModelUnavailable
        if selection.max_output_tokens > models_catalog.output_limit(spec, settings):
            raise MaxOutputTokensTooLarge
        if spec.price and (not spec.price.tpm or selection.max_output_tokens > spec.price.tpm):
            raise RequestExceedsTpm
    return versions, catalog


@dataclass(frozen=True, slots=True)
class CheckedFake:
    selection: Selection
    profile: checks.Profile
    rows: int


async def _prepare(
    selection: Selection,
    profile: checks.Profile,
    dataset: Dataset,
    versions: dict[uuid.UUID, PromptVersion],
) -> None:
    variables = {name for version in versions.values() for name in version.variables}
    await asyncio.to_thread(checks.prepare, selection.checks, profile, dataset.columns, variables)


def _expected(specs: checks.Specs, batch: list[dict[str, object]]) -> None:
    for row in batch:
        checks.validate_expected(specs, row)


async def preflight_fake(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    selection: Selection,
    environment: Literal["dev", "prod"],
    settings: RunSettings,
) -> CheckedFake:
    await projects.get(db, ctx, project_id)
    dataset = await datasets.get(db, ctx, selection.dataset_id)
    if not dataset:
        raise NotFound
    versions, _ = await validate(db, ctx, project_id, selection, dataset, environment, settings)
    profile = checks.Profile.from_settings(settings)
    await _prepare(selection, profile, dataset, versions)
    names = sorted(
        {c.expected_column for c in selection.checks if isinstance(c, checks.ColumnCheck)}
    )
    if names:
        for offset in range(0, dataset.row_count, 64):
            batch = await datasets.expected_items(
                db, ctx, dataset.id, names, offset=offset, limit=64
            )
            if len(batch) != min(64, dataset.row_count - offset):
                raise Conflict
            await asyncio.to_thread(_expected, selection.checks, batch)
    return CheckedFake(selection, profile, dataset.row_count)


def _terms(
    spec: models_catalog.ModelSpec, selection: Selection, rows: int, settings: RunSettings
) -> budget.ReservationTerms:
    price = spec.price
    if not price:
        raise ModelUnavailable
    return budget.ReservationTerms(
        version=spec.version,
        model=price,
        max_output=selection.max_output_tokens,
        overhead=settings.budget_overhead_tokens_default
        if price.budget_overhead_tokens is None
        else price.budget_overhead_tokens,
        limiter_overhead=settings.limiter_overhead_tokens_default
        if price.limiter_overhead_tokens is None
        else price.limiter_overhead_tokens,
        output_bytes=settings.stored_output_max_bytes,
        input_bytes=settings.rendered_prompt_max_bytes,
        max_calls=min(rows * budget.ROW_CAP, settings.max_calls_per_experiment),
        cell_count=selection.size,
    )


def _rate_estimate(cells: list[CellEstimate], rows: int) -> tuple[int, list[str]]:
    # All versions using one model share the same limiter window.
    by_model: dict[str, list[CellEstimate]] = {}
    for cell in cells:
        by_model.setdefault(cell.terms.model.model, []).append(cell)
    warnings: set[str] = set()
    seconds = 0
    for group in by_model.values():
        model = group[0].terms.model
        assert model.rpm and model.tpm and model.rpd
        calls = rows * len(group)
        total = sum(c.limiter_total for c in group)
        largest = max(c.limiter_largest for c in group)
        if model.tpd is None:
            warnings.add("tpd_unconfirmed")
        elif total > model.tpd:
            warnings.add("estimate_exceeds_tpd")
        if calls > model.rpd:
            warnings.add("estimate_exceeds_rpd")
        if largest > model.context_window:
            warnings.add("estimate_exceeds_context_window")
        if largest > model.tpm:
            warnings.add("estimate_exceeds_tpm")
        seconds = max(seconds, ceil(60 * calls / model.rpm), ceil(60 * total / model.tpm))
    return seconds, sorted(warnings)


def _fingerprint(
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    selection: Selection,
    settings: RunSettings,
    rows: int,
    cells: dict[CellKey, CellEstimate],
    profile: checks.Profile | None,
) -> str:
    payload: list[object] = [
        str(org_id),
        str(project_id),
        str(selection.dataset_id),
        rows,
        settings.max_cells_per_experiment,
        settings.max_calls_per_experiment,
        settings.org_storage_quota_bytes,
        settings.max_output_tokens_cap,
        [
            [str(c.version_id), c.terms.model_dump(mode="json"), format(c.reserve, "f")]
            for c in cells.values()
        ],
    ]
    # Keep unchecked K=0 quotes byte-for-byte compatible.
    if profile:
        payload.append(
            [
                "checks-v1",
                profile.model_dump(mode="json"),
                [c.model_dump(mode="json") for c in selection.checks],
            ]
        )
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def verify(
    quote: Estimate,
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    selection: Selection,
    settings: RunSettings,
    rows: int,
    catalog: dict[ModelKey, models_catalog.ModelSpec],
) -> None:
    """Recheck mutable admission inputs after acquiring locks. Items and versions are immutable."""
    if rows != quote.rows or list(quote.cells) != selection.combinations:
        raise Conflict
    for (provider, model, _), cell in quote.cells.items():
        terms = _terms(catalog[provider, model], selection, rows, settings)
        terms.max_tokens = terms.max_calls * cell.largest
        terms.experiment_max_calls = quote.max_calls
        terms.experiment_max_tokens = quote.max_tokens
        if terms != cell.terms:
            raise Conflict
    if quote.fingerprint != _fingerprint(
        org_id,
        project_id,
        selection,
        settings,
        rows,
        quote.cells,
        checks.Profile.from_settings(settings) if selection.checks else None,
    ):
        raise Conflict


async def estimate(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    selection: Selection,
    environment: Literal["dev", "prod"],
    settings: RunSettings,
) -> Estimate:
    await projects.get(db, ctx, project_id)
    dataset = await datasets.get(db, ctx, selection.dataset_id)
    if not dataset:
        raise NotFound
    versions, catalog = await validate(
        db, ctx, project_id, selection, dataset, environment, settings
    )
    profile = checks.Profile.from_settings(settings) if selection.checks else None
    if profile:
        await _prepare(selection, profile, dataset, versions)
    rows = dataset.row_count
    layouts = {v.id: PromptSize.compile(v.system, v.user_template) for v in versions.values()}
    cells = {
        (p, m, v): CellEstimate(v, _terms(catalog[p, m], selection, rows, settings))
        for p, m, v in selection.combinations
    }
    for offset in range(0, rows, 64):
        batch = await datasets.list_items(db, ctx, dataset.id, offset=offset, limit=64)
        if len(batch) != min(64, rows - offset):
            raise Conflict
        if profile:
            await asyncio.to_thread(_expected, selection.checks, batch)
        for item in batch:
            sizes = {v: layout.rendered_bytes(item) for v, layout in layouts.items()}
            for cell in cells.values():
                cell.add(sizes[cell.version_id])

    calls = min(len(cells) * rows * budget.ROW_CAP, settings.max_calls_per_experiment)
    for cell in cells.values():
        cell.terms.max_tokens = cell.terms.max_calls * cell.largest
    tokens = min(
        sum(c.terms.max_tokens for c in cells.values()),
        calls * max(c.largest for c in cells.values()),
    )
    for cell in cells.values():
        cell.terms.experiment_max_calls = calls
        cell.terms.experiment_max_tokens = tokens
    seconds, warnings = _rate_estimate(list(cells.values()), rows)
    return Estimate(
        cells,
        rows,
        calls,
        tokens,
        sum((c.reserve for c in cells.values()), Decimal(0)),
        seconds,
        warnings,
        _fingerprint(ctx.org_id, project_id, selection, settings, rows, cells, profile),
    )
