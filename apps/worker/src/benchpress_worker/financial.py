"""One priced POST per committed generation, under the same lease as execution."""

import asyncio
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from time import monotonic
from typing import Any

from pydantic import SecretStr
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from benchpress_api.db import SET_LOCAL
from benchpress_api.models import DatasetItem, Job, ProviderKey, ProviderKeyEvent, Result
from benchpress_api.providers.base import (
    CompletionRequest,
    CompletionResult,
    ProviderAdapter,
    ProviderFailure,
)
from benchpress_api.providers.groq import BEARER
from benchpress_api.repositories.provider_keys import KeySnapshot, read_snapshot
from benchpress_api.security.key_cipher import KeyCipher, ProviderKeyUnreadable
from benchpress_api.services import models_catalog
from benchpress_api.services.budget import ROW_CAP, ReservationTerms, row_estimate
from benchpress_api.services.prompt_template import PromptSize, render
from benchpress_worker import settlement
from benchpress_worker.evaluation import Verdict
from benchpress_worker.execution import VERDICTS_SQL, Execution, LeaseLost, Target, verify_verdicts
from benchpress_worker.limiter import Limiter, Permit, reset_seconds
from benchpress_worker.queue import owned

Outcome = CompletionResult | ProviderFailure


@dataclass
class Runtime:
    adapter: ProviderAdapter
    cipher: KeyCipher
    limiter: Limiter = field(default_factory=Limiter)


@dataclass(frozen=True)
class Candidate:
    id: uuid.UUID
    attempts: int
    input_tokens: int
    estimate: Decimal
    terms: ReservationTerms
    request: CompletionRequest = field(repr=False)
    network_retries: int
    refusal_retries: int
    wait_seconds: int
    expected: dict[str, object] = field(repr=False)


@dataclass(frozen=True)
class Send:
    row: Candidate
    key: KeySnapshot
    secret: SecretStr = field(repr=False)
    verdicts: tuple[Verdict, ...] = ()


class FinancialExecution(Execution):
    async def stop_cell(
        self, conn: AsyncConnection, target: Target, now: datetime, code: str
    ) -> None:
        await self._set_rows(conn, target, "pending", "not_run", now)
        await self._set_run(conn, target, "failed", now, code)
        await self._set_job(conn, "failed", lease_until=None)

    async def finish(self, conn: AsyncConnection, target: Target, now: datetime) -> None:
        if target.experiment_status == "cancelling":
            await self._finish_cancel(conn, target, now)
            return
        errors = await conn.scalar(
            select(Result.id).where(self._results(target), Result.status != "succeeded").limit(1)
        )
        await self._set_run(conn, target, "completed_with_errors" if errors else "completed", now)
        await self._set_job(conn, "done", lease_until=None)

    async def candidate(self) -> Candidate | float | None:
        async with self._transaction() as (conn, target, now):
            if not target:
                return None
            if target.experiment_status == "cancelling":
                await self._finish_cancel(conn, target, now)
                return None
            row = (
                await conn.execute(
                    select(
                        Result.id,
                        Result.attempts,
                        Result.next_attempt_at,
                        DatasetItem.data,
                        Result.network_retries,
                        Result.refusal_retries,
                        Result.wait_seconds,
                    )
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
                if not await conn.scalar(
                    select(Result.id)
                    .where(self._results(target), Result.status == "running")
                    .limit(1)
                ):
                    await self.finish(conn, target, now)
                return None
            if row.next_attempt_at and row.next_attempt_at > now:
                return (row.next_attempt_at - now).total_seconds()
        terms = ReservationTerms.model_validate(target.snapshot)
        tokens, estimate = row_estimate(
            terms, PromptSize.compile(target.system, target.template), row.data
        )
        request = CompletionRequest(
            target.model,
            target.system,
            render(target.template, row.data),
            target.max_output_tokens,
        )
        return Candidate(
            row.id,
            row.attempts,
            tokens,
            estimate,
            terms,
            request,
            row.network_retries or 0,
            row.refusal_retries or 0,
            row.wait_seconds or 0,
            self.expected_values(row.data),
        )

    async def key_for(
        self, conn: AsyncConnection, target: Target, runtime: Runtime
    ) -> tuple[KeySnapshot, SecretStr] | None:
        if not models_catalog.find(self.fake.environment, "groq", target.model, self.settings):
            return None
        key = await read_snapshot(conn, self.job.org_id, "groq", lock=True)
        if (
            not key
            or key.status == "invalid"
            or (self.job.org_id, key.id, key.revision) not in self.settings.groq_free_revisions
        ):
            return None
        try:
            secret = runtime.cipher.open(self.job.org_id, key.id, "groq", key.sealed)
        except ProviderKeyUnreadable:
            return None
        return (key, SecretStr(secret)) if BEARER.fullmatch(secret) else None

    async def authorize(self, row: Candidate, runtime: Runtime) -> Send | None:
        async with self._transaction() as (conn, target, now):
            if not target:
                return None
            if target.experiment_status == "cancelling":
                await self._finish_cancel(conn, target, now)
                return None
            eligible = await conn.scalar(
                select(Result.id).where(
                    self._results(target),
                    Result.id == row.id,
                    Result.status == "pending",
                    Result.attempts == row.attempts,
                    (Result.next_attempt_at.is_(None))
                    | (Result.next_attempt_at <= func.clock_timestamp()),
                )
            )
            if not eligible:
                return None
            # Count committed authorizations, including safe retries, terminal cells and
            # generations whose ACK was lost. The org and experiment locks cover the
            # read and the pending -> running increment below.
            cells = (
                await conn.execute(
                    text("""
                SELECT c.id, c.snapshot->>'cell_count' cell_count,
                    c.snapshot->>'experiment_max_calls' max_calls,
                    c.snapshot->>'experiment_max_tokens' max_tokens, usage.*
                FROM experiment_cells c CROSS JOIN LATERAL (
                    SELECT coalesce(sum(attempts),0) calls,
                        coalesce(sum(attempts::numeric *
                            (estimated_input_tokens::bigint + c.max_output_tokens)),0) tokens,
                        coalesce(sum(cost_usd),0) spent,
                        count(*) FILTER(WHERE status='running') running
                    FROM results WHERE org_id=c.org_id AND cell_id=c.id AND attempts>0
                ) usage WHERE c.org_id=:org AND c.experiment_id=:experiment
            """),
                    {"org": self.job.org_id, "experiment": target.experiment_id},
                )
            ).all()
            totals = next(c for c in cells if c.id == self.job.cell_id)
            if totals.running:
                return None
            terms = row.terms
            tokens = row.input_tokens + terms.max_output
            legacy = (
                len(cells) == terms.cell_count == 1
                and terms.experiment_max_calls is None
                and terms.experiment_max_tokens is None
            )
            if (
                totals.calls >= terms.max_calls
                or totals.tokens + tokens > terms.max_tokens
                or (
                    not legacy
                    and (
                        len(cells) != terms.cell_count
                        or terms.experiment_max_calls is None
                        or terms.experiment_max_tokens is None
                        or any(
                            c.cell_count != str(terms.cell_count)
                            or c.max_calls != str(terms.experiment_max_calls)
                            or c.max_tokens != str(terms.experiment_max_tokens)
                            for c in cells
                        )
                        or sum(c.calls for c in cells) >= terms.experiment_max_calls
                        or sum(c.tokens for c in cells) + tokens > terms.experiment_max_tokens
                    )
                )
            ):
                await self.stop_cell(conn, target, now, "cap_exhausted")
                return None
            if target.reserved_usd is None or totals.spent + row.estimate > target.reserved_usd:
                await self.stop_cell(conn, target, now, "budget_exhausted")
                return None
            if row.attempts >= ROW_CAP:
                raise RuntimeError("exhausted row remained pending")
            identity = await self.key_for(conn, target, runtime)
            if identity is None:
                await self.stop_cell(conn, target, now, "provider_key_unavailable")
                return None
            key, secret = identity
            if key.status == "valid":
                changed = await conn.execute(
                    update(Result)
                    .where(
                        self._results(target),
                        Result.id == row.id,
                        Result.status == "pending",
                        Result.attempts == row.attempts,
                    )
                    .values(
                        status="running",
                        attempts=row.attempts + 1,
                        row_estimate_usd=row.estimate,
                        estimated_input_tokens=row.input_tokens,
                        key_id_used=key.id,
                        key_revision_used=key.revision,
                        started_at=now,
                        next_attempt_at=None,
                        finished_at=None,
                        cost_usd=None,
                        cost_basis=None,
                        error_code=None,
                        http_status=None,
                    )
                )
                if changed.rowcount != 1:
                    return None
        await self.probe()
        return Send(row, key, secret)

    async def probe(self) -> None:
        async with self.engine.connect() as conn:
            if not await conn.scalar(
                select(Job.id).where(owned(self.job), Job.lease_until > func.clock_timestamp())
            ):
                raise LeaseLost

    async def key_effect(
        self, conn: AsyncConnection, key: KeySnapshot, status: str, now: datetime
    ) -> None:
        where = (
            ProviderKey.org_id == self.job.org_id,
            ProviderKey.provider == "groq",
            ProviderKey.id == key.id,
            ProviderKey.revision == key.revision,
        )
        if status == "touch":
            await conn.execute(
                update(ProviderKey)
                .where(*where)
                .values(last_used_at=func.greatest(ProviderKey.last_used_at, now))
            )
            return
        # Audit takes the implicit organization FK lock before the key write.
        async with conn.begin_nested() as sp:
            await conn.execute(
                insert(ProviderKeyEvent)
                .inline()
                .values(
                    id=uuid.uuid4(),
                    org_id=self.job.org_id,
                    key_id=key.id,
                    provider="groq",
                    event="verified" if status == "valid" else "marked_invalid",
                    actor_user_id=None,
                    kek_version=key.sealed.kek_version,
                    at=now,
                )
            )
            changed = await conn.execute(
                update(ProviderKey)
                .where(
                    *where,
                    ProviderKey.status.in_(
                        ("unverified",) if status == "valid" else ("valid", "unverified")
                    ),
                )
                .values(
                    status=status,
                    last_error_code=None if status == "valid" else "provider_key_rejected",
                )
            )
            if not changed.rowcount:
                await sp.rollback()

    async def verify_key(self, send: Send, runtime: Runtime) -> bool:
        check = await runtime.adapter.check_key(send.secret)
        async with self._transaction() as (conn, target, now):
            if not target:
                return False
            if target.experiment_status == "cancelling":
                await self._finish_cancel(conn, target, now)
                return False
            if check.outcome in ("valid", "rejected"):
                await self.key_effect(
                    conn, send.key, "valid" if check.outcome == "valid" else "invalid", now
                )
            current = (
                await conn.execute(
                    select(ProviderKey.id, ProviderKey.revision)
                    .where(ProviderKey.org_id == self.job.org_id, ProviderKey.provider == "groq")
                    .with_for_update()
                )
            ).one_or_none()
            if current != (send.key.id, send.key.revision):
                # Admission will read the current revision before authorizing another request.
                return True
            if check.outcome != "valid":
                await self.stop_cell(conn, target, now, "provider_key_unavailable")
                return False
        return True

    async def record_outcome(self, send: Send, outcome: Outcome, latency: int) -> None:
        row = send.row
        async with self._transaction() as (conn, target, now):
            if not target:
                return
            usage = outcome.usage
            generation = row.attempts + 1
            failure = outcome if isinstance(outcome, ProviderFailure) else None
            cost = row.terms.model.prices.usage_cost(usage) if usage else row.estimate
            basis = "measured" if usage else "estimated"
            status = "failed" if failure else "succeeded"
            error = failure.code if failure else None
            cell_error = None
            retry_at = None
            network_retries, refusals, wait = (
                row.network_retries,
                row.refusal_retries,
                row.wait_seconds,
            )
            approved = bool(failure and failure.status in row.terms.model.confirmed_free_refusals)
            if failure and failure.code == "rate_limited" and approved:
                basis, cost = "zero", Decimal(0)
                delay = failure.rate_limits.retry_after_seconds or 2**refusals
                if (
                    failure.rate_limits.remaining_requests == 0
                    and (reset_seconds(failure.rate_limits.reset_requests) or 0) > 600
                ):
                    cell_error = "rate_limit_daily_exhausted"
                elif delay > 60:
                    cell_error = "provider_limit_wait_too_long"
                elif generation < ROW_CAP and refusals < 5 and wait + delay <= 600:
                    refusals += 1
                    wait += delay
                    status = "pending"
                    retry_at = now + timedelta(seconds=delay)
                else:
                    error = "retry_exhausted"
            elif failure and failure.code == "request_refused_by_provider":
                if approved:
                    basis, cost = "zero", Decimal(0)
                previous = list(
                    await conn.scalars(
                        select(Result.http_status)
                        .where(
                            self._results(target),
                            Result.status.in_(("succeeded", "failed", "unknown")),
                        )
                        .order_by(Result.item_idx.desc())
                        .limit(2)
                    )
                )
                if previous == [413, 413]:
                    cell_error = "request_refused_by_provider"
            elif failure and (
                failure.code == "provider_unreachable"
                or (approved and failure.code in ("provider_unavailable", "provider_capacity"))
            ):
                basis, cost = "zero", Decimal(0)
                if (
                    generation < ROW_CAP
                    and network_retries < 3
                    and wait + 2**network_retries <= 600
                ):
                    network_retries += 1
                    status = "pending"
                    delay = 2 ** (network_retries - 1)
                    wait += delay
                    retry_at = now + timedelta(seconds=delay)
                else:
                    error = "retry_exhausted"
            elif failure and failure.code in (
                "outcome_unknown",
                "provider_capacity",
                "provider_unavailable",
            ):
                status = "unknown"
            elif failure and failure.code in (
                "provider_key_rejected",
                "model_unavailable",
                "invalid_request",
            ):
                cell_error = (
                    "model_unavailable"
                    if failure.code == "model_unavailable"
                    else "provider_key_unavailable"
                )
                if failure.code == "invalid_request" or approved:
                    basis, cost = "zero", Decimal(0)
            if usage and (
                usage.input_tokens > row.input_tokens
                or usage.output_tokens > row.terms.max_output
                or (cost is not None and cost > row.estimate)
            ):
                cell_error = "budget_exhausted"
            values: dict[str, Any] = dict(
                status=status,
                finished_at=now if status != "pending" else None,
                latency_ms=latency,
                cost_usd=cost,
                cost_basis=basis,
                error_code=error,
                http_status=failure.status if failure else 200,
                provider_request_id=outcome.request_id,
                next_attempt_at=retry_at,
                network_retries=network_retries,
                refusal_retries=refusals,
                wait_seconds=wait,
            )
            if usage:
                values.update(
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cached_input_tokens=usage.cached_input_tokens,
                    reasoning_tokens=usage.reasoning_tokens,
                )
            if isinstance(outcome, CompletionResult):
                raw = outcome.text.encode()
                values.update(
                    output_text=raw[: row.terms.output_bytes].decode(errors="ignore"),
                    output_truncated=outcome.output_truncated or len(raw) > row.terms.output_bytes,
                    finish_reason=outcome.finish_reason,
                    empty_truncated=outcome.output_empty_truncated,
                    timings=asdict(outcome.timings),
                )
            changed = await conn.execute(
                update(Result)
                .where(
                    self._results(target),
                    Result.id == row.id,
                    Result.status == "running",
                    Result.attempts == generation,
                    Result.key_id_used == send.key.id,
                    Result.key_revision_used == send.key.revision,
                )
                .values(**values)
            )
            if changed.rowcount != 1:
                return
            if isinstance(outcome, CompletionResult):
                await self._save_checks(conn, target, row.id, generation, send.verdicts)
            if usage:
                await settlement.measured(conn, self.job, row.id)
            await self.key_effect(
                conn, send.key, "invalid" if error == "provider_key_rejected" else "touch", now
            )
            if cell_error:
                await self.stop_cell(conn, target, now, cell_error)
            elif target.experiment_status == "cancelling" or not await conn.scalar(
                select(Result.id).where(self._results(target), Result.status == "pending").limit(1)
            ):
                await self.finish(conn, target, now)

    async def receipt(self, send: Send, outcome: Outcome) -> bool:
        """Resolve an ambiguous COMMIT by reading its durable generation and financial entry."""
        async with self.engine.begin() as conn:
            await conn.execute(SET_LOCAL, {"name": "app.org_id", "value": str(self.job.org_id)})
            row = (
                await conn.execute(
                    text(f"""
                SELECT {VERDICTS_SQL},
                    r.status,r.attempts,r.cost_usd,r.cost_basis,r.http_status,r.error_code,
                    r.input_tokens,r.output_tokens,r.cached_input_tokens,r.reasoning_tokens,
                    a.amount_usd,a.generation,a.basis,a.result_status,
                    c.status cell_status,l.amount_usd released,j.claim_token owner_generation,
                    (SELECT sum(CASE kind WHEN 'reserve' THEN amount_usd
                         WHEN 'actual' THEN -amount_usd ELSE 0 END) FROM budget_ledger
                     WHERE org_id=c.org_id AND reservation_id=c.reservation_id) expected_release
                FROM results r JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
                LEFT JOIN job_queue j ON j.org_id=c.org_id AND j.cell_id=c.id AND j.id=:job
                LEFT JOIN budget_ledger a ON a.org_id=r.org_id AND a.reservation_id=c.reservation_id
                     AND a.result_id=r.id AND a.kind='actual'
                LEFT JOIN budget_ledger l ON l.org_id=c.org_id AND l.reservation_id=c.reservation_id
                     AND l.kind='release'
                WHERE r.org_id=:org AND r.cell_id=:cell AND r.id=:result
            """),
                    {
                        "org": self.job.org_id,
                        "cell": self.job.cell_id,
                        "result": send.row.id,
                        "job": self.job.id,
                    },
                )
            ).one_or_none()
        if row is None or row.attempts != send.row.attempts + 1 or row.status == "running":
            return False
        if (
            row.owner_generation != self.job.token
            and row.status == "unknown"
            and row.cost_basis == "estimated"
            and row.error_code == "outcome_unknown"
        ):
            raise LeaseLost
        verify_verdicts(row.verdicts, row.attempts, send.verdicts)
        if outcome.usage:
            u = outcome.usage
            cost = send.row.terms.model.prices.usage_cost(u)
            if (row.cost_usd, row.amount_usd, row.basis, row.generation) != (
                cost,
                cost,
                "measured",
                row.attempts,
            ) or (
                row.input_tokens,
                row.output_tokens,
                row.cached_input_tokens,
                row.reasoning_tokens,
            ) != (u.input_tokens, u.output_tokens, u.cached_input_tokens, u.reasoning_tokens):
                raise RuntimeError("Financial receipt differs from measured outcome")
        elif isinstance(outcome, ProviderFailure) and (
            row.http_status != outcome.status
            or row.error_code not in (outcome.code, "retry_exhausted")
        ):
            raise RuntimeError("Financial receipt differs from failed outcome")
        terminal = row.cell_status not in ("running", "queued", "cancelling")
        actual_due = row.cost_basis == "measured" or (terminal and row.cost_basis == "estimated")
        if actual_due and (row.amount_usd, row.generation, row.basis, row.result_status) != (
            row.cost_usd,
            row.attempts,
            row.cost_basis,
            row.status,
        ):
            raise RuntimeError("Financial entry differs from its result")
        if terminal and (row.released is None or row.released != row.expected_release):
            raise RuntimeError("Incomplete terminal financial receipt")
        return True

    async def run_priced(self, stop: asyncio.Event, runtime: Runtime) -> None:
        while not stop.is_set():
            row = await self.candidate()
            if row is None:
                return
            if not isinstance(row, Candidate):
                await asyncio.sleep(min(row, 0.5))
                continue
            limiter_tokens = row.terms.limiter_tokens(row.input_tokens)
            permit = runtime.limiter.admit(self.job.org_id, row.terms.model, limiter_tokens)
            if not isinstance(permit, Permit):
                if permit > 60:
                    async with self._transaction() as (conn, target, now):
                        if target and target.experiment_status == "cancelling":
                            await self._finish_cancel(conn, target, now)
                        elif target:
                            await self.stop_cell(conn, target, now, "provider_limit_wait_too_long")
                    return
                await asyncio.sleep(min(permit, 0.5))
                continue
            dispatch = False
            try:
                send = await self.authorize(row, runtime)
                if not send:
                    return
                dispatch = send.key.status == "valid"
            finally:
                if not dispatch:
                    runtime.limiter.cancel(self.job.org_id, row.terms.model.model, permit)
            if not dispatch:
                verified = await self.verify_key(send, runtime)
                del send
                if not verified:
                    return
                continue
            start = monotonic()
            outcome = await runtime.adapter.complete(send.row.request, send.secret)
            runtime.limiter.settle(
                self.job.org_id,
                row.terms.model.model,
                permit,
                outcome.usage,
                outcome.rate_limits,
                rate_limited=isinstance(outcome, ProviderFailure) and outcome.status == 429,
            )
            latency = round((monotonic() - start) * 1000)
            if isinstance(outcome, CompletionResult) and self.specs:
                send = replace(
                    send,
                    verdicts=await self.evaluate(
                        row.expected, outcome.text, outcome.output_truncated
                    ),
                )
            try:
                await self.record_outcome(send, outcome, latency)
            except DBAPIError as exc:
                if not exc.connection_invalidated:
                    raise
                if not await self.receipt(send, outcome):
                    await self.record_outcome(send, outcome, latency)
        await self.requeue()
