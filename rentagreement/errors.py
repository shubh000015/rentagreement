"""Error hierarchy; `retryable` tells the supervisor whether re-running an agent can help."""

from __future__ import annotations


class RentAgreementError(Exception):
    """Base error. `retryable` tells the supervisor whether re-running the agent can help."""

    retryable: bool = False

    def __init__(self, message: str, *, retryable: bool | None = None) -> None:
        super().__init__(message)
        if retryable is not None:
            self.retryable = retryable


class NotFoundError(RentAgreementError):
    """No agreement (or signing request) with the given id."""


class IntakeError(RentAgreementError):
    """Input failed validation; the user must correct it."""


class ConfigurationError(RentAgreementError):
    """Missing credentials, unsupported state, inconsistent provider setup."""


class ComplianceError(RentAgreementError):
    """The agreement cannot legally proceed as requested."""


class ProviderError(RentAgreementError):
    """An external provider (LLM, e-stamp, eSign) failed."""

    def __init__(
        self,
        provider: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(f"[{provider}] {message}", retryable=retryable)
        self.provider = provider
        self.status_code = status_code


class ReconciliationRequired(RentAgreementError):
    """A paid call may have succeeded remotely without us recording it. Never auto-retry."""
