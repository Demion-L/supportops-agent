"""``python -m hermes_service.db migrate``: apply pending migrations (needs ``HERMES_DATABASE_URL``).

Separate from the worker on purpose: the worker never changes the schema, it only refuses to start on an
outdated one."""

from __future__ import annotations

import sys

from hermes_service.config import ServiceConfigurationError
from hermes_service.db.errors import MigrationError, StorageUnavailable
from hermes_service.db.migrate import migrate
from hermes_service.db.pool import DatabasePool, DatabaseSettings


def main(argv: list[str]) -> int:
    if argv != ["migrate"]:
        print("usage: python -m hermes_service.db migrate", file=sys.stderr)
        return 2
    try:
        pool = DatabasePool(DatabaseSettings.from_env())
        pool.open()
    except ServiceConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except StorageUnavailable:
        print("PostgreSQL is unavailable.", file=sys.stderr)
        return 3
    try:
        applied = migrate(pool)
    except MigrationError as exc:
        print(f"migration refused: {exc}", file=sys.stderr)
        return 2
    finally:
        pool.close()
    print("applied: " + (", ".join(f"{v:04d}" for v in applied) or "none (up to date)"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
