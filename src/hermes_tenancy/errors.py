"""Tenancy errors. Messages are fixed text: they never echo tenant data, config or identifiers."""

from __future__ import annotations

# Closed set stored in ``runs.failure_code`` for failures decided by the tenancy/executor layer
# (the DB constraint is ``^[a-z_]{1,64}$``). Core failures map to ``agent_execution_error``.
TENANT_CONFIG_MISSING = "tenant_config_missing"
TENANT_DISABLED = "tenant_disabled"
PROFILE_UNAVAILABLE = "profile_unavailable"
COMPOSITION_ERROR = "composition_error"
TENANT_MISMATCH = "tenant_mismatch"
AGENT_EXECUTION_ERROR = "agent_execution_error"
RUN_NOT_COMPLETED = "run_not_completed"

EXECUTION_FAILURE_CODES = frozenset(
    {
        TENANT_CONFIG_MISSING,
        TENANT_DISABLED,
        PROFILE_UNAVAILABLE,
        COMPOSITION_ERROR,
        TENANT_MISMATCH,
        AGENT_EXECUTION_ERROR,
        RUN_NOT_COMPLETED,
    }
)


class TenancyError(Exception):
    """Base class."""


class TenantConfigInvalid(ValueError, TenancyError):
    """A ``TenantConfig`` violates its schema (fixed message)."""


class ProfileRejected(TenancyError):
    """Requested/default profile cannot be used. Unknown, disabled and unavailable are
    deliberately indistinguishable (one code) so a client cannot enumerate profiles."""

    code = PROFILE_UNAVAILABLE


class CompositionRejected(TenancyError):
    """Composition failed closed. ``code`` is a member of ``EXECUTION_FAILURE_CODES``."""

    def __init__(self, code: str):
        if code not in EXECUTION_FAILURE_CODES:
            code = COMPOSITION_ERROR
        super().__init__("composition rejected")
        self.code = code


class TenantMismatch(TenancyError):
    """Trusted ``tenant_id`` of a request differs from the tenant the profile was built for."""

    def __init__(self) -> None:
        super().__init__("tenant mismatch")


class CapabilityConfigurationError(ValueError, TenancyError):
    """A capability factory rejected its tenant settings (fixed message, fail-closed)."""


class TenantDataUnavailable(TenancyError):
    """No business data scope can be provided for the tenant."""
