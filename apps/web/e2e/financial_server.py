"""Disposable browser fixture. The real API and worker share a synthetic provider setup."""

import asyncio
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url

from benchpress_api.cli import uvicorn_options
from benchpress_api.db import assert_role_subject_to_rls, create_engine
from benchpress_api.main import create_app
from benchpress_api.providers.groq import open_groq
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import models_catalog
from benchpress_api.services.pricing import Prices, PriceSnapshot
from benchpress_api.settings import load_settings
from benchpress_worker.fake import Fake
from benchpress_worker.financial import Runtime
from benchpress_worker.runner import serve
from benchpress_worker.settings import WORKER_ROLE, load_worker_settings

CANARY = "offline-only-financial-browser-key"
MODELS = "/openai/v1/models"
COMPLETION = "/openai/v1/chat/completions"


def local_network_only(event: str, args: tuple[Any, ...]) -> None:
    if event == "socket.connect" and args[1][0] not in {"127.0.0.1", "::1"}:
        raise RuntimeError("The financial browser fixture only permits loopback connections")
    if event == "socket.getaddrinfo" and args[0] not in {"127.0.0.1", "::1", "localhost", None}:
        raise RuntimeError("The financial browser fixture only permits loopback resolution")


def fixture_target(setting: str, user: str) -> tuple[str | None, int | None, str | None]:
    url = make_url(os.environ.get(setting, "postgresql+asyncpg://"))
    if (
        url.drivername != "postgresql+asyncpg"
        or url.host != "127.0.0.1"
        or url.database != "benchpress_financial_e2e"
        or url.username != user
        or url.query
    ):
        raise RuntimeError("The financial fixture requires a dedicated loopback database")
    return url.host, url.port, url.database


def setup(root: Path) -> RunSettings:
    if fixture_target("BENCHPRESS_DATABASE_URL", "benchpress_app") != fixture_target(
        "BENCHPRESS_WORKER_DATABASE_URL", WORKER_ROLE
    ):
        raise RuntimeError("The API and worker must use the same financial E2E database")
    sys.addaudithook(local_network_only)
    path = Path(__file__).parents[2] / "api/tests/fixtures/prices-synthetic.json"
    snapshot = PriceSnapshot.model_validate_json(path.read_bytes())
    # High synthetic limits keep the test under control of its gates.
    model = snapshot.models[0].model_copy(update={"rpm": 1000, "rpd": 100_000, "tpm": 100_000})

    def catalog() -> PriceSnapshot:
        if not (root / "matrix-ready").exists():
            return snapshot.model_copy(update={"models": (model,)})
        # Change only a price in the 1x1 stale-quote probe, keeping model ids and H.
        first = 3 if (root / "repriced").exists() and not (root / "restored").exists() else 1
        matrix = tuple(
            model.model_copy(
                update={
                    "model": f"offline-{index}",
                    "prices": Prices.model_validate(
                        {
                            "input_usd_per_token": f"0.00000{rate}",
                            "output_usd_per_token": f"0.00000{2 * rate}",
                        }
                    ),
                }
            )
            for index, rate in enumerate((first, 2), 1)
        )
        return snapshot.model_copy(update={"models": matrix})

    models_catalog.load_price_snapshot = catalog
    if not root.is_dir():
        raise RuntimeError("Missing disposable financial fixture directory")
    return RunSettings(groq_launch_enabled=False, worker_concurrency=2, job_poll_seconds=0.1)


async def sync_admission(root: Path, settings: RunSettings) -> None:
    while True:
        admission = root / "admission.json"
        if admission.exists():
            org, key, revision = json.loads(admission.read_text(encoding="utf-8"))
            settings.groq_free_revisions = frozenset(
                {(uuid.UUID(org), uuid.UUID(key), int(revision))}
            )
            settings.groq_launch_enabled = (
                not (root / "disabled").exists() or (root / "matrix-ready").exists()
            )
        await asyncio.sleep(0.05)


def transport(root: Path, *, worker: bool) -> httpx2.MockTransport:
    async def respond(request: httpx2.Request) -> httpx2.Response:
        if request.url.host != "api.groq.com" or request.url.scheme != "https":
            raise RuntimeError("Unexpected provider destination")
        if request.headers.get("Authorization") != "Bearer " + CANARY:
            raise RuntimeError("Unexpected provider credential in fixture")
        if request.method == "GET" and request.url.path == MODELS:
            with (root / "key-checks.txt").open("a", encoding="ascii") as output:
                output.write("worker\n" if worker else "api\n")
            return httpx2.Response(200, json={"data": []})
        if not worker or request.method != "POST" or request.url.path != COMPLETION:
            raise RuntimeError("Unexpected provider request")
        payload = json.loads(request.content)
        user: str = payload["messages"][-1]["content"]
        case = user.split()[0]
        answer = "Synthetic answer"
        if case == "TRADE" and (root / "trade-ready").exists():
            trade = re.fullmatch(r"TRADE 0([0-9])", user)
            if (
                not trade
                or payload["model"] not in {"offline-1", "offline-2"}
                or payload
                != {
                    "messages": [
                        {"role": "system", "content": ""},
                        {"role": "user", "content": user},
                    ],
                    "model": payload["model"],
                    "temperature": 0,
                    "max_completion_tokens": 16,
                    "stream": False,
                }
                or isinstance(payload["temperature"], bool)
                or payload["stream"] is not False
            ):
                raise RuntimeError("Unexpected trade-off request")
            model = int(payload["model"][-1])
            index = int(trade[1])
            with (root / "TRADE-positions.txt").open("a", encoding="ascii") as output:
                output.write(f"{model} 1 {index}\n")
            answer = '{"a":"YES"}' if index < (6 if model == 1 else 9) else '{"a":"NO"}'
        elif case in {"MATRIX", "CHECKS"} and (root / "matrix-ready").exists():
            match = re.fullmatch(case + r" (B )?([0-4][0-9])", user)
            if (
                not match
                or payload["model"] not in {"offline-1", "offline-2"}
                or payload["max_completion_tokens"] != 16
                or len(payload["messages"]) != 2
                or payload["messages"][0] != {"role": "system", "content": ""}
            ):
                raise RuntimeError("Unexpected synthetic matrix request")
            model = int(payload["model"][-1])
            variant = 2 if match[1] else 1
            index = int(match[2])
            if case == "CHECKS":
                expected = {
                    "messages": [
                        {"role": "system", "content": ""},
                        {
                            "role": "user",
                            "content": ("CHECKS " if variant == 1 else "CHECKS B ") + f"{index:02}",
                        },
                    ],
                    "model": f"offline-{model}",
                    "temperature": 0,
                    "max_completion_tokens": 16,
                    "stream": False,
                }
                if (
                    payload != expected
                    or payload["stream"] is not False
                    or isinstance(payload["temperature"], bool)
                    or any(
                        key in request.content
                        for key in (b"YES", b"expected", b"needle", b"schema", b"withheld")
                    )
                ):
                    raise RuntimeError("Unexpected synthetic evaluation payload")
                if (root / "checks-control").exists():
                    case = "CHECKS-BASE"
                elif (root / "checks-stop").exists():
                    case = "CHECKS-STOP"
            elif (root / "matrix-stop").exists():
                case = "MATRIX-STOP"
            with (root / (case + "-positions.txt")).open("a", encoding="ascii") as output:
                output.write(f"{model} {variant} {index}\n")
            answer = f"Model {model} · version {variant} · row {index + 1}"
            if case.startswith("CHECKS"):
                if index < 30 - 10 * (model - 1) - 5 * (variant - 1):
                    answer = '{"a":"YES"}'
                elif index < 35:
                    answer = '{"a": "YES"}'
                elif index < 40:
                    answer = '{"a":"NO"}'
                elif index < 45:
                    answer = "YES"
                else:
                    answer = ""
            if index == 1:
                async with asyncio.timeout(25):
                    while not (root / ("release-" + case)).exists():  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
        elif (
            case not in {"MEASURED", "UNKNOWN", "OVERRUN", "STOP", "BLOCKED", "RECOVERY"}
            or payload["model"] != "synthetic-model"
        ):
            raise RuntimeError("Unexpected synthetic scenario")
        with (root / "completion-events.txt").open("a", encoding="utf-8") as events:
            events.write(case + "\n")
        if case in {"MEASURED", "STOP", "UNKNOWN"} and user.endswith("second"):
            async with asyncio.timeout(25):
                # The signal is a file written by the separate Playwright process.
                while not (root / ("release-" + case)).exists():  # noqa: ASYNC110
                    await asyncio.sleep(0.05)
        if case == "UNKNOWN":
            raise httpx2.ReadTimeout("Synthetic indeterminate completion", request=request)
        usage = (
            {"prompt_tokens": 20_000_000, "completion_tokens": 4}
            if case == "OVERRUN"
            else {
                "prompt_tokens": 8,
                "completion_tokens": 4,
                "prompt_tokens_details": {"cached_tokens": 2},
                "completion_tokens_details": {"reasoning_tokens": 3},
            }
        )
        return httpx2.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": answer, "role": "assistant"},
                        "finish_reason": "stop" if answer else "length",
                    }
                ],
                "usage": usage,
                "x_groq": {"id": "offline-finance"},
            },
        )

    return httpx2.MockTransport(respond)


async def run_worker(root: Path, settings: RunSettings) -> None:
    worker = load_worker_settings()
    if worker.environment != "dev":
        raise RuntimeError("Only disposable dev settings may launch the financial fixture")
    engine = create_engine(worker.worker_database_url.get_secret_value())
    from benchpress_api.security.key_cipher import load_key_cipher

    sync = asyncio.create_task(sync_admission(root, settings))
    try:
        await assert_role_subject_to_rls(engine)
        async with engine.connect() as conn:
            if await conn.scalar(text("SELECT current_user")) != WORKER_ROLE:
                raise RuntimeError("The offline worker must use its RLS role")
        async with open_groq(settings, transport=transport(root, worker=True)) as adapter:
            (root / "worker-ready").touch()
            await serve(
                engine,
                settings,
                Fake("dev", settings),
                asyncio.Event(),
                Runtime(
                    adapter,
                    load_key_cipher(worker.environment),
                ),
            )
    finally:
        sync.cancel()
        with suppress(asyncio.CancelledError):
            await sync
        await engine.dispose()


def run_api(root: Path, run_settings: RunSettings) -> None:
    settings = load_settings()
    if settings.environment != "dev":
        raise RuntimeError("Only disposable dev settings may launch the financial fixture")
    app = create_app(settings, run_settings, provider_transport=transport(root, worker=False))
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def fixture_lifespan(application: FastAPI) -> AsyncGenerator[None]:
        async with lifespan(application):
            worker = await asyncio.to_thread(subprocess.Popen, [sys.executable, __file__, "worker"])
            sync = asyncio.create_task(sync_admission(root, run_settings))
            try:
                async with asyncio.timeout(20):
                    while not (root / "worker-ready").exists():
                        if worker.poll() is not None:
                            raise RuntimeError("The financial worker exited before readiness")
                        await asyncio.sleep(0.05)
                yield
            finally:
                sync.cancel()
                with suppress(asyncio.CancelledError):
                    await sync
                if worker.poll() is None:
                    worker.terminate()
                    await asyncio.to_thread(worker.wait, timeout=10)

    app.router.lifespan_context = fixture_lifespan
    options = uvicorn_options(
        host="127.0.0.1", port=int(os.environ.get("BENCHPRESS_WEB_API_PORT", "8000")), reload=False
    )
    options.update(app=app, factory=False)
    uvicorn.run(**options)


if __name__ == "__main__":
    fixture = Path(os.environ["FINANCE_E2E_DIR"])
    config = setup(fixture)
    if sys.argv[1:] == ["worker"]:
        asyncio.run(run_worker(fixture, config))
    else:
        run_api(fixture, config)
