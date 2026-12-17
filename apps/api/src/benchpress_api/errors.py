"""Typed domain errors raised by the service layer.

They carry a stable machine-readable `code` and know nothing about HTTP; the mapping
to status codes lives in `benchpress_api.http_errors`.
"""

from typing import ClassVar


class DomainError(Exception):
    code: ClassVar[str] = "domain_error"


class NotFound(DomainError):
    code = "not_found"


class Forbidden(DomainError):
    """A member whose role is too low. Non-members get NotFound instead."""

    code = "forbidden"


class Conflict(DomainError):
    code = "conflict"


class InvitationEmailMismatch(Conflict):
    """The e-mail given (or of the signed-in account) is not the invited one.

    Only the token holder can get here, and the invited e-mail is in the preview anyway.
    """

    code = "invitation_email_mismatch"


class InvalidProviderKey(DomainError):
    code = "invalid_provider_key"


class ProviderKeyRejected(DomainError):
    code = "provider_key_rejected"


class ProviderKeyCheckFailed(DomainError):
    code = "provider_key_check_failed"


class UnexpectedProviderRedirect(ProviderKeyCheckFailed):
    code = "unexpected_redirect"


class ProviderKeyConflict(Conflict):
    code = "provider_key_conflict"


class ProviderKeyAuthorizationChanged(Conflict):
    code = "provider_key_authorization_changed"


class ProviderKeyReauthExpired(Conflict):
    code = "provider_key_reauth_expired"


class NameTaken(Conflict):
    """Another item with this name (ignoring case) exists where names must be unique."""

    code = "name_taken"


class ProjectHasForeignDatasets(Conflict):
    """A member may delete their own project only while it holds no one else's datasets."""

    code = "project_has_foreign_datasets"


class ProjectHasForeignRuns(Conflict):
    """A member may delete their own project only while it holds no one else's experiments
    or prompts (the rule of project_has_foreign_datasets, extended to runs)."""

    code = "project_has_foreign_runs"


class DatasetInUse(Conflict):
    """An experiment uses the dataset, so deleting it would delete the experiment's results."""

    code = "dataset_in_use"


class LastOwner(Conflict):
    """The change would leave the organization without an owner."""

    code = "last_owner"


class AlreadyMember(Conflict):
    """The invited e-mail already belongs to a member of the organization."""

    code = "already_member"


class EmailTaken(Conflict):
    """An account with this e-mail already exists."""

    code = "email_taken"


class NotAuthenticated(DomainError):
    """No valid session: missing, unknown, expired or revoked token (indistinguishable)."""

    code = "not_authenticated"


class InvalidCredentials(DomainError):
    """Wrong e-mail or password; deliberately does not say which."""

    code = "invalid_credentials"


class ReauthenticationRequired(DomainError):
    """A sensitive action needs a password entered within the last 15 minutes."""

    code = "reauthentication_required"


class CsrfInvalid(DomainError):
    """Missing or wrong X-CSRF-Token. The SPA re-fetches /api/auth/session once and retries."""

    code = "csrf_invalid"


class BodyTimeout(DomainError):
    """The request body did not arrive in time."""

    code = "body_timeout"


class PayloadTooLarge(DomainError):
    """The request body exceeds the limit; detected before it is parsed."""

    code = "payload_too_large"


class InvalidDataset(DomainError):
    """The uploaded dataset breaks a rule; `reason` says which (safe to show)."""

    code = "invalid_dataset"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class InvalidPrompt(DomainError):
    """A prompt's text breaks a rule; `reason` says which (safe to show)."""

    code = "invalid_prompt"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class InvalidRun(DomainError):
    """An experiment that cannot be launched as asked (422). Subclasses say why."""


class CheckProblem(InvalidRun):
    """Only these machine codes and reasons may cross the admission boundary."""

    def __init__(self, reason: str | None = None) -> None:
        super().__init__(self.code)
        self.reason = reason


class InvalidCheck(CheckProblem):
    code = "invalid_check"


class InvalidExpectedValue(CheckProblem):
    code = "invalid_expected_value"


class CheckColumnMissing(CheckProblem):
    code = "check_column_missing"


class InvalidSchema(CheckProblem):
    code = "invalid_schema"


class SchemaKeywordNotAllowed(CheckProblem):
    code = "schema_keyword_not_allowed"


class SchemaTooLarge(CheckProblem):
    code = "schema_too_large"


class PromptColumnMissing(InvalidRun):
    """A variable of the prompt is not a column of the dataset."""

    code = "prompt_column_missing"


class MaxOutputTokensTooLarge(InvalidRun):
    """max_output_tokens is above max_output_tokens_cap or the model's own limit."""

    code = "max_output_tokens_too_large"


class ModelUnavailable(InvalidRun):
    """No such provider and model here (the fake model exists only in development)."""

    code = "model_unavailable"


class BudgetInsufficient(Conflict):
    code = "budget_insufficient"


class ExperimentsRunning(Conflict):
    code = "experiments_running"


class StorageQuotaExceeded(Conflict):
    code = "storage_quota_exceeded"


class RequestExceedsTpm(InvalidRun):
    code = "request_exceeds_tpm"


class RunCapExceeded(InvalidRun):
    code = "run_cap_exceeded"


class ProviderKeyUnavailable(InvalidRun):
    code = "provider_key_unavailable"


class WeakPassword(DomainError):
    """The new password violates the policy; `reason` says which rule (safe to show)."""

    code = "weak_password"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RetryLater(DomainError):
    """The request may succeed after `retry_after` seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(retry_after)
        self.retry_after = retry_after


class RateLimited(RetryLater):
    """Too many failed logins for this account or IP; wait instead of a hard lockout."""

    code = "rate_limited"


class ProviderKeyChecksBusy(RetryLater):
    code = "provider_key_checks_busy"


class UploadsBusy(RetryLater):
    """All dataset upload slots of this process are in use."""

    code = "uploads_busy"


class HashingBusy(RetryLater):
    """All password-hashing slots are busy and the wait queue is full or timed out."""

    code = "hashing_busy"
