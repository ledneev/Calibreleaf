"""HTTP admission, immutable identity and single-snapshot evaluation across roles."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from financial_support import Demo, configure_matrix, estimate_matrix, next_send
from financial_support import demo as demo
from sqlalchemy import text
from test_groq_completion import response_data
from test_matrix import assert_empty

from benchpress_api.providers.base import CompletionResult, ProviderFailure
from benchpress_api.services import checks
from benchpress_worker import evaluation
from benchpress_worker.fake import Answer
from benchpress_worker.runner import execute

from world import SET_ORG, World

pytestmark = pytest.mark.anyio
A = '{"a":"YES"}'
EXACT = {"kind": "exact", "expected_column": "answer"}
CONTAINS = {"kind": "contains", "expected_column": "needle"}
VALID = {"kind": "json_valid"}
SCHEMA = {"kind": "json_schema", "schema_text": '{"const":{"a":"YES"}}'}
ALL = [EXACT, CONTAINS, VALID, SCHEMA]
ROW = dict(q="question", answer=A, needle="YES")


def one(demo: Demo, *, fake: bool = False) -> dict[str, Any]:
    model = (
        {"provider": "fake", "model": "fake"}
        if fake
        else {"provider": "groq", "model": demo.body["model"]}
    )
    return dict(
        models=[model],
        prompt_version_ids=[demo.body["prompt_version_id"]],
        dataset_id=demo.body["dataset_id"],
        max_output_tokens=16,
    )


async def data(demo: Demo, items: list[dict[str, Any]]) -> str:
    dataset = await demo.client.post(
        demo.url.removesuffix("/experiments") + "/datasets",
        json={"name": str(uuid.uuid4()), "items": items},
        headers=demo.headers,
    )
    assert dataset.status_code == 201, dataset.text
    return dataset.json()["id"]


def launch_body(demo: Demo, selection: dict[str, Any]) -> dict[str, Any]:
    return dict(selection, id=demo.body["id"], name=demo.body["name"])


async def test_all_rows_preflight_both_paths_and_prohibited_prompt_inputs(demo: Demo) -> None:
    for invalid, reason in [
        ({}, "missing"),
        ({"answer": None}, "null"),
        ({"answer": 0}, "number"),
        ({"answer": True}, "boolean"),
        ({"answer": " \u2003"}, "blank"),
        ({"answer": "\u0301" * 257}, "combining_limit"),
    ]:
        ds = await data(demo, [ROW] * 64 + [dict(q="last", **invalid)])
        for fake in (False, True):
            selection = dict(one(demo, fake=fake), dataset_id=ds, checks=[EXACT])
            for endpoint, body in [(demo.url, launch_body(demo, selection))] + (
                [] if fake else [(demo.url + "/estimate", selection)]
            ):
                response = await demo.client.post(endpoint, json=body, headers=demo.headers)
                assert response.status_code == 422, response.text
                assert response.json() == {
                    "error": {"code": "invalid_expected_value", "reason": reason}
                }
    ds = await data(demo, [ROW])
    extra = await demo.client.post(
        demo.url.removesuffix("/experiments") + "/prompts",
        headers=demo.headers,
        json={"name": "Private", "user_template": "{{answer}}"},
    )
    assert extra.status_code == 201
    for fake in (False, True):
        selection = dict(one(demo, fake=fake), dataset_id=ds, checks=ALL)
        selection["prompt_version_ids"].append(extra.json()["version"]["id"])
        response = await demo.client.post(
            demo.url, json=launch_body(demo, selection), headers=demo.headers
        )
        assert response.status_code == 422
        assert response.json() == {"error": {"code": "invalid_check", "reason": "prompt_variable"}}
    await assert_empty(demo)


async def test_safe_check_errors_and_outer_bounds(demo: Demo) -> None:
    choice = one(demo)
    for endpoint, body in ((demo.url, launch_body(demo, choice)), (demo.url + "/estimate", choice)):
        for criteria, code in [
            ([EXACT], "check_column_missing"),
            ([VALID, VALID], "invalid_check"),
            ([dict(SCHEMA, schema_text='{"$ref":"canary"}')], "schema_keyword_not_allowed"),
            ([dict(SCHEMA, schema_text='{"type":"canary"}')], "invalid_schema"),
            ([dict(SCHEMA, schema_text='{"type":"canary","type":"null"}')], "invalid_schema"),
            ([dict(SCHEMA, schema_text="🔥" * 4097)], "schema_too_large"),
        ]:
            res = await demo.client.post(
                endpoint, json=dict(body, checks=criteria), headers=demo.headers
            )
            assert res.status_code == 422 and res.json()["error"]["code"] == code
            assert "canary" not in res.text
        malformed: list[Any] = [
            None,
            [{}],
            [{**VALID, "canary": "secret"}],
            [dict(SCHEMA, schema_text=4)],
            [dict(EXACT, expected_column=None)],
            [*ALL, VALID],
            [dict(kind="regex")],
        ]
        for invalid in malformed:
            res = await demo.client.post(
                endpoint, json=dict(body, checks=invalid), headers=demo.headers
            )
            assert res.status_code == 422 and "detail" in res.json() and "canary" not in res.text
        headers = {**demo.headers, "content-type": "application/json"}
        duplicate = json.dumps(body)[:-1] + ',"checks":[],"checks":[]}'
        res = await demo.client.post(endpoint, content=duplicate, headers=headers)
        assert res.status_code == 422

        async def oversized() -> AsyncIterator[bytes]:
            yield b" " * 65536
            yield b"{}"

        for extra in ({}, {"content-length": "2"}):
            res = await demo.client.post(
                endpoint, content=oversized(), headers={**headers, **extra}
            )
            assert res.status_code == 413

        async def forbidden() -> AsyncIterator[bytes]:
            raise AssertionError("Unauthorized body consumed")
            yield b"{}"

        res = await demo.client.post(
            endpoint, content=forbidden(), headers={"content-type": "application/json"}
        )
        assert res.status_code == 403
        assert (
            await demo.client.post(
                endpoint, json=dict(demo.body, checks=[VALID]), headers=demo.headers
            )
        ).status_code == 422
    demo.settings.max_checks_per_experiment = 0
    res = await demo.client.post(
        demo.url + "/estimate", json=dict(choice, checks=[VALID]), headers=demo.headers
    )
    assert res.status_code == 422 and res.json()["error"]["code"] == "invalid_check"
    await assert_empty(demo)


@pytest.mark.parametrize("fake", [True, False])
async def test_concurrent_different_checks_and_same_uuid(
    demo: Demo, everyone: World, fake: bool
) -> None:
    old_scalar = demo.body.copy()
    selection = one(demo, fake=fake)
    bodies: list[dict[str, Any]] = []
    for criteria in [[VALID, SCHEMA], [SCHEMA, VALID]]:
        candidate = dict(selection, checks=criteria)
        if not fake:
            await estimate_matrix(demo, candidate)
            bodies.append(demo.body.copy())
        else:
            bodies.append(launch_body(demo, candidate))
    results = await asyncio.gather(
        *[demo.client.post(demo.url, json=b, headers=demo.headers) for b in bodies]
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    i = next(i for i, r in enumerate(results) if r.status_code == 201)
    run = results[i].json()
    assert run["checks"] == [dict(position=j, spec=c) for j, c in enumerate(bodies[i]["checks"], 1)]
    assert run["check_profile"]["version"] == 1
    assert run["cell"]["quality"]["not_evaluated"] == 1 and run["cell"]["quality"]["passed"] == 0
    assert (await demo.client.get(demo.experiment)).json() == run
    assert (
        await demo.client.get(demo.experiment.replace(str(demo.org), str(everyone.org_b)))
    ).status_code == 404
    assert (
        await demo.client.get(demo.experiment + "/results?cell_id=" + str(uuid.uuid4()))
    ).status_code == 404
    before = await demo.ledger()
    assert sum(r[0] == "reserve" for r in before) == int(not fake)
    demo.settings.max_checks_per_experiment = 0
    demo.settings.groq_launch_enabled = False
    for body in [
        dict(bodies[i], checks=[]),
        old_scalar,
        bodies[1 - i],
        dict(bodies[i], checks=[dict(SCHEMA, schema_text="{}")]),
    ]:
        res = await demo.client.post(demo.url, json=body, headers=demo.headers)
        assert res.status_code == 409, res.text
    res = await demo.client.post(
        demo.url, json=dict(bodies[i], name="changed"), headers=demo.headers
    )
    assert res.status_code == 200 and res.json() == run
    assert await demo.ledger() == before
    stopped = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
    assert stopped.json()["cell"]["quality"] == run["cell"]["quality"]
    assert stopped.json()["unstarted_rows"] == 1 and stopped.json()["open_reservations"] == 0
    assert (await demo.client.get(demo.experiment + "/results")).json()["items"] == []
    assert demo.methods == ["GET"]


async def test_quote_checks_exact_text_and_profile_without_changing_money(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    selection["dataset_id"] = await data(demo, [ROW] * 65)
    original = await estimate_matrix(demo, selection)
    assert await estimate_matrix(demo, dict(selection, checks=[])) == original
    calls = 0
    validate = checks.validate_expected

    def counted(*args: Any) -> None:
        nonlocal calls
        calls += 1
        validate(*args)

    monkeypatch.setattr(checks, "validate_expected", counted)
    quote = await estimate_matrix(demo, dict(selection, checks=ALL))
    assert calls == 65
    launch = demo.body.copy()
    assert original == {**quote, "fingerprint": original["fingerprint"]}
    hashes = {quote["fingerprint"], original["fingerprint"]}
    for change in (ALL[::-1], [*ALL[:3], dict(SCHEMA, schema_text=" " + SCHEMA["schema_text"])]):
        alt = await estimate_matrix(demo, dict(selection, checks=change))
        hashes.add(alt["fingerprint"])
        assert (
            await demo.client.post(demo.url, headers=demo.headers, json=dict(launch, checks=change))
        ).status_code == 409
    demo.settings.json_check_max_bytes -= 1
    hashes.add((await estimate_matrix(demo, dict(selection, checks=ALL)))["fingerprint"])
    assert len(hashes) == 5
    assert (await demo.client.post(demo.url, headers=demo.headers, json=launch)).status_code == 409
    await assert_empty(demo)
    run = await demo.launch()
    assert run["check_profile"]["json_check_max_bytes"] == 65535
    assert run["total"] == 260
    assert Decimal(run["reserved_usd"]) == Decimal(original["nominal_reserve_usd"])
    assert "checks" not in await demo.history()


async def test_fake_quality_rows_and_legacy_na(demo: Demo) -> None:
    ds = await data(demo, [dict(q="one", answer="ECHO: ONE"), dict(q="two", answer="false")])
    selection = dict(one(demo, fake=True), dataset_id=ds, checks=[EXACT])
    demo.body = launch_body(demo, selection)
    await demo.launch()
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake)
    pages = [
        (await demo.client.get(demo.experiment + f"/results?limit=1&offset={i}")).json()
        for i in range(2)
    ]
    assert pages[0]["experiment"] == pages[1]["experiment"]
    run = pages[0]["experiment"]
    assert (
        pages[0]["latencies"]
        == pages[1]["latencies"]
        == [
            dict(
                cell_id=run["cell"]["id"],
                observed=2,
                p50_ms=min(page["items"][0]["latency_ms"] for page in pages),
            )
        ]
    )
    assert run["status"] == "completed"
    assert run["cell"]["quality"] == dict(
        planned=2,
        evaluated=2,
        passed=1,
        failed=1,
        not_evaluated=0,
        evaluator_error_rows=0,
        limit_rows=0,
        incomplete_rows=0,
    )
    for page, state, code in zip(
        pages, ["passed", "failed"], [None, "exact_mismatch"], strict=True
    ):
        (item,) = page["items"]
        assert item["evaluation_state"] == state and item["status"] == "succeeded"
        assert item["check_results"] == [dict(position=1, passed=code is None, detail_code=code)]
    demo.body = dict(
        id=str(uuid.uuid4()),
        name="Legacy",
        model="fake",
        provider="fake",
        dataset_id=ds,
        prompt_version_id=selection["prompt_version_ids"][0],
        max_output_tokens=16,
    )
    await demo.launch()
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake)
    page = (await demo.client.get(demo.experiment + "/results")).json()
    assert page["experiment"]["checks"] == [] and page["experiment"]["check_profile"] is None
    assert page["experiment"]["cell"]["quality"] is None
    assert page["items"][0]["check_results"] == [] and page["items"][0]["evaluation_state"] is None
    assert [r[0] for r in await demo.ledger()] == ["pool_set"]
    assert demo.methods == ["GET"]


async def test_priced_partial_coverage_and_no_effect_on_execution_or_cost(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = await data(demo, [ROW] * 5)
    await estimate_matrix(demo, dict(one(demo), dataset_id=ds, checks=ALL))
    await demo.launch()
    missing = response_data()
    del missing["choices"]

    async def lost(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("offline", request=request)

    demo.reply.extend(
        [
            httpx2.Response(200, json=response_data(content=A)),
            httpx2.Response(200, json=response_data(content="", reason="length")),
            httpx2.Response(200, json=missing),
            lost,
            httpx2.Response(200, json=response_data(content=A)),
        ]
    )
    evaluate = evaluation.Evaluator.evaluate
    calls = 0

    def broken(*args: Any) -> tuple[evaluation.Verdict, ...]:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("private-canary")
        return evaluate(*args)

    monkeypatch.setattr(evaluation.Evaluator, "evaluate", broken)
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    page = await demo.client.get(demo.experiment + "/results")
    assert "private-canary" not in page.text
    run, items = page.json()["experiment"], page.json()["items"]
    assert [r["status"] for r in items] == [
        "succeeded",
        "succeeded",
        "failed",
        "unknown",
        "succeeded",
    ]
    assert run["status"] == "completed_with_errors" and run["open_reservations"] == 0
    durations = sorted(r["latency_ms"] for r in items if r["status"] == "succeeded")
    assert page.json()["latencies"] == [
        dict(cell_id=run["cell"]["id"], observed=3, p50_ms=durations[1])
    ]
    assert run["cell"]["quality"] == dict(
        planned=5,
        evaluated=2,
        passed=1,
        failed=1,
        not_evaluated=3,
        evaluator_error_rows=1,
        limit_rows=0,
        incomplete_rows=0,
    )
    assert [r["evaluation_state"] for r in items] == ["passed", "failed"] + ["not_evaluated"] * 3
    assert [v["passed"] for r in items for v in r["check_results"]] == [True] * 4 + [False] * 4 + [
        None
    ] * 4
    assert [v["detail_code"] for v in items[1]["check_results"]] == ["empty_output"] * 2 + [
        "json_invalid"
    ] * 2
    assert calls == 3 and demo.methods == ["GET"] + ["POST"] * 5
    actuals = [r[3] for r in await demo.ledger() if r[0] == "actual"]
    assert sorted(actuals) == ["estimated"] + ["measured"] * 4
    assert run["cost"] == (await demo.history())["cost"]
    replay = await demo.client.post(demo.url, headers=demo.headers, json=demo.body)
    assert replay.status_code == 200 and replay.json() == run and calls == 3


@pytest.mark.parametrize("cap", [8, 16384])
async def test_storage_prefix_is_not_the_input_to_any_check(demo: Demo, cap: int) -> None:
    demo.settings.stored_output_max_bytes = cap
    ds = await data(demo, [ROW, ROW])
    await estimate_matrix(demo, dict(one(demo), dataset_id=ds, checks=ALL))
    await demo.launch()
    accepted = " " * (cap - 8) + A
    rejected = "null".ljust(cap) + "!"
    for answer in (accepted, rejected):
        demo.reply.append(httpx2.Response(200, json=response_data(content=answer, reason="length")))
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    page = (await demo.client.get(demo.experiment + "/results")).json()
    first, second = page["items"]
    assert first["output_text"] == accepted[:cap] and second["output_text"] == rejected[:cap]
    with pytest.raises(json.JSONDecodeError):
        json.loads(first["output_text"])
    assert json.loads(second["output_text"]) is None
    assert first["output_truncated"] and second["output_truncated"]
    assert [v["passed"] for v in first["check_results"]] == [True] * 4
    assert [v["detail_code"] for v in second["check_results"]] == [
        "exact_mismatch",
        "not_contained",
        "json_invalid",
        "json_invalid",
    ]
    assert page["experiment"]["status"] == "completed" and demo.methods == ["GET", "POST", "POST"]


async def test_partial_evaluator_error_and_limit_dominate_a_false_outcome(
    demo: Demo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ds = await data(demo, [ROW, ROW])
    await estimate_matrix(demo, dict(one(demo), dataset_id=ds, checks=ALL))
    await demo.launch()

    def broken(*args: Any) -> None:
        raise RuntimeError("untrusted")

    monkeypatch.setattr(evaluation, "matches_schema", broken)
    for value in ("null", "\u0301" * 257):
        demo.reply.append(httpx2.Response(200, json=response_data(content=value)))
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    page = (await demo.client.get(demo.experiment + "/results")).json()
    run = page["experiment"]
    assert run["status"] == "completed" and run["counts"]["succeeded"] == 2
    assert run["cell"]["quality"] == dict(
        planned=2,
        evaluated=0,
        passed=0,
        failed=0,
        not_evaluated=2,
        evaluator_error_rows=1,
        limit_rows=1,
        incomplete_rows=0,
    )
    assert [r["evaluation_state"] for r in page["items"]] == ["not_evaluated"] * 2
    assert [[v["detail_code"] for v in r["check_results"]] for r in page["items"]] == [
        ["exact_mismatch", "not_contained", None, "evaluator_error"],
        ["evaluation_limit", "not_contained", "json_invalid", "json_invalid"],
    ]
    assert demo.methods == ["GET", "POST", "POST"]


async def test_latency_uses_successful_results_even_when_evaluation_failed(demo: Demo) -> None:
    ds = await data(demo, [ROW] * 3)
    await estimate_matrix(demo, dict(one(demo), dataset_id=ds, checks=[VALID]))
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    before = (await demo.client.get(demo.experiment + "/results")).json()
    assert before["latencies"] == [
        dict(cell_id=before["selected_cell_id"], observed=0, p50_ms=None)
    ]
    first = await next_send(demo, worker)
    await worker.record_outcome(first, ProviderFailure("provider_unreachable"), 700)
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text(
                "UPDATE results SET next_attempt_at=clock_timestamp() WHERE org_id=:org AND id=:id"
            ),
            {"org": demo.org, "id": first.row.id},
        )
    for i, duration in enumerate((0, 10, 90)):
        send = await next_send(demo, worker)
        if i == 0:
            assert send.row.id == first.row.id and send.row.attempts == 1
        demo.reply.append(httpx2.Response(200, json=response_data(content=A if i < 2 else "bad")))
        output = await demo.runtime.adapter.complete(send.row.request, send.secret)
        assert isinstance(output, CompletionResult)
        verdicts = (
            (evaluation.ERROR,)
            if i == 1
            else await worker.evaluate(send.row.expected, output.text, False)
        )
        await worker.record_outcome(replace(send, verdicts=verdicts), output, duration)
        snapshot = (await demo.client.get(demo.experiment + "/results?limit=1")).json()
        assert snapshot["experiment"]["cell"]["counts"]["succeeded"] == i + 1
        assert snapshot["latencies"] == [
            dict(cell_id=snapshot["selected_cell_id"], observed=i + 1, p50_ms=(0, 0, 10)[i])
        ]
    page = (await demo.client.get(demo.experiment + "/results")).json()
    assert [r["attempts"] for r in page["items"]] == [2, 1, 1]
    assert [r["evaluation_state"] for r in page["items"]] == ["passed", "not_evaluated", "failed"]
    q = page["experiment"]["cell"]["quality"]
    assert (q["passed"], q["evaluated"], q["evaluator_error_rows"]) == (1, 2, 1)
    assert page["experiment"]["status"] == "completed"
    assert page["latencies"] == [dict(cell_id=page["selected_cell_id"], observed=3, p50_ms=10)]
    assert len([r for r in await demo.ledger() if r[0] == "actual"]) == 3


async def test_latency_is_independent_of_selected_cell_and_page(demo: Demo) -> None:
    ds = await data(demo, [ROW] * 101)
    selection = dict(one(demo, fake=True), dataset_id=ds, checks=[VALID])
    other = await demo.client.post(
        demo.url.removesuffix("/experiments") + "/prompts",
        headers=demo.headers,
        json={"name": "Another", "user_template": "other {{q}}"},
    )
    assert other.status_code == 201
    selection["prompt_version_ids"] = [
        demo.body["prompt_version_id"],
        other.json()["version"]["id"],
    ]
    demo.body = launch_body(demo, selection)
    await demo.launch()
    expected: dict[str, int] = {}
    for i in range(2):
        worker = await demo.take()
        assert await worker.initialize()
        expected[str(worker.job.cell_id)] = 900 if i == 0 else 10
        for position in range(101):
            call = await worker.next_call()
            assert call
            ms = (1 if position < 50 else 900) if i == 0 else 10
            await worker.finish_fake(call, Answer(A, False, 1, 1, "stop"), ms)
        assert await worker.next_call() is None
    for target in expected:
        for offset, n in [(0, 50), (50, 50), (100, 1), (150, 0)]:
            response = await demo.client.get(
                demo.experiment + f"/results?cell_id={target}&offset={offset}"
            )
            page = response.json()
            assert page["selected_cell_id"] == target and len(page["items"]) == n
            assert len(page["latencies"]) == 2
            assert {s["cell_id"]: s["p50_ms"] for s in page["latencies"]} == expected
            assert all(s["observed"] == 101 for s in page["latencies"])
            assert page["experiment"]["status"] == "completed"
    assert demo.methods == ["GET"]
