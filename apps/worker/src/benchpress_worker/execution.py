import asyncio
import uuid
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import func, literal, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from benchpress_api.db import SET_LOCAL, lock_org
from benchpress_api.models import (
    CheckResult,
    DatasetItem,
    Experiment,
    ExperimentCell,
    Job,
    PromptVersion,
    Result,
)
from benchpress_api.repositories import checks as check_repo
from benchpress_api.run_settings import RunSettings
from benchpress_api.services.checks import ColumnCheck, Profile, Specs
from benchpress_api.services.experiments import TERMINAL
from benchpress_api.services.prompt_template import variables
from benchpress_worker import evaluation, settlement
from benchpress_worker.fake import Answer, Call, Fake
from benchpress_worker.queue import Claim, database_time, owned

# Read the exact evaluation receipt in the same statement as its result and any charge.
VERDICTS_SQL = """(SELECT jsonb_agg(jsonb_build_array(
    cr.position,cr.generation,cr.passed,cr.detail_code) ORDER BY cr.position)
    FROM check_results cr WHERE cr.org_id=r.org_id AND cr.result_id=r.id) AS verdicts"""


def verify_verdicts(
    durable: object, generation: int, verdicts: tuple[evaluation.Verdict, ...]
) -> None:
    expected = [[i, generation, v.passed, v.detail_code] for i, v in enumerate(verdicts, 1)]
    if durable != (expected or None):
        raise RuntimeError("Evaluation receipt differs from committed outcome")


class LeaseLost(Exception):
    """The job is gone or its lease belongs to another execution."""


@dataclass(frozen=True, slots=True)
class Target:
    experiment_id: uuid.UUID
    dataset_id: uuid.UUID
    experiment_status: str
    check_count: int
    check_profile: dict[str, Any] | None
    cell_status: str
    provider: str
    model: str
    max_output_tokens: int
    system: str
    template: str
    reservation_id: uuid.UUID | None
    snapshot: dict[str, Any] | None
    reserved_usd: Decimal | None


@dataclass(frozen=True, slots=True)
class AuthorizedCall:
    id: uuid.UUID
    input: Call
    generation: int
    expected: dict[str, object] = field(repr=False)
    verdicts: tuple[evaluation.Verdict, ...] = ()


class Execution:
    def __init__(self, engine: AsyncEngine, job: Claim, settings: RunSettings, fake: Fake) -> None:
        self.engine = engine
        self.job = job
        self.settings = settings
        self.fake = fake
        self.priced = False
        self.specs: Specs = ()
        self.profile: Profile | None = None
        self.evaluator: evaluation.Evaluator | None = None

    def expected_values(self, data: Mapping[str, object]) -> dict[str, object]:
        return {
            s.expected_column: data.get(s.expected_column)
            for s in self.specs
            if isinstance(s, ColumnCheck)
        }

    async def evaluate(
        self, expected: Mapping[str, object], text: str, truncated: bool
    ) -> tuple[evaluation.Verdict, ...]:
        if not self.specs:
            return ()
        if self.evaluator is not None and not truncated:
            try:
                return await asyncio.to_thread(self.evaluator.evaluate, expected, text)
            except Exception:
                # A defect in the shared evaluator must not discard an authorized response.
                pass
        return (evaluation.ERROR,) * len(self.specs)

    async def _save_checks(
        self,
        conn: AsyncConnection,
        target: Target,
        result: uuid.UUID,
        generation: int,
        verdicts: tuple[evaluation.Verdict, ...],
    ) -> None:
        if len(verdicts) != target.check_count:
            raise RuntimeError("Missing evaluation results")
        if not verdicts:
            return
        saved = await conn.execute(
            insert(CheckResult).values(
                [
                    dict(
                        org_id=self.job.org_id,
                        experiment_id=target.experiment_id,
                        result_id=result,
                        position=i,
                        generation=generation,
                        passed=v.passed,
                        detail_code=v.detail_code,
                    )
                    for i, v in enumerate(verdicts, 1)
                ]
            )
        )
        if saved.rowcount != len(verdicts):
            raise RuntimeError("Incomplete evaluation write")

    @asynccontextmanager
    async def _transaction(self) -> AsyncGenerator[tuple[AsyncConnection, Target | None, datetime]]:
        async with self.engine.begin() as conn:
            await conn.execute(SET_LOCAL, {"name": "app.org_id", "value": str(self.job.org_id)})
            await lock_org(conn, self.job.org_id)
            await conn.execute(
                text(
                    "SELECT set_config('app.claim_id',:id,true), set_config('app.claim_token',"
                    ":token,true)"
                ),
                {"id": str(self.job.id), "token": str(self.job.token)},
            )
            # Stop and worker transactions serialize on the experiment. Lock its cell
            # before the queue row, the same direction as a parent-to-child cascade.
            # Claim and heartbeat only lock the queue and never wait for tenant rows.
            target = await self._target(conn)
            lease = await conn.scalar(
                select(Job.lease_until).where(owned(self.job)).with_for_update()
            )
            now = await database_time(conn)
            if lease is None or lease <= now:
                raise LeaseLost
            if target is None:
                await self._set_job(conn, "failed", error_code="target_missing", lease_until=None)
            yield conn, target, now
            if target and target.reservation_id:
                expired = await conn.scalar(
                    select(Job.id).where(owned(self.job), Job.lease_until <= func.clock_timestamp())
                )
                if expired:
                    raise LeaseLost

    async def _target(self, conn: AsyncConnection) -> Target | None:
        experiment = (
            await conn.execute(
                select(
                    Experiment.id,
                    Experiment.dataset_id,
                    Experiment.status,
                    Experiment.check_count,
                    Experiment.check_profile,
                )
                .join(
                    ExperimentCell,
                    (ExperimentCell.org_id == Experiment.org_id)
                    & (ExperimentCell.experiment_id == Experiment.id),
                )
                .where(Experiment.org_id == self.job.org_id, ExperimentCell.id == self.job.cell_id)
                .with_for_update(of=Experiment, key_share=True)
            )
        ).one_or_none()
        if experiment is None:
            return None
        cell = (
            await conn.execute(
                select(
                    ExperimentCell.status,
                    ExperimentCell.provider,
                    ExperimentCell.model,
                    ExperimentCell.max_output_tokens,
                    PromptVersion.system,
                    PromptVersion.user_template,
                    ExperimentCell.reservation_id,
                    ExperimentCell.snapshot,
                    ExperimentCell.reserved_usd,
                )
                .join(
                    PromptVersion,
                    (PromptVersion.org_id == ExperimentCell.org_id)
                    & (PromptVersion.id == ExperimentCell.prompt_version_id),
                )
                .where(
                    ExperimentCell.org_id == self.job.org_id,
                    ExperimentCell.id == self.job.cell_id,
                    ExperimentCell.experiment_id == experiment.id,
                )
                .with_for_update(of=ExperimentCell, key_share=True)
            )
        ).one_or_none()
        return None if cell is None else Target(*experiment, *cell)

    def _results(self, target: Target):
        return (
            (Result.org_id == self.job.org_id)
            & (Result.cell_id == self.job.cell_id)
            & (Result.dataset_id == target.dataset_id)
        )

    async def _set_job(
        self, conn: AsyncConnection, state: str, **values: str | datetime | None
    ) -> None:
        changed = await conn.execute(
            update(Job)
            .where(owned(self.job), Job.lease_until > func.clock_timestamp())
            .values(state=state, **values)
        )
        if changed.rowcount != 1:
            raise LeaseLost

    async def _set_run(
        self,
        conn: AsyncConnection,
        target: Target,
        status: str,
        finished_at: datetime | None = None,
        error_code: str | None = None,
    ) -> None:
        if target.cell_status in TERMINAL or target.experiment_status in TERMINAL:
            raise LeaseLost
        changed = await conn.execute(
            update(ExperimentCell)
            .where(
                ExperimentCell.org_id == self.job.org_id,
                ExperimentCell.experiment_id == target.experiment_id,
                ExperimentCell.id == self.job.cell_id,
                ExperimentCell.status == target.cell_status,
            )
            .values(status=status, finished_at=finished_at, error_code=error_code)
        )
        if changed.rowcount != 1:
            raise LeaseLost

        # The parent is locked before any sibling can transition or Stop can commit.
        states = set(
            await conn.scalars(
                select(ExperimentCell.status).where(
                    ExperimentCell.org_id == self.job.org_id,
                    ExperimentCell.experiment_id == target.experiment_id,
                )
            )
        )
        if states.difference(TERMINAL):
            parent = "cancelling" if target.experiment_status == "cancelling" else "running"
        elif states == {"completed"}:
            parent = "completed"
        elif states == {"failed"}:
            parent = "failed"
        elif "cancelled" in states:
            parent = "cancelled"
        else:
            parent = "completed_with_errors"

        if parent != target.experiment_status:
            changed = await conn.execute(
                update(Experiment)
                .where(
                    Experiment.org_id == self.job.org_id,
                    Experiment.id == target.experiment_id,
                    Experiment.status == target.experiment_status,
                )
                .values(status=parent, finished_at=finished_at if parent in TERMINAL else None)
            )
            if changed.rowcount != 1:
                raise LeaseLost
        if status in TERMINAL and target.reservation_id:
            await settlement.close(conn, self.job, target.reservation_id)

    async def _set_rows(
        self, conn: AsyncConnection, target: Target, before: str, after: str, now: datetime
    ) -> None:
        values: dict[str, Any] = {"status": after, "finished_at": now}
        if after == "unknown" and target.reservation_id:
            values.update(
                cost_basis="estimated",
                cost_usd=Result.row_estimate_usd,
                error_code="outcome_unknown",
            )
        await conn.execute(
            update(Result).where(self._results(target), Result.status == before).values(**values)
        )

    async def _finish_cancel(self, conn: AsyncConnection, target: Target, now: datetime) -> None:
        await self._set_rows(conn, target, "pending", "cancelled", now)
        await self._set_run(conn, target, "cancelled", now)
        await self._set_job(conn, "done", lease_until=None)

    async def initialize(self) -> bool:
        try:
            ready = await self._initialize()
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "40P01":
                raise
            # A cascading delete can hold the dataset while initialization holds
            # the experiment and inserts result rows with foreign keys to the dataset.
            # Retry from a fresh transaction after PostgreSQL rolls back the deadlock victim.
            ready = await self._initialize()
        if ready and self.profile:
            self.evaluator = await asyncio.to_thread(
                evaluation.compile_checks, self.specs, self.profile
            )
        return ready

    async def _initialize(self) -> bool:
        async with self._transaction() as (conn, target, now):
            if target is None:
                return False
            self.priced = target.reservation_id is not None
            if target.experiment_status in TERMINAL or target.cell_status in TERMINAL:
                await self._set_job(conn, "done", lease_until=None)
                return False
            if self.job.takeover:
                await self._set_rows(conn, target, "running", "unknown", now)
            if target.experiment_status == "cancelling":
                await self._finish_cancel(conn, target, now)
                return False

            await conn.execute(
                insert(Result)
                .from_select(
                    ["org_id", "cell_id", "dataset_id", "item_idx", "status"],
                    select(
                        DatasetItem.org_id,
                        literal(self.job.cell_id),
                        DatasetItem.dataset_id,
                        DatasetItem.idx,
                        literal("pending"),
                    ).where(
                        DatasetItem.org_id == self.job.org_id,
                        DatasetItem.dataset_id == target.dataset_id,
                    ),
                )
                .on_conflict_do_nothing(
                    index_elements=[Result.cell_id, Result.dataset_id, Result.item_idx]
                )
            )
            error = self._start_error(target)
            if error is not None:
                await self._set_rows(conn, target, "pending", "not_run", now)
                await self._set_run(conn, target, "failed", now, error)
                await self._set_job(conn, "failed", lease_until=None)
                return False
            if target.check_count:
                self.specs = await check_repo.load(conn, self.job.org_id, target.experiment_id)
                self.profile = Profile.model_validate(target.check_profile)
            if target.cell_status == "queued":
                await self._set_run(conn, target, "running")
            return True

    def _start_error(self, target: Target) -> str | None:
        if self.job.attempts >= self.settings.job_poison_after_lease_expiries:
            return "job_attempts_exhausted"
        if (
            target.reservation_id
            and target.provider == "groq"
            and self.settings.groq_launch_enabled
        ):
            return None
        if not self.fake.supports(target.provider, target.model, target.max_output_tokens):
            return "model_unavailable"
        return None

    async def next_call(self) -> AuthorizedCall | None:
        """Commit the authorization before returning a call to the process."""
        async with self._transaction() as (conn, target, now):
            if target is None:
                return None
            if target.reservation_id:
                raise RuntimeError("Priced job requires financial authorization")
            if target.experiment_status == "cancelling":
                await self._finish_cancel(conn, target, now)
                return None
            row = (
                await conn.execute(
                    select(Result.id, Result.attempts, DatasetItem.data)
                    .join(
                        DatasetItem,
                        (DatasetItem.org_id == Result.org_id)
                        & (DatasetItem.dataset_id == Result.dataset_id)
                        & (DatasetItem.idx == Result.item_idx),
                    )
                    .where(self._results(target), Result.status == "pending")
                    .order_by(Result.item_idx)
                    .limit(1)
                )
            ).one_or_none()
            if row is None:
                unfinished = await conn.scalar(
                    select(func.count()).where(self._results(target), Result.status != "succeeded")
                )
                status = "completed_with_errors" if unfinished else "completed"
                await self._set_run(conn, target, status, now)
                await self._set_job(conn, "done", lease_until=None)
                return None
            authorized = await conn.execute(
                update(Result)
                .where(self._results(target), Result.id == row.id, Result.status == "pending")
                .where(
                    select(Job.id)
                    .where(owned(self.job), Job.lease_until > func.clock_timestamp())
                    .exists()
                )
                .values(status="running", attempts=Result.attempts + 1, started_at=now)
            )
            if authorized.rowcount != 1:
                raise LeaseLost
            call = AuthorizedCall(
                cast(uuid.UUID, row.id),
                Call(
                    target.system,
                    target.template,
                    {k: row.data[k] for k in variables(target.template) if k in row.data},
                    target.max_output_tokens,
                    defer_storage=True,
                ),
                row.attempts + 1,
                self.expected_values(row.data),
            )
        # A delayed commit can outlast the lease after the UPDATE authorized the row.
        async with self.engine.connect() as conn:
            live = await conn.scalar(
                select(Job.id).where(owned(self.job), Job.lease_until > func.clock_timestamp())
            )
        if live is None:
            raise LeaseLost
        return call

    async def finish_fake(
        self, call: AuthorizedCall, answer: Answer | None, latency_ms: int
    ) -> None:
        if answer is not None:
            verdicts = await self.evaluate(call.expected, answer.text, answer.truncated)
            call = replace(call, verdicts=verdicts)
            answer = answer.stored(self.settings.stored_output_max_bytes)
        try:
            await self.record(call, answer, latency_ms)
        except DBAPIError as exc:
            if not exc.connection_invalidated:
                raise
            await self._fake_receipt(call, answer, latency_ms)

    async def record(self, call: AuthorizedCall, answer: Answer | None, latency_ms: int) -> None:
        async with self._transaction() as (conn, target, now):
            if target is None:
                return
            stmt = (
                update(Result)
                .where(
                    self._results(target),
                    Result.id == call.id,
                    Result.status == "running",
                    Result.attempts == call.generation,
                )
                .values(finished_at=now, latency_ms=latency_ms)
            )
            if answer is None:
                stmt = stmt.values(status="unknown")
            else:
                stmt = stmt.values(
                    status="succeeded",
                    output_text=answer.text,
                    output_truncated=answer.truncated,
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                    finish_reason=answer.finish_reason,
                )
            if (await conn.execute(stmt)).rowcount != 1:
                raise LeaseLost
            if answer is not None:
                await self._save_checks(conn, target, call.id, call.generation, call.verdicts)
            if not await conn.scalar(
                select(Job.id).where(owned(self.job), Job.lease_until > func.clock_timestamp())
            ):
                raise LeaseLost

    async def _fake_receipt(
        self, call: AuthorizedCall, answer: Answer | None, latency: int
    ) -> None:
        # A running row after an interrupted commit is left to takeover, never re-sent.
        async with self.engine.begin() as conn:
            await conn.execute(SET_LOCAL, {"name": "app.org_id", "value": str(self.job.org_id)})
            row = (
                await conn.execute(
                    text(f"""
              SELECT r.status,r.attempts,r.output_text,r.output_truncated,r.input_tokens,
                   r.output_tokens,r.finish_reason,r.latency_ms,{VERDICTS_SQL}
              FROM results r JOIN job_queue j ON (j.org_id,j.cell_id)=(r.org_id,r.cell_id)
              WHERE r.org_id=:org AND r.cell_id=:cell AND r.id=:rid AND j.id=:jid
                AND j.claim_token=:token AND j.state='running' AND j.lease_until>clock_timestamp()
            """),
                    dict(
                        org=self.job.org_id,
                        cell=self.job.cell_id,
                        rid=call.id,
                        jid=self.job.id,
                        token=self.job.token,
                    ),
                )
            ).one_or_none()
        if row is None or row.status == "running" or row.attempts != call.generation:
            raise LeaseLost
        if row.latency_ms != latency or row.status != ("succeeded" if answer else "unknown"):
            raise RuntimeError("Fake receipt differs from committed outcome")
        if answer and (
            row.output_text,
            row.output_truncated,
            row.input_tokens,
            row.output_tokens,
            row.finish_reason,
        ) != (
            answer.text,
            answer.truncated,
            answer.input_tokens,
            answer.output_tokens,
            answer.finish_reason,
        ):
            raise RuntimeError("Fake receipt differs from committed answer")
        verify_verdicts(row.verdicts, call.generation, call.verdicts)

    async def requeue(self) -> None:
        async with self._transaction() as (conn, target, now):
            if target is None:
                return
            await self._set_rows(conn, target, "running", "unknown", now)
            if target.experiment_status == "cancelling":
                await self._finish_cancel(conn, target, now)
            elif target.experiment_status in TERMINAL or target.cell_status in TERMINAL:
                await self._set_job(conn, "done", lease_until=None)
            else:
                await self._set_job(conn, "queued", lease_until=None, run_after=now)
