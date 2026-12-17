"""Fenced cells share committed authorization limits, never their money."""

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from financial_support import (
    Demo,
    configure_matrix,
    deliver,
    estimate_matrix,
    expire,
    last_slot,
    next_send,
)
from financial_support import demo as demo
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine
from test_groq_completion import response_data

from benchpress_api.providers.base import CompletionResult, ProviderFailure
from benchpress_worker.execution import LeaseLost
from benchpress_worker.financial import Candidate, FinancialExecution, Send
from benchpress_worker.queue import claim
from benchpress_worker.runner import execute

from world import SET_ORG, sign_in

pytestmark = pytest.mark.anyio


async def matrix(demo: Demo, patch: pytest.MonkeyPatch, *, checked: bool = False) -> dict[str, Any]:
    selection = await configure_matrix(demo, patch)
    if checked:
        selection["checks"] = [{"kind": "json_valid"}, {"kind": "json_schema", "schema_text": "{}"}]
    quote = await estimate_matrix(demo, selection)
    assert quote["cell_count"] == 4
    await demo.launch()
    return quote


async def check_coverage(demo: Demo, view: dict[str, Any], evaluated: int) -> None:
    for cell in view["cells"]:
        quality = cell["quality"]
        assert quality["evaluated"] == cell["counts"]["succeeded"]
        assert quality["passed"] + quality["failed"] == quality["evaluated"]
        assert quality["not_evaluated"] == view["dataset_rows"] - quality["evaluated"]
    assert sum(c["quality"]["evaluated"] for c in view["cells"]) == evaluated
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        assert await conn.scalar(text("select count(*) from check_results")) == 2 * evaluated


async def run_next(demo: Demo) -> None:
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)


async def detail(demo: Demo) -> dict[str, Any]:
    response = await demo.client.get(demo.experiment)
    assert response.status_code == 200
    view = response.json()
    history = await demo.history()
    for field in ("status", "cost", "resolved_rows", "unstarted_rows", "open_reservations"):
        assert history[field] == view[field], field
    return view


async def cancel(demo: Demo) -> dict[str, Any]:
    response = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def check_closed(demo: Demo, actuals: int) -> None:
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        result = await conn.execute(
            text("""
            SELECT c.id, c.reserved_usd, count(*) FILTER(WHERE subtype='original') originals,
                coalesce(sum(amount_usd) FILTER(WHERE kind='actual'),0) actual,
                count(*) FILTER(WHERE kind='actual') n,
                count(*) FILTER(WHERE subtype='overrun') overruns,
                sum(amount_usd) FILTER(WHERE subtype='overrun') overrun,
                count(*) FILTER(WHERE kind='release') releases,
                sum(amount_usd) FILTER(WHERE kind='release') released
            FROM experiment_cells c JOIN budget_ledger l ON
                (l.org_id,l.experiment_id,l.cell_id,l.reservation_id)=
                (c.org_id,c.experiment_id,c.id,c.reservation_id)
            WHERE c.org_id=:org AND c.experiment_id=:eid
            GROUP BY c.id
        """),
            {"org": demo.org, "eid": uuid.UUID(demo.body["id"])},
        )
        rows = result.all()
        assert len(rows) == 4 and sum(r.n for r in rows) == actuals
        for r in rows:
            assert r.originals == r.releases == 1
            over = max(0, r.actual - r.reserved_usd)
            assert r.overruns == int(over > 0) and (r.overrun or 0) == over
            assert r.released == r.reserved_usd + over - r.actual
        assert not await conn.scalar(
            text("""
            SELECT count(*) FROM budget_ledger l LEFT JOIN results r ON
            (l.org_id,l.cell_id,l.result_id,l.generation,l.basis,l.amount_usd,l.result_status)=
            (r.org_id,r.cell_id,r.id,r.attempts,r.cost_basis,r.cost_usd,r.status)
            WHERE l.org_id=:org AND l.kind='actual' AND r.id IS NULL
        """),
            {"org": demo.org},
        )
    assert not await claim(demo.worker, demo.settings)


@pytest.mark.parametrize("demo", [{"rows": 50}], indirect=True)
async def test_full_dataset_in_every_cell(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await matrix(demo, monkeypatch)
    await run_next(demo)
    partial = await detail(demo)
    assert partial["status"] == "running" and partial["finished_at"] is None
    assert partial["resolved_rows"] == 50 and partial["open_reservations"] == 3
    await asyncio.gather(run_next(demo), run_next(demo))
    await run_next(demo)
    end = await detail(demo)
    assert end["status"] == "completed" and end["finished_at"] is not None
    assert end["resolved_rows"] == end["total"] == end["counts"]["succeeded"] == 200
    assert end["open_reservations"] == end["unstarted_rows"] == 0
    assert Decimal(end["cost"]["nominal_usd"]) == Decimal("0.0048")
    assert Decimal(end["released_usd"]) == Decimal("0.1614")
    assert demo.methods == ["GET"] + ["POST"] * 200
    for cell in end["cells"]:
        page = (
            await demo.client.get(demo.experiment + "/results", params={"cell_id": cell["id"]})
        ).json()
        assert page["selected_cell_id"] == cell["id"] and cell["status"] == "completed"
        assert [r["item_idx"] for r in page["items"]] == list(range(50))
        assert {r["attempts"] for r in page["items"]} == {1}
        assert sum(Decimal(r["nominal_cost_usd"]) for r in page["items"]) == Decimal(
            cell["measured_usd"]
        )
    assert await cancel(demo) == end
    await check_closed(demo, 200)


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
@pytest.mark.parametrize("with_checks", [False, True])
async def test_mixed_stop_preserves_authorized_and_absent_positions(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, with_checks: bool
) -> None:
    await matrix(demo, monkeypatch, checked=with_checks)
    await run_next(demo)
    a, b = await demo.take(), await demo.take()
    assert await a.initialize() and await b.initialize()
    send_a, send_b = await asyncio.gather(next_send(demo, a), next_send(demo, b))
    assert (await cancel(demo))["status"] == "cancelling"
    assert (await cancel(demo))["open_reservations"] == 3
    assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 409
    # Both POSTs were committed before Stop. One has a fatal measured overrun.
    payload = response_data()
    payload["usage"] = {"prompt_tokens": 20_000_000, "completion_tokens": 4}
    demo.reply.append(httpx2.Response(200, json=payload))
    await deliver(demo, a, send_a)
    await deliver(demo, b, send_b)
    view = await detail(demo)
    assert view["status"] == "cancelling" and view["open_reservations"] == 1
    assert Decimal((await demo.client.get(demo.budget_url)).json()["available_usd"]) < 0
    await run_next(demo)
    end = await detail(demo)
    assert end["status"] == "cancelled" and end["resolved_rows"] == 6 and end["unstarted_rows"] == 2
    assert sorted(c["status"] for c in end["cells"]) == [
        "cancelled",
        "cancelled",
        "completed",
        "failed",
    ]
    assert end["counts"]["not_run"] == end["counts"]["cancelled"] == 1
    assert end["counts"]["succeeded"] == 4
    assert demo.methods == ["GET"] + ["POST"] * 4
    if with_checks:
        await check_coverage(demo, end, 4)
    await check_closed(demo, 4)


@pytest.mark.parametrize("with_checks", [False, True])
async def test_lost_release_ack_and_takeover_with_live_sibling(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, with_checks: bool
) -> None:
    await matrix(demo, monkeypatch, checked=with_checks)
    a, b = await demo.take(), await demo.take()
    original = a.record_outcome
    calls = 0

    async def lose_ack(
        send: Send, outcome: CompletionResult | ProviderFailure, latency: int
    ) -> None:
        nonlocal calls
        calls += 1
        await original(send, outcome, latency)
        raise DBAPIError(None, None, ConnectionError("synthetic"), connection_invalidated=True)

    monkeypatch.setattr(a, "record_outcome", lose_ack)
    assert await b.initialize()
    stale = await next_send(demo, b)
    await execute(a, asyncio.Event(), a.fake, demo.runtime)
    assert calls == 1 and (await detail(demo))["open_reservations"] == 3
    await expire(demo, b.job.id)
    replacement = await demo.take()
    assert replacement.job.takeover and replacement.job.cell_id == b.job.cell_id
    await execute(replacement, asyncio.Event(), replacement.fake, demo.runtime)
    with pytest.raises(LeaseLost):
        await b.record_outcome(stale, ProviderFailure("outcome_unknown"), 1)
    await asyncio.gather(run_next(demo), run_next(demo))
    end = await detail(demo)
    assert end["status"] == "completed_with_errors" and end["counts"]["unknown"] == 1
    assert (
        end["cost"]["state"] == "mixed"
        and Decimal(end["cost"]["estimated_usd"]) == stale.row.estimate
    )
    assert demo.methods == ["GET", "POST", "POST", "POST"]
    if with_checks:
        await check_coverage(demo, end, 3)
    await check_closed(demo, 4)


@pytest.mark.parametrize("demo", [{"rows": 5000}], indirect=True)
@pytest.mark.parametrize("with_checks", [False, True])
async def test_last_slot_across_cells_and_restart(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, with_checks: bool
) -> None:
    owner = await sign_in(demo.client, "alice@example.com")
    assert (
        await demo.client.put(
            demo.budget_url,
            headers=owner,
            json={"amount_usd": "100", "operation_id": str(uuid.uuid4())},
        )
    ).status_code == 200
    demo.headers = await sign_in(demo.client, "carol@example.com")
    quote = await matrix(demo, monkeypatch, checked=with_checks)
    assert quote["base_calls"] == quote["max_calls"] == 20_000
    a, b = await last_slot(demo)
    first, second = await asyncio.gather(a.candidate(), b.candidate())
    assert isinstance(first, Candidate) and isinstance(second, Candidate)
    assert (first.attempts, second.attempts) == (1, 0)
    before = await debits(demo)
    assert sum(r[2] for r in before) == 19_999
    sends = await asyncio.gather(
        a.authorize(first, demo.runtime), b.authorize(second, demo.runtime)
    )
    assert sum(s is not None for s in sends) == 1
    winner = a if sends[0] else b
    committed = await debits(demo)
    assert sum(r[2] for r in committed) == 20_000
    assert sum(r[3] for r in committed) <= quote["max_tokens"]
    # Lose the ACK before dispatch. Takeover may settle the winner but never submit again.
    await expire(demo, winner.job.id)
    await run_next(demo)
    end = await detail(demo)
    assert end["status"] == "completed_with_errors"
    assert end["counts"]["unknown"] == end["counts"]["not_run"] == 1
    assert [c["error_code"] for c in end["cells"] if c["error_code"]] == ["cap_exhausted"]
    assert demo.methods == ["GET"]
    assert await debits(demo) == committed
    if with_checks:
        await check_coverage(demo, end, 0)
    await check_closed(demo, 1)


async def debits(demo: Demo) -> list[tuple[uuid.UUID, uuid.UUID, int, int]]:
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        result = await conn.execute(
            text("""
          SELECT c.id,r.id,r.attempts,
              coalesce(r.attempts::bigint*(r.estimated_input_tokens::bigint+c.max_output_tokens),0)
          FROM results r JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
          WHERE c.org_id=:org AND c.experiment_id=:eid ORDER BY c.id,r.id
        """),
            dict(org=demo.org, eid=uuid.UUID(demo.body["id"])),
        )
        return [(cell, row, calls, tokens) for cell, row, calls, tokens in result]


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_stop_before_two_authorizations(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await matrix(demo, monkeypatch)
    workers = [await demo.take(), await demo.take()]
    ready = asyncio.Barrier(3)
    release = asyncio.Event()

    async def dispatch(w: FinancialExecution) -> None:
        assert await w.initialize()
        candidate = await w.candidate()
        assert isinstance(candidate, Candidate)
        await ready.wait()
        await release.wait()
        assert await w.authorize(candidate, demo.runtime) is None

    async with asyncio.timeout(20), asyncio.TaskGroup() as group:
        for w in workers:
            group.create_task(dispatch(w))
        await ready.wait()
        assert (await cancel(demo))["status"] == "cancelling"
        stopped = await debits(demo)
        assert len(stopped) == 4 and not sum(r[2] for r in stopped)
        # Negative control: even an extra committed slot without a POST fails this oracle.
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("""UPDATE results SET attempts=1,estimated_input_tokens=521,
                row_estimate_usd=0.000553 WHERE org_id=:org AND id=:id"""),
                {"org": demo.org, "id": stopped[0][1]},
            )
        assert await debits(demo) != stopped
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("""UPDATE results SET attempts=0,estimated_input_tokens=NULL,
                row_estimate_usd=NULL WHERE org_id=:org AND id=:id"""),
                {"org": demo.org, "id": stopped[0][1]},
            )
        release.set()
    await asyncio.gather(run_next(demo), run_next(demo))
    assert await debits(demo) == stopped
    end = await detail(demo)
    assert (
        end["status"] == "cancelled"
        and end["counts"]["running"] == 0
        and end["unstarted_rows"] == 4
    )
    assert demo.methods == ["GET"]
    await check_closed(demo, 0)


async def test_matrix_close_policy_checks_live_parent_claim_and_amount(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, app_engine: AsyncEngine
) -> None:
    await matrix(demo, monkeypatch)
    a, b = await demo.take(), await demo.take()
    assert await a.initialize()
    # An uninitialized sibling is still queued but the parent no longer is.
    async with app_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        actor = (await detail(demo))["created_by"]
        await conn.execute(text("SELECT set_config('app.user_id',:actor,true)"), {"actor": actor})
        with pytest.raises(ProgrammingError, match="row-level security"):
            await conn.execute(
                text("""
                INSERT INTO budget_ledger(org_id,kind,reservation_id,experiment_id,cell_id,
                    amount_usd,actor_user_id)
                SELECT org_id,'release',reservation_id,experiment_id,id,reserved_usd,:actor
                FROM experiment_cells WHERE org_id=:org AND id=:cell
            """),
                dict(actor=uuid.UUID(actor), org=demo.org, cell=b.job.cell_id),
            )
    assert await b.initialize()
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        for change in (
            "parent",
            "pending",
            "amount",
            "claim",
            "expired",
            "reservation",
            "ok",
            "lost_stop",
        ):
            async with conn.begin_nested() as sp:
                args = dict(
                    org=demo.org,
                    cell=a.job.cell_id,
                    sibling=b.job.cell_id,
                    job=str(b.job.id if change == "claim" else a.job.id),
                    token=str(a.job.token),
                    change=change,
                )
                await conn.execute(
                    text("""
                    SELECT set_config('app.claim_id',:job,true),
                        set_config('app.claim_token',:token,true)
                """),
                    args,
                )
                if change == "expired":
                    await conn.execute(
                        text("""
                        UPDATE job_queue SET lease_until=clock_timestamp()
                        WHERE org_id=:org AND cell_id=:cell
                    """),
                        args,
                    )
                if change != "pending":
                    await conn.execute(
                        text("""
                        UPDATE results SET status='cancelled',finished_at=clock_timestamp()
                        WHERE org_id=:org AND cell_id=:cell
                    """),
                        args,
                    )
                await conn.execute(
                    text("""
                    UPDATE experiment_cells SET status='cancelled',finished_at=clock_timestamp()
                    WHERE org_id=:org AND id=:cell
                """),
                    args,
                )
                if change == "parent":
                    await conn.execute(
                        text("""
                        UPDATE experiments SET status='cancelled',finished_at=clock_timestamp()
                        WHERE org_id=:org AND id=:eid
                    """),
                        {"org": demo.org, "eid": uuid.UUID(demo.body["id"])},
                    )
                elif change != "lost_stop":
                    await conn.execute(
                        text(
                            "UPDATE experiments SET status='cancelling' "
                            "WHERE org_id=:org AND id=:eid"
                        ),
                        {"org": demo.org, "eid": uuid.UUID(demo.body["id"])},
                    )
                release = text("""
                    INSERT INTO budget_ledger(org_id,kind,reservation_id,experiment_id,cell_id,
                        amount_usd)
                    SELECT c.org_id,'release',CASE WHEN :change='reservation'
                        THEN s.reservation_id ELSE c.reservation_id END,c.experiment_id,c.id,
                        c.reserved_usd+CASE WHEN :change='amount' THEN 0.000000000001 ELSE 0 END
                    FROM experiment_cells c JOIN experiment_cells s ON s.org_id=c.org_id
                        AND s.id=:sibling WHERE c.org_id=:org AND c.id=:cell
                """)
                if change == "ok":
                    assert (await conn.execute(release, args)).rowcount == 1
                with pytest.raises(ProgrammingError, match="row-level security"):
                    await conn.execute(release, args)
                await sp.rollback()
    assert (await detail(demo))["open_reservations"] == 4


@pytest.mark.parametrize("with_checks", [False, True])
async def test_claimed_queued_stop(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, with_checks: bool
) -> None:
    await matrix(demo, monkeypatch, checked=with_checks)
    a, b = await demo.take(), await demo.take()
    end = await cancel(demo)
    assert end["status"] == "cancelled" and end["unstarted_rows"] == 4
    assert not await a.initialize() and not await b.initialize()
    await run_next(demo)
    await run_next(demo)
    assert await detail(demo) == end
    if with_checks:
        await check_coverage(demo, end, 0)
    await check_closed(demo, 0)


async def test_initial_failure_does_not_finish_siblings(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    await matrix(demo, monkeypatch)
    worker = await demo.take()
    job = worker.job
    for _ in range(demo.settings.job_poison_after_lease_expiries):
        await expire(demo, job.id)
        worker = await demo.take()
        assert worker.job.id == job.id
    assert not await worker.initialize()
    partial = await detail(demo)
    assert partial["status"] == "running" and partial["open_reservations"] == 3
    assert partial["counts"]["not_run"] == 1
    await run_next(demo)
    await asyncio.gather(run_next(demo), run_next(demo))
    assert (await detail(demo))["status"] == "completed_with_errors"
    await check_closed(demo, 3)


@pytest.mark.parametrize("phase", ["limiter", "unverified", "requeued", "takeover", "shutdown"])
@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_stop_across_worker_boundaries(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    await matrix(demo, monkeypatch)
    a = await demo.take()
    assert await a.initialize()
    if phase == "unverified":
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("UPDATE provider_keys SET status='unverified' WHERE org_id=:org"),
                {"org": demo.org},
            )
    send = None
    if phase != "limiter":
        send = await next_send(demo, a)
    if phase == "requeued":
        assert send
        await a.record_outcome(send, ProviderFailure("provider_unreachable"), 1)
        await a.requeue()

    async def stop() -> list[tuple[uuid.UUID, uuid.UUID, int, int]]:
        assert (await cancel(demo))["status"] == "cancelling"
        return await debits(demo)

    if phase == "limiter":
        # Stop commits after reading a candidate but before handling a long limiter wait.
        original = a.candidate
        stopped: list[tuple[uuid.UUID, uuid.UUID, int, int]] = []

        async def hold_candidate() -> Candidate:
            row = await original()
            assert isinstance(row, Candidate)
            stopped.extend(await stop())
            return row

        monkeypatch.setattr(a, "candidate", hold_candidate)

        def long_wait(*_: object) -> float:
            return 61.0

        monkeypatch.setattr(demo.runtime.limiter, "admit", long_wait)
        await a.run_priced(asyncio.Event(), demo.runtime)
    else:
        stopped = await stop()
        assert send
        if phase == "takeover":
            await expire(demo, a.job.id)
            await run_next(demo)
            with pytest.raises(LeaseLost):
                await a.authorize(send.row, demo.runtime)
        elif phase == "shutdown":
            await a.requeue()
        elif phase == "unverified":
            assert not await a.verify_key(send, demo.runtime)
        else:
            await run_next(demo)
    assert len(stopped) == 2 and sum(r[2] for r in stopped) == int(
        phase not in ("limiter", "unverified")
    )
    for _ in range(3):
        assert await debits(demo) == stopped
        await run_next(demo)
    end = await detail(demo)
    assert await debits(demo) == stopped
    assert end["status"] == "cancelled" and not end["counts"]["running"]
    assert end["unstarted_rows"] == 6 and end["resolved_rows"] == 2
    assert demo.methods == (["GET", "GET"] if phase == "unverified" else ["GET"])
    await check_closed(demo, int(phase in ("takeover", "shutdown")))


@pytest.mark.parametrize("case", ["legacy", "missing", "different", "token_limit"])
async def test_durable_terms_and_legacy_snapshot(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    from benchpress_api.services.budget import ReservationTerms

    # Simulate persisted snapshots at the serialization boundary. The runtime catalog is intact.
    dump = ReservationTerms.model_dump

    def serialized(self: ReservationTerms, **kwargs: Any) -> dict[str, Any]:
        value = dump(self, **kwargs)
        if case == "legacy" or (case == "missing" and self.model.model == "offline-1"):
            for name in ("cell_count", "experiment_max_tokens", "experiment_max_calls"):
                del value[name]
        if case == "different" and self.model.model == "offline-1":
            value["experiment_max_calls"] -= 1
        if case == "token_limit":
            value["experiment_max_tokens"] = 539
        return value

    with monkeypatch.context() as patch:
        patch.setattr(ReservationTerms, "model_dump", serialized)
        if case == "legacy":
            await demo.launch()
        else:
            await matrix(demo, monkeypatch)
    await run_next(demo)
    if case == "legacy":
        view = await detail(demo)
        assert view["status"] == "completed" and view["cell"] == view["cells"][0]
        assert demo.methods == ["GET", "POST"]
        return
    for _ in range(3):
        await run_next(demo)
    view = await detail(demo)
    success = int(case == "token_limit")
    assert view["status"] == ("completed_with_errors" if success else "failed")
    assert view["counts"]["not_run"] == 4 - success
    assert sum(c["error_code"] == "cap_exhausted" for c in view["cells"]) == 4 - success
    assert demo.methods.count("POST") == success
    await check_closed(demo, success)


@pytest.mark.parametrize("demo", [{"rows": 51}], indirect=True)
async def test_local_matrix_quota_and_separate_pages(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    demo.body = {
        **selection,
        "id": demo.body["id"],
        "name": demo.body["name"],
        "models": [{"provider": "fake", "model": "fake"}],
        "max_output_tokens": 64,
    }
    demo.settings.org_storage_quota_bytes = 102 * demo.settings.stored_output_max_bytes - 1
    denied = await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    assert denied.json()["error"]["code"] == "storage_quota_exceeded"
    assert (await demo.client.get(demo.experiment)).status_code == 404
    demo.settings.org_storage_quota_bytes += 1
    launch = await demo.launch()
    assert launch["reserved_usd"] is None and launch["total"] == 102
    await asyncio.gather(run_next(demo), run_next(demo))
    result = await detail(demo)
    assert result["status"] == "completed" and result["resolved_rows"] == 102
    assert result["open_reservations"] == 0 and result["cost"]["state"] == "fake"
    for cell in result["cells"]:
        idx = selection["prompt_version_ids"].index(cell["prompt_version_id"])
        expected = "echo: " + "x" * (1 + idx * 2) + "question"
        for offset in (0, 50):
            page = (
                await demo.client.get(
                    demo.experiment + "/results",
                    params={"offset": offset, "limit": 50, "cell_id": cell["id"]},
                )
            ).json()
            assert page["selected_cell_id"] == cell["id"] and page["offset"] == offset
            assert [r["item_idx"] for r in page["items"]] == list(
                range(offset, min(51, offset + 50))
            )
            assert {r["output_text"] for r in page["items"]} == {expected}
    assert demo.methods == ["GET"]
    assert [r[0] for r in await demo.ledger()] == ["pool_set"]
    # Re-admit at the exact remaining capacity, including the completed UTF-8 output.
    demo.body["id"] = str(uuid.uuid4())
    used = 51 * (len("echo: xquestion") + len("echo: xxxquestion"))
    demo.settings.org_storage_quota_bytes += used - 1
    assert (
        await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    ).status_code == 409
    demo.settings.org_storage_quota_bytes += 1
    await demo.launch()
    assert (await cancel(demo))["unstarted_rows"] == 102


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_overrun_blocks_new_admission_but_preserves_sibling_reservations(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise a real deficit below the one-minute TPM window of the offline model.
    owner = await sign_in(demo.client, "alice@example.com")
    reduced = await demo.client.put(
        demo.budget_url,
        headers=owner,
        json={"operation_id": str(uuid.uuid4()), "amount_usd": "0.01"},
    )
    assert reduced.status_code == 200
    demo.headers = await sign_in(demo.client, "carol@example.com")
    await matrix(demo, monkeypatch)
    response = response_data()
    response["usage"] = {"prompt_tokens": 40_000, "completion_tokens": 4}
    demo.reply.append(httpx2.Response(200, json=response))
    await run_next(demo)
    partial = await detail(demo)
    assert partial["status"] == "running" and partial["open_reservations"] == 3
    (failed,) = [c for c in partial["cells"] if c["status"] == "failed"]
    assert failed["error_code"] == "budget_exhausted"
    assert Decimal(failed["released_usd"]) == 0 and Decimal(failed["overrun_usd"]) > Decimal("0.01")
    assert Decimal(partial["open_reserved_usd"]) == sum(
        Decimal(c["reserved_usd"]) for c in partial["cells"] if c != failed
    )
    owner = await sign_in(demo.client, "alice@example.com")
    purchase = {"operation_id": str(uuid.uuid4()), "amount_usd": "0.011"}
    updated = await demo.client.put(demo.budget_url, headers=owner, json=purchase)
    assert Decimal(updated.json()["summary"]["available_usd"]) < 0
    denied = await demo.client.post(
        demo.url, headers=owner, json={**demo.body, "id": str(uuid.uuid4())}
    )
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "budget_insufficient"
    await asyncio.gather(run_next(demo), run_next(demo))
    await run_next(demo)
    end = await detail(demo)
    assert end["status"] == "completed_with_errors" and end["open_reservations"] == 0
    assert end["counts"]["succeeded"] == 7 and end["counts"]["not_run"] == 1
    assert Decimal(end["overrun_usd"]) == Decimal(failed["overrun_usd"])
    assert demo.methods.count("POST") == 7
    await check_closed(demo, 7)
