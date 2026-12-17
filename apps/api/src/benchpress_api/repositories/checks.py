"""Tenant-scoped ordered rules. The launch transaction seals the positions on commit."""

import uuid

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from benchpress_api.models import ExperimentCheck
from benchpress_api.services.checks import Check, ColumnCheck, SchemaCheck, Specs, ValidCheck
from benchpress_api.tenancy import OrgContext


async def create(db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID, specs: Specs) -> None:
    if specs:
        await db.execute(
            insert(ExperimentCheck).values(
                [
                    dict(
                        org_id=ctx.org_id,
                        experiment_id=experiment_id,
                        position=i,
                        kind=spec.kind,
                        expected_column=spec.expected_column
                        if isinstance(spec, ColumnCheck)
                        else None,
                        schema_text=spec.schema_text if isinstance(spec, SchemaCheck) else None,
                    )
                    for i, spec in enumerate(specs, 1)
                ]
            )
        )


def from_fields(kind: str, column: str | None, schema: str | None) -> Check:
    if kind in ("exact", "contains") and column is not None:
        return ColumnCheck(kind=kind, expected_column=column)
    if kind == "json_schema" and schema is not None:
        return SchemaCheck(kind=kind, schema_text=schema)
    if kind == "json_valid":
        return ValidCheck(kind=kind)
    raise ValueError("Invalid check definition")


async def load(conn: AsyncConnection, org_id: uuid.UUID, experiment_id: uuid.UUID) -> Specs:
    d = ExperimentCheck
    rows = await conn.execute(
        select(d.kind, d.expected_column, d.schema_text)
        .where(d.org_id == org_id, d.experiment_id == experiment_id)
        .order_by(d.position)
    )
    return tuple(from_fields(kind, column, schema) for kind, column, schema in rows)
