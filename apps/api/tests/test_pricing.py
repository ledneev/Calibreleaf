import json
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from pydantic import ValidationError

from benchpress_api.providers.base import Usage
from benchpress_api.services.models_catalog import available_models, find
from benchpress_api.services.pricing import Prices, PriceSnapshot, load_price_snapshot

FIXTURE = Path(__file__).with_name("fixtures") / "prices-synthetic.json"


def test_snapshot_is_packaged_and_groq_remains_unavailable() -> None:
    assert load_price_snapshot().models == ()
    for environment in ("dev", "prod"):
        assert all(spec.provider != "groq" for spec in available_models(environment))
        assert find(environment, "groq", "synthetic-model") is None


def test_nominal_cost_is_exact_even_with_low_ambient_precision() -> None:
    snapshot = PriceSnapshot.model_validate_json(FIXTURE.read_bytes())
    (model,) = snapshot.models
    rates = model.prices
    with localcontext(prec=2):
        assert rates.usage_cost(Usage(1, 0)) == Decimal("0.000000075")
        assert rates.usage_cost(Usage(1, 0, cached_input_tokens=1)) == Decimal("0.0000000375")
        assert rates.usage_cost(Usage(4, 2, 1, 2)) == Decimal("0.0000008625")
        assert rates.upper_cost(4, 2) == Decimal("0.000000900000")
        assert rates.usage_cost(Usage(4, 2)) == rates.upper_cost(4, 2)
    assert PriceSnapshot.model_validate_json(snapshot.model_dump_json()) == snapshot


@pytest.mark.parametrize(
    "value", [True, 0.000001, "-0.01", "NaN", "Infinity", "0.01", "1e-13", " 0.0001"]
)
def test_invalid_prices(value: object) -> None:
    with pytest.raises(ValidationError):
        Prices.model_validate({"input_usd_per_token": value, "output_usd_per_token": "0"})


def test_overflow_missing_prices_and_unsupported_cache_tariff() -> None:
    with pytest.raises(ValidationError):
        Prices.model_validate(
            {
                "input_usd_per_token": "0",
                "output_usd_per_token": "0",
                "cached_input_usd_per_token": "0.00000001",
            }
        )
    rates = Prices.model_validate({"input_usd_per_token": "0.001", "output_usd_per_token": "0.001"})
    with pytest.raises(ValueError, match="NUMERIC"):
        rates.usage_cost(Usage(10**15, 0))
    with pytest.raises(ValueError, match="invalid token"):
        rates.usage_cost(Usage(1, 0, 2))
    assert rates.usage_cost(Usage(1, 0, 1)) == Decimal("0.001")
    unpriced = Prices(input_usd_per_token=None, output_usd_per_token=None)
    assert unpriced.upper_cost(1, 1) is None


def test_duplicate_models_are_rejected() -> None:
    data = PriceSnapshot.model_validate_json(FIXTURE.read_bytes()).model_dump(mode="json")
    data["models"] *= 2
    with pytest.raises(ValidationError, match="duplicate model"):
        PriceSnapshot.model_validate_json(json.dumps(data))
