"""Manual comparison with Groq. Pull prints a candidate for review."""

import argparse
import getpass
import os
import sys
import warnings
from datetime import UTC, datetime
from typing import TextIO

import anyio
from pydantic import SecretStr, ValidationError

from benchpress_api.providers.base import ProviderFailure
from benchpress_api.providers.groq import MODELS_URL, PriceLookupFailure, open_groq
from benchpress_api.run_settings import load_run_settings
from benchpress_api.services.pricing import PriceSnapshot, groq_prices, load_price_snapshot


def _read_key() -> SecretStr:
    key = os.environ.get("GROQ_API_KEY")
    if key is None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = getpass.getpass("Groq API key: ")
    return SecretStr(key)


async def prices_command(
    args: argparse.Namespace, *, stdout: TextIO | None = None, stderr: TextIO | None = None
) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        reviewed = (
            PriceSnapshot.model_validate_json(await anyio.Path(args.snapshot).read_bytes())
            if args.snapshot
            else load_price_snapshot()
        )
        settings = load_run_settings()
    except (OSError, ValidationError):
        print("error: invalid price snapshot or configuration", file=err)
        return 1
    if not reviewed.models:
        print("error: select models in a reviewed snapshot before comparing prices", file=err)
        return 1
    try:
        key = _read_key()
    except (getpass.GetPassWarning, EOFError, OSError):
        print("error: provide GROQ_API_KEY or use a terminal with no-echo input", file=err)
        return 1
    if not key.get_secret_value().strip():
        print("error: Groq API key is empty (empty_api_key)", file=err)
        return 1
    models = {entry.model for entry in reviewed.models}
    async with open_groq(settings) as adapter:
        remote = await adapter.model_prices(key, models)
    if isinstance(remote, (ProviderFailure, PriceLookupFailure)):
        details = [remote.code]
        if isinstance(remote, PriceLookupFailure) and remote.phase is not None:
            details.append(remote.phase)
        if remote.status is not None:
            details.append(f"HTTP {remote.status}")
        print(f"error: Groq price lookup failed ({', '.join(details)})", file=err)
        return 1
    if set(remote) != models:
        print("error: at least one selected model is absent from Groq", file=err)
        return 1
    if args.prices_action == "check" and any(data is None for data in remote.values()):
        print("error: Groq price lookup failed (pricing_fields_missing, HTTP 200)", file=err)
        return 1
    try:
        values = {model: groq_prices(data) for model, data in remote.items()}
    except ValidationError:
        print("error: Groq returned invalid prices", file=err)
        return 1
    changed = any(values[entry.model] != entry.prices for entry in reviewed.models)
    if args.prices_action == "check":
        if changed:
            print("error: Groq prices differ from the snapshot", file=err)
            return 1
        print(f"price snapshot version {reviewed.version} matches Groq", file=out)
        return 0
    if changed:
        observed_at = datetime.now(UTC).date()
        try:
            reviewed = PriceSnapshot(
                version=reviewed.version + 1,
                models=tuple(
                    entry.model_copy(
                        update={
                            "prices": values[entry.model],
                            "verified_at": observed_at,
                            "source_url": MODELS_URL,
                        }
                    )
                    if values[entry.model] != entry.prices
                    else entry
                    for entry in reviewed.models
                ),
            )
        except ValidationError:
            print("error: price snapshot version exceeds the allowed range", file=err)
            return 1
        print("candidate only: review the observed rates against the model documentation", file=err)
    print(reviewed.model_dump_json(indent=2), file=out)
    return 0
