"""Tenant-bound envelope encryption for provider credentials (ADR-0007)."""

from __future__ import annotations

import base64
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

MAX_KEK_VERSION = 2**31 - 1
DEV_KEK = b"benchpress-dev-only-kek-material"
CURRENT = "BENCHPRESS_KEK_CURRENT_VERSION"
PREFIX = "BENCHPRESS_KEK_"
KEY_BYTES = 32
NONCE_BYTES = 12


class KeyConfigurationError(RuntimeError):
    """The configured KEK ring cannot be used."""


class ProviderKeyUnreadable(RuntimeError):
    """An envelope cannot be authenticated with the configured key ring."""


@dataclass(frozen=True, repr=False, slots=True)
class Sealed:
    ciphertext: bytes
    nonce: bytes
    wrapped_dek: bytes
    dek_nonce: bytes
    kek_version: int


class KeyCipher(Protocol):
    def seal(
        self, org_id: uuid.UUID, key_id: uuid.UUID, provider: str, plaintext: SecretStr
    ) -> Sealed: ...

    def open(self, org_id: uuid.UUID, key_id: uuid.UUID, provider: str, sealed: Sealed) -> str: ...


def _version(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,9}", value) is None or int(value) > MAX_KEK_VERSION:
        raise KeyConfigurationError("Invalid KEK version")
    return int(value)


def _decode(value: str) -> bytes:
    try:
        key = base64.b64decode(value, validate=True)
    except ValueError:
        key = b""
    if len(key) != KEY_BYTES or base64.b64encode(key).decode("ascii") != value:
        raise KeyConfigurationError("KEKs must be canonical base64-encoded 32-byte values")
    return key


def load_key_cipher(environment: str, env: Mapping[str, str] | None = None) -> LocalKeyCipher:
    source = os.environ if env is None else env
    # Match the usual case-insensitive settings behaviour, with no silent aliases.
    values: dict[str, str] = {}
    for name, value in source.items():
        upper = name.upper()
        if upper.startswith(PREFIX):
            if upper in values:
                raise KeyConfigurationError("Duplicate KEK setting")
            values[upper] = value
    if not values and environment == "dev":
        return LocalKeyCipher(1, {1: DEV_KEK})
    current = values.pop(CURRENT, None)
    if current is None:
        raise KeyConfigurationError("A current KEK version is required")
    version = _version(current)
    ring = {_version(name.removeprefix(PREFIX)): _decode(value) for name, value in values.items()}
    if environment == "prod" and DEV_KEK in ring.values():
        raise KeyConfigurationError("Development KEK is forbidden in production")
    return LocalKeyCipher(version, ring)


def _aad(org_id: uuid.UUID, key_id: uuid.UUID, provider: str) -> bytes:
    name = provider.encode("ascii")
    return org_id.bytes + key_id.bytes + len(name).to_bytes(2, "big") + name


def _wrap_aad(aad: bytes, version: int) -> bytes:
    return aad + version.to_bytes(4, "big")


class LocalKeyCipher:
    def __init__(self, current_version: int, ring: Mapping[int, bytes]) -> None:
        if current_version not in ring or any(
            not 1 <= version <= MAX_KEK_VERSION or len(key) != KEY_BYTES
            for version, key in ring.items()
        ):
            raise KeyConfigurationError("Invalid KEK ring")
        self.current_version = current_version
        self._ring = {version: AESGCM(key) for version, key in ring.items()}

    def _unwrap(self, aad: bytes, sealed: Sealed) -> bytes:
        cipher = self._ring.get(sealed.kek_version)
        if cipher is None or len(sealed.dek_nonce) != NONCE_BYTES or len(sealed.wrapped_dek) != 48:
            raise ProviderKeyUnreadable("Provider key is unreadable")
        try:
            return cipher.decrypt(
                sealed.dek_nonce, sealed.wrapped_dek, _wrap_aad(aad, sealed.kek_version)
            )
        except InvalidTag:
            pass
        raise ProviderKeyUnreadable("Provider key is unreadable")

    def _wrap(self, aad: bytes, dek: bytes, ciphertext: bytes, nonce: bytes) -> Sealed:
        version = self.current_version
        dek_nonce = os.urandom(NONCE_BYTES)
        wrapped = self._ring[version].encrypt(dek_nonce, dek, _wrap_aad(aad, version))
        return Sealed(ciphertext, nonce, wrapped, dek_nonce, version)

    def seal(
        self, org_id: uuid.UUID, key_id: uuid.UUID, provider: str, plaintext: SecretStr
    ) -> Sealed:
        aad = _aad(org_id, key_id, provider)
        dek = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(dek).encrypt(nonce, plaintext.get_secret_value().encode(), aad)
        return self._wrap(aad, dek, ciphertext, nonce)

    def open(self, org_id: uuid.UUID, key_id: uuid.UUID, provider: str, sealed: Sealed) -> str:
        aad = _aad(org_id, key_id, provider)
        dek = self._unwrap(aad, sealed)
        if len(sealed.nonce) != NONCE_BYTES or len(sealed.ciphertext) <= 16:
            raise ProviderKeyUnreadable("Provider key is unreadable")
        try:
            return AESGCM(dek).decrypt(sealed.nonce, sealed.ciphertext, aad).decode()
        except (InvalidTag, UnicodeDecodeError):
            pass
        raise ProviderKeyUnreadable("Provider key is unreadable")

    def rewrap(self, org_id: uuid.UUID, key_id: uuid.UUID, provider: str, sealed: Sealed) -> Sealed:
        if sealed.kek_version >= self.current_version:
            raise ProviderKeyUnreadable("KEK rotation must advance the version")
        aad = _aad(org_id, key_id, provider)
        return self._wrap(aad, self._unwrap(aad, sealed), sealed.ciphertext, sealed.nonce)
