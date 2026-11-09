import anyio
import pytest

from benchpress_api.errors import HashingBusy, WeakPassword
from benchpress_api.security.passwords import (
    MAX_LENGTH,
    PasswordHasher,
    check_new_password,
)
from benchpress_api.settings import Settings

pytestmark = pytest.mark.anyio

GOOD = "correct horse battery staple"


def test_default_parameters_are_the_ones_in_adr_0004() -> None:
    s = Settings(environment="dev")
    assert (s.argon2_time_cost, s.argon2_memory_cost, s.argon2_parallelism) == (3, 65536, 4)
    assert (s.argon2_hash_len, s.argon2_salt_len) == (32, 16)


async def test_hash_uses_argon2id_with_configured_parameters() -> None:
    hashed = await PasswordHasher(Settings(environment="dev")).hash(GOOD)
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


async def test_verify_accepts_only_the_exact_password() -> None:
    hasher = PasswordHasher(Settings(environment="dev"))
    long_password = "ü" * MAX_LENGTH  # non-ASCII and at the upper limit
    hashed = await hasher.hash(long_password)

    assert (await hasher.verify(hashed, long_password)).ok
    # No truncation: a prefix (bcrypt-style 72 bytes) or a near miss must fail.
    assert not (await hasher.verify(hashed, long_password[:36])).ok
    assert not (await hasher.verify(hashed, long_password[:-1] + "u")).ok


async def test_verify_treats_a_malformed_stored_hash_as_mismatch() -> None:
    assert not (await PasswordHasher(Settings(environment="dev")).verify("not-a-hash", GOOD)).ok


async def test_outdated_parameters_produce_a_new_hash() -> None:
    old = await PasswordHasher(
        Settings(environment="dev", argon2_time_cost=1, argon2_memory_cost=8192)
    ).hash(GOOD)
    current = PasswordHasher(Settings(environment="dev"))

    result = await current.verify(old, GOOD)

    assert result.ok
    assert result.new_hash is not None
    assert result.new_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert (await current.verify(result.new_hash, GOOD)) == result.__class__(ok=True)


async def test_dummy_verification_needs_startup_init() -> None:
    hasher = PasswordHasher(Settings(environment="dev"))
    with pytest.raises(RuntimeError):
        await hasher.verify_dummy(GOOD)
    await hasher.init_dummy_hash()
    await hasher.verify_dummy(GOOD)
    # Same cost as a real check: the dummy hash uses the configured parameters.
    dummy = hasher._dummy_hash  # pyright: ignore[reportPrivateUsage]
    assert dummy is not None and dummy.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


async def test_full_queue_is_rejected_immediately() -> None:
    hasher = PasswordHasher(Settings(environment="dev", hash_concurrency=1, hash_queue_limit=0))
    async with hasher.slot():
        with pytest.raises(HashingBusy) as exc:
            await hasher.hash(GOOD)
    assert exc.value.retry_after >= 1


async def test_waiting_longer_than_the_timeout_is_rejected() -> None:
    hasher = PasswordHasher(
        Settings(environment="dev", hash_concurrency=1, hash_queue_limit=1, hash_queue_timeout=0.1)
    )
    async with hasher.slot():
        with anyio.fail_after(5), pytest.raises(HashingBusy):
            await hasher.hash(GOOD)


async def test_a_waiter_gets_the_slot_when_it_frees_up() -> None:
    hasher = PasswordHasher(Settings(environment="dev", hash_concurrency=1, hash_queue_limit=1))
    results: list[str] = []

    async def hash_in_background() -> None:
        results.append(await hasher.hash(GOOD))

    async with anyio.create_task_group() as tg, hasher.slot():
        tg.start_soon(hash_in_background)
        await anyio.sleep(0.05)
        assert results == []
    assert len(results) == 1


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("a" * 11, "too_short"),
        ("a" * (MAX_LENGTH + 1), "too_long"),
        ("1q2w3e4r5t6y", "too_common"),
        ("1Q2W3E4R5T6Y", "too_common"),  # case-insensitive
        ("aaaaaaaaaaaa", "too_common"),
    ],
)
def test_weak_passwords_are_rejected(password: str, reason: str) -> None:
    with pytest.raises(WeakPassword) as exc:
        check_new_password(password)
    assert exc.value.reason == reason


def test_good_password_passes_policy() -> None:
    check_new_password(GOOD)
    check_new_password("kq7#vlpz2mxa")  # boundary: exactly 12
    check_new_password("ü" * MAX_LENGTH)  # boundary, counted in characters
