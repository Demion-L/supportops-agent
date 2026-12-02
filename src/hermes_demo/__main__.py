"""``python -m hermes_demo seed|submit|show``: operator helpers for a reproducible demonstration.

These commands talk to PostgreSQL directly (``HERMES_DATABASE_URL``) and therefore bypass the HTTP
authentication path: they are for a person who already has database access, to prepare and inspect a demo.
The product path for tickets is ``POST /v1/tickets``. No model is involved; nothing here executes a run
(that is ``python -m hermes_service.worker``).

    seed                                   publish the demo tenant configurations (idempotent)
    submit TENANT MESSAGE [--profile P] [--customer ID] [--order ID] [--key K]
    show TENANT TICKET_ID                  status, answer or failure code
"""

from __future__ import annotations

import argparse
import sys
import uuid

from hermes_service.config import ServiceConfigurationError
from hermes_service.db.errors import (
    ConfigVersionConflict,
    IdempotencyConflict,
    InvalidRepositoryInput,
    StorageFailure,
    StorageUnavailable,
)
from hermes_service.db.pool import DatabasePool, DatabaseSettings
from hermes_demo.assembly import demo_configs
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_service.repositories.tickets import PgTicketRepository
from hermes_tenancy.errors import ProfileRejected


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m hermes_demo")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed")
    s = sub.add_parser("submit")
    s.add_argument("tenant")
    s.add_argument("message")
    s.add_argument("--profile")
    s.add_argument("--customer", default="customer_001")
    s.add_argument("--order")
    s.add_argument("--key")
    sh = sub.add_parser("show")
    sh.add_argument("tenant")
    sh.add_argument("ticket_id")
    args = p.parse_args(argv)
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
        if args.cmd == "seed":
            repo = PgTenantConfigRepository(pool)
            for config in demo_configs():
                repo.publish(config)
                print(f"published {config.tenant_id} v{config.version} profiles={sorted(config.profiles)}")
            return 0
        tickets = PgTicketRepository(pool)
        if args.cmd == "submit":
            result = tickets.create_ticket(
                tenant_id=args.tenant, idempotency_key=args.key or "demo-" + uuid.uuid4().hex[:16],
                customer_id=args.customer, message=args.message, order_id=args.order, profile=args.profile)
            print(f"{'replayed' if result.replayed else 'accepted'} ticket={result.ticket_id} status={result.status}")
            return 0
        view = tickets.get_ticket(tenant_id=args.tenant, ticket_id=args.ticket_id)
        if view is None:
            print("not found")
            return 1
        print(f"status={view.status}")
        if view.answer is not None:
            print(f"answer={view.answer}")
        if view.failure_code is not None:
            print(f"failure={view.failure_code}")
        return 0
    except ProfileRejected:
        print("profile unavailable", file=sys.stderr)
        return 1
    except (ConfigVersionConflict, IdempotencyConflict, InvalidRepositoryInput) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (StorageUnavailable, StorageFailure):
        print("PostgreSQL is unavailable or the operation failed.", file=sys.stderr)
        return 3
    finally:
        pool.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
