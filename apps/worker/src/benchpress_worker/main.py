import argparse
import asyncio
import logging
import signal

from pydantic import ValidationError
from sqlalchemy import text

from benchpress_api.db import assert_role_subject_to_rls, create_engine
from benchpress_api.providers.groq import open_groq
from benchpress_api.run_settings import RunSettings, load_run_settings
from benchpress_api.security.key_cipher import load_key_cipher
from benchpress_worker.fake import Fake
from benchpress_worker.financial import Runtime
from benchpress_worker.runner import serve
from benchpress_worker.settings import WORKER_ROLE, WorkerSettings, load_worker_settings

logger = logging.getLogger(__name__)


async def _serve(settings: WorkerSettings, run_settings: RunSettings) -> None:
    engine = create_engine(
        settings.worker_database_url.get_secret_value(),
        pool_size=run_settings.worker_concurrency * 2 + 1,
        max_overflow=0,
    )
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def request_stop(_signum: int, _frame: object) -> None:
        loop.call_soon_threadsafe(stop.set)

    signals = (signal.SIGINT, signal.SIGTERM)
    previous = {sig: signal.signal(sig, request_stop) for sig in signals}
    try:
        await assert_role_subject_to_rls(engine)
        async with engine.connect() as conn:
            if await conn.scalar(text("SELECT current_user")) != WORKER_ROLE:
                raise RuntimeError("Wrong database role for worker")
        cipher = load_key_cipher(settings.environment)
        async with open_groq(run_settings) as adapter:
            await serve(
                engine,
                run_settings,
                Fake(settings.environment, run_settings),
                stop,
                Runtime(adapter, cipher),
            )
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(prog="benchpress-worker", description="Run BenchPress jobs")
    parser.parse_args()
    try:
        settings = load_worker_settings()
        run_settings = load_run_settings()
    except ValidationError as error:
        for issue in error.errors(include_url=False, include_context=False, include_input=False):
            logger.error("Invalid worker configuration %s: %s", issue["loc"], issue["msg"])
        return 2
    try:
        asyncio.run(_serve(settings, run_settings))
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        # Connection and driver errors can contain credentials or tenant data.
        logger.error("Worker stopped (%s)", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
