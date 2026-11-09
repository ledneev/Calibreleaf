"""ORM models. Importing this package registers every table on `Base.metadata`."""

from benchpress_api.db import Base
from benchpress_api.models.membership import Membership
from benchpress_api.models.organization import Organization
from benchpress_api.models.user import User

# Metadata with every model registered; Alembic must use this, not Base.metadata
# imported from db, which may be incomplete.
metadata = Base.metadata

__all__ = ["Membership", "Organization", "User", "metadata"]
