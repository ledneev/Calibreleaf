"""Create an organization together with its first owner (ADR-0004, "Первый пользователь")."""

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.errors import EmailTaken
from benchpress_api.models import Membership, Organization, User
from benchpress_api.repositories import users
from benchpress_api.security.passwords import PasswordHasher, check_new_password
from benchpress_api.tenancy import Role, enter_new_org_context


@dataclass(frozen=True, slots=True)
class CreatedOwner:
    org_id: uuid.UUID
    user_id: uuid.UUID
    email: str


async def create_owner(
    sessions: async_sessionmaker[AsyncSession],
    hasher: PasswordHasher,
    *,
    email: str,
    org_name: str,
    password: str,
) -> CreatedOwner:
    """Create the organization, the user and the owner membership in one transaction.

    An existing e-mail is an error and nothing is changed (decision R7, docs/journal.md):
    attaching an organization to an existing account is a separate operation.
    """
    check_new_password(password)
    email = users.normalize_email(email)
    # Checked before hashing, so a taken e-mail fails fast; the unique constraint below
    # still decides if another process creates the same account meanwhile.
    async with sessions() as db:
        if await users.get_by_email(db, email) is not None:
            raise EmailTaken
    password_hash = await hasher.hash(password)

    user_id = uuid.uuid4()
    try:
        async with sessions() as db, db.begin():
            org_id = await enter_new_org_context(db)
            db.add(User(id=user_id, email=email, password_hash=password_hash))
            db.add(Organization(id=org_id, name=org_name))
            await db.flush()
            db.add(Membership(org_id=org_id, user_id=user_id, role=Role.OWNER.value))
    except IntegrityError as exc:
        if _violated_constraint(exc) == "uq_users_email":
            raise EmailTaken from None
        raise
    return CreatedOwner(org_id=org_id, user_id=user_id, email=email)


def _violated_constraint(exc: IntegrityError) -> object:
    # The asyncpg exception (cause of the DBAPI one) names the constraint; matching the
    # message text would break with a different server language or wording.
    return getattr(getattr(exc.orig, "__cause__", None), "constraint_name", None)
