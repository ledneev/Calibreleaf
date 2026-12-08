import base64
import uuid
from dataclasses import replace

import pytest
from pydantic import SecretStr

from benchpress_api.security.key_cipher import (
    CURRENT,
    DEV_KEK,
    MAX_KEK_VERSION,
    KeyConfigurationError,
    LocalKeyCipher,
    ProviderKeyUnreadable,
    load_key_cipher,
)

KEY = SecretStr("synthetic-canary-provider-key")


def test_envelope_round_trip_and_rewrap() -> None:
    org, key = uuid.uuid4(), uuid.uuid4()
    old = LocalKeyCipher(1, {1: b"a" * 32})
    updated = LocalKeyCipher(2, {1: b"a" * 32, 2: b"b" * 32})
    sealed = old.seal(org, key, "groq", KEY)
    replacement = old.seal(org, key, "groq", KEY)

    assert old.open(org, key, "groq", sealed) == KEY.get_secret_value()
    assert sealed.wrapped_dek != replacement.wrapped_dek
    assert (sealed.nonce, sealed.dek_nonce) != (replacement.nonce, replacement.dek_nonce)
    assert KEY.get_secret_value().encode() not in sealed.ciphertext

    rewrapped = updated.rewrap(org, key, "groq", sealed)
    assert rewrapped.ciphertext == sealed.ciphertext
    assert rewrapped.nonce == sealed.nonce
    assert rewrapped.dek_nonce != sealed.dek_nonce
    assert rewrapped.kek_version == 2
    new_only = LocalKeyCipher(2, {2: b"b" * 32})
    assert new_only.open(org, key, "groq", rewrapped) == KEY.get_secret_value()
    for unreadable in (
        sealed,
        replace(
            rewrapped, ciphertext=rewrapped.ciphertext[:-1] + bytes([rewrapped.ciphertext[-1] ^ 1])
        ),
        replace(rewrapped, wrapped_dek=b"x" * 48),
        replace(rewrapped, kek_version=1),
        replace(rewrapped, dek_nonce=b"short"),
    ):
        with pytest.raises(ProviderKeyUnreadable) as caught:
            new_only.open(org, key, "groq", unreadable)
        assert caught.value.__context__ is None


def test_aad_authenticates_the_organization_id_key_id_provider_and_wrap_version() -> None:
    org, key = uuid.uuid4(), uuid.uuid4()
    # Identical keys at two test versions prove the version bytes themselves are authenticated.
    cipher = LocalKeyCipher(1, {1: b"a" * 32, 2: b"a" * 32})
    sealed = cipher.seal(org, key, "groq", KEY)
    for wrong_org, wrong_key, wrong_provider in (
        (uuid.uuid4(), key, "groq"),
        (org, uuid.uuid4(), "groq"),
        (org, key, "other"),
    ):
        with pytest.raises(ProviderKeyUnreadable):
            cipher.open(wrong_org, wrong_key, wrong_provider, sealed)
    with pytest.raises(ProviderKeyUnreadable):
        cipher.open(org, key, "groq", replace(sealed, kek_version=2))


def test_dev_fallback_and_production_requirements() -> None:
    assert load_key_cipher("dev", {}).current_version == 1
    dev_material = base64.b64encode(DEV_KEK).decode()
    real_material = base64.b64encode(b"a" * 32).decode()
    for values in (
        {},
        {CURRENT: "1"},
        {CURRENT: "1", "BENCHPRESS_KEK_1": "not-base64-secret"},
        {CURRENT: "1", "BENCHPRESS_KEK_1": "YQ=="},
        {CURRENT: "1", "BENCHPRESS_KEK_1": real_material, "BENCHPRESS_KEK_2": dev_material},
        {CURRENT: "1", "BENCHPRESS_KEK_01": real_material},
    ):
        with pytest.raises(KeyConfigurationError) as caught:
            load_key_cipher("prod", values)
        assert "not-base64-secret" not in str(caught.value)
        assert caught.value.__context__ is None
    assert (
        load_key_cipher("prod", {CURRENT: "1", "BENCHPRESS_KEK_1": real_material}).current_version
        == 1
    )


@pytest.mark.parametrize("version", ["0", "-1", "01", str(MAX_KEK_VERSION + 1)])
def test_invalid_kek_version(version: str) -> None:
    with pytest.raises(KeyConfigurationError):
        load_key_cipher("prod", {CURRENT: version})


def test_maximum_kek_version() -> None:
    version = str(MAX_KEK_VERSION)
    cipher = load_key_cipher(
        "prod",
        {CURRENT: version, f"BENCHPRESS_KEK_{version}": base64.b64encode(b"a" * 32).decode()},
    )
    org, key = uuid.uuid4(), uuid.uuid4()
    assert (
        cipher.open(org, key, "groq", cipher.seal(org, key, "groq", KEY)) == KEY.get_secret_value()
    )
