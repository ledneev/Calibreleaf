import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from time import monotonic

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from benchpress_api.run_settings import RunSettings
from benchpress_worker.execution import Execution, LeaseLost
from benchpress_worker.fake import Answer, Call, Fake
from benchpress_worker.financial import FinancialExecution, Runtime
from benchpress_worker.queue import claim, cleanup, heartbeat

Invoke = Callable[[Call], Awaitable[Answer]]


async def _call_with_deadline(invoke: Invoke, call: Call, seconds: float) -> Answer | None:
    try:
        async with asyncio.timeout(seconds):
            return await invoke(call)
    except TimeoutError:
        return None


async def execute(
    execution: Execution, stop: asyncio.Event, invoke: Invoke, runtime: Runtime | None = None
) -> None:
    settings = execution.settings
    async with asyncio.TaskGroup() as tasks:
        stopping = tasks.create_task(stop.wait())
        try:
            if not stop.is_set() and await execution.initialize():
                if execution.priced:
                    if not isinstance(execution, FinancialExecution) or runtime is None:
                        raise RuntimeError("Missing financial worker runtime")

                    async def run_financial(worker: FinancialExecution, resources: Runtime) -> None:
                        try:
                            await worker.run_priced(stop, resources)
                        except LeaseLost:
                            return
                        except DBAPIError as exc:
                            # The database may have committed the authorization. Only takeover
                            # can reconcile this claim. Other in-flight jobs keep their leases.
                            if not exc.connection_invalidated:
                                raise

                    financial = tasks.create_task(run_financial(execution, runtime))
                    await asyncio.wait((financial, stopping), return_when=asyncio.FIRST_COMPLETED)
                    if not financial.done():
                        done, _ = await asyncio.wait(
                            (financial,), timeout=settings.worker_shutdown_grace_seconds
                        )
                        if not done:
                            financial.cancel()
                            with suppress(asyncio.CancelledError):
                                await financial
                            await execution.requeue()
                    return
                while not stop.is_set():
                    call = await execution.next_call()
                    if call is None:
                        return
                    started = monotonic()
                    pending = tasks.create_task(
                        _call_with_deadline(invoke, call.input, settings.fake_call_timeout_seconds)
                    )
                    await asyncio.wait((pending, stopping), return_when=asyncio.FIRST_COMPLETED)
                    if not pending.done():
                        done, _ = await asyncio.wait(
                            (pending,), timeout=settings.worker_shutdown_grace_seconds
                        )
                        if not done:
                            pending.cancel()
                            await execution.requeue()
                            return
                    answer = pending.result()
                    if answer is None and stop.is_set():
                        await execution.requeue()
                        return
                    await execution.finish_fake(call, answer, round((monotonic() - started) * 1000))
            if stop.is_set():
                await execution.requeue()
        except LeaseLost:
            return
        except DBAPIError as exc:
            # An ambiguous fake receipt or authorization ends this claim and its heartbeat.
            if not exc.connection_invalidated:
                raise
        finally:
            stopping.cancel()


async def _maintain_lease(execution: Execution) -> None:
    while True:
        await asyncio.sleep(execution.settings.job_heartbeat_seconds)
        if not await heartbeat(execution.engine, execution.job, execution.settings):
            return


async def _run_claim(
    execution: Execution, stop: asyncio.Event, runtime: Runtime | None = None
) -> None:
    async with asyncio.TaskGroup() as tasks:
        work = tasks.create_task(execute(execution, stop, execution.fake, runtime))
        lease = tasks.create_task(_maintain_lease(execution))
        _, waiting = await asyncio.wait((work, lease), return_when=asyncio.FIRST_COMPLETED)
        for task in waiting:
            task.cancel()


async def serve(
    engine: AsyncEngine,
    settings: RunSettings,
    fake: Fake,
    stop: asyncio.Event,
    runtime: Runtime | None = None,
) -> None:
    # One scheduler coordinates process slots. Independent worker processes coordinate
    # through PostgreSQL, including their heartbeats and per-organization limits.
    async with asyncio.TaskGroup() as tasks:
        active: set[asyncio.Task[None]] = set()
        while not stop.is_set():
            active = {task for task in active if not task.done()}
            if len(active) >= settings.worker_concurrency:
                await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
                continue
            job = await claim(engine, settings)
            if job is not None:
                active.add(
                    tasks.create_task(
                        _run_claim(FinancialExecution(engine, job, settings, fake), stop, runtime)
                    )
                )
                continue
            if not active and not stop.is_set():
                await cleanup(engine, settings)
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.job_poll_seconds)
