"""Capability-local errors (capabilities never import ``hermes_tenancy``; ADR-001 §1)."""


class CapabilityConfigurationError(ValueError):
    """Factory settings rejected (fail-closed). Fixed message: never echoes setting values.

    Structurally mirrors ``hermes_tenancy.errors.CapabilityConfigurationError`` (a ``ValueError``);
    a composer must treat any ``ValueError`` from ``CapabilityFactory.build`` as a configuration
    error (reported to the integration owner)."""
