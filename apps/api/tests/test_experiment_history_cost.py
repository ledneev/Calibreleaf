import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from benchpress_api.repositories.experiment_history import HistoryRow
from benchpress_api.services.experiment_history import HistoryCost, cost_of


def test_history_never_turns_unavailable_rows_into_zero() -> None:
    base = HistoryRow(
        id=uuid.uuid4(),
        name="Legacy run",
        status="running",
        created_at=datetime(2026, 12, 10, tzinfo=UTC),
        dataset_id=uuid.uuid4(),
        dataset_name="Tickets",
        created_by=None,
        author_email=None,
        provider="groq",
        model="fixture",
        total_rows=2,
        resolved_rows=1,
        result_rows=2,
        unavailable_rows=0,
        measured_rows=0,
        estimated_rows=1,
        measured_actuals=0,
        estimated_actuals=0,
        nominal_usd=None,
        measured_usd=None,
        estimated_usd=None,
        released=False,
        released_usd=None,
        overrun_usd=None,
        prompt_version_id=uuid.uuid4(),
        experiment_status="running",
        reserved_usd=Decimal("1"),
        has_more=False,
        has_opposite=False,
    )
    pending = replace(base, measured_rows=1, measured_actuals=1, measured_usd=Decimal("0"))
    assert cost_of(pending) == HistoryCost("measured", Decimal(0), measured_usd=Decimal(0))
    unknown = replace(base, unavailable_rows=1, estimated_rows=0)
    assert cost_of(unknown) == HistoryCost("unknown", has_unavailable_cost=True)
    partial = replace(pending, unavailable_rows=1, estimated_rows=0)
    assert cost_of(partial) == HistoryCost(
        "measured", Decimal(0), measured_usd=Decimal(0), has_unavailable_cost=True
    )
    closed = replace(base, status="completed_with_errors", released=True, resolved_rows=2)
    assert cost_of(closed) == HistoryCost("unknown", has_unavailable_cost=True)
    assert cost_of(replace(closed, estimated_rows=0)) == HistoryCost("zero", Decimal(0))
