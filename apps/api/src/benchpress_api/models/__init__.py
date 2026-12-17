"""ORM models. Importing this package registers every table on `Base.metadata`."""

from benchpress_api.db import Base
from benchpress_api.models.budget import BudgetEntry, BudgetPool
from benchpress_api.models.dataset import Dataset, DatasetItem
from benchpress_api.models.experiment import (
    CheckResult,
    Experiment,
    ExperimentCell,
    ExperimentCheck,
    Job,
    Prompt,
    PromptVersion,
    Result,
)
from benchpress_api.models.invitation import Invitation
from benchpress_api.models.login_attempt import LoginAttempt
from benchpress_api.models.membership import Membership
from benchpress_api.models.organization import Organization
from benchpress_api.models.project import Project
from benchpress_api.models.provider_key import ProviderKey, ProviderKeyEvent
from benchpress_api.models.user import User
from benchpress_api.models.user_session import UserSession

# Metadata with every model registered; Alembic must use this, not Base.metadata
# imported from db, which may be incomplete.
metadata = Base.metadata

__all__ = [
    "BudgetEntry",
    "BudgetPool",
    "CheckResult",
    "Dataset",
    "DatasetItem",
    "Experiment",
    "ExperimentCell",
    "ExperimentCheck",
    "Invitation",
    "Job",
    "LoginAttempt",
    "Membership",
    "Organization",
    "Project",
    "Prompt",
    "PromptVersion",
    "ProviderKey",
    "ProviderKeyEvent",
    "Result",
    "User",
    "UserSession",
    "metadata",
]
