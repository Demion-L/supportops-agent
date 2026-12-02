"""Storage errors. Messages are fixed text: never a DSN, SQL, or driver message."""

from __future__ import annotations


class StorageUnavailable(RuntimeError):
    """The database cannot be reached or did not answer in time."""

    def __init__(self) -> None:
        super().__init__("Storage is unavailable.")


class MigrationError(RuntimeError):
    """A migration run was refused. The schema is never auto-repaired."""


class MigrationChecksumMismatch(MigrationError):
    """An already-applied migration file differs from what was applied."""

    def __init__(self, version: int) -> None:
        super().__init__(f"Applied migration {version:04d} has been modified.")
        self.version = version


class MigrationSetError(MigrationError):
    """Migration files or history are inconsistent (gap, duplicate, unknown version)."""


class StorageFailure(RuntimeError):
    """A database operation failed for a reason other than unavailability
    (constraint violation, data error, ...). Fixed text: never SQL, values or driver messages."""

    def __init__(self) -> None:
        super().__init__("Storage operation failed.")


class IdempotencyConflict(RuntimeError):
    """The idempotency key was already used by this tenant with a different request.
    Carries no data from the first request."""

    def __init__(self) -> None:
        super().__init__("Idempotency key was already used with a different request.")


class InvalidRepositoryInput(ValueError):
    """A repository argument violated the contract. Names no value, only the fixed text
    for the offending field."""

    def __init__(self, field: str) -> None:
        super().__init__(f"Invalid {field}.")
        self.field = field


class ConfigVersionConflict(RuntimeError):
    """A tenant configuration publish contradicts what is stored: different content for an existing
    version, or an activation that would move the active version backwards. Fixed text."""

    def __init__(self) -> None:
        super().__init__("Tenant configuration conflicts with the stored history.")


class TenantConfigCorrupt(StorageFailure):
    """A stored tenant configuration failed strict validation or its integrity hash.

    Fail-closed: callers must treat the tenant as not runnable. It is a ``StorageFailure`` so the
    HTTP layer answers with the generic fixed 500; fixed text, never the stored document."""

    def __init__(self) -> None:
        RuntimeError.__init__(self, "Stored tenant configuration is invalid.")
