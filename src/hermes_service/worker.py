"""Generic worker CLI of the Phase 03 execution bridge (E2P03-06): ``main(assemble, client, ...)``.

``hermes_service`` knows no capability and no domain, so the composition (catalogue + stores + model
client) is supplied by the entry point: ``python -m hermes_demo.worker`` for Demo Mode. One process, one
thread, one attempt per run. Required environment: ``HERMES_DATABASE_URL``. Demo Mode (the default) is the
only supported mode: a live model per tenant is out of scope for Phase 03, so ``HERMES_DEMO_MODE=false`` is
refused.

    python -m hermes_demo.worker --drain          # run everything accepted, then exit
    python -m hermes_demo.worker --once           # at most one run
    python -m hermes_demo.worker                  # serve: poll until SIGTERM / SIGINT

Exit codes: 0 finished or stopped; 2 configuration/schema problem (nothing was claimed); 3 PostgreSQL
unavailable at start, or (drain/once) while claiming; 130 forced exit on a second signal.

SIGTERM/SIGINT request a graceful stop: the claimed run (if any) is finished first, then the process
exits 0. A second signal exits immediately and has the same effect on an in-flight run as ``kill -9``:
that run stays ``running`` forever (no reclaim, no retry in Phase 03) -- never ``completed``.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import signal
import socket
import sys
import threading
import uuid
from collections.abc import Callable, Sequence

from hermes_service.config import ServiceConfigurationError, ServiceSettings
from hermes_service.db.errors import MigrationError, StorageFailure, StorageUnavailable
from hermes_service.db.migrate import current_version, load_migrations
from hermes_service.db.pool import DatabasePool, DatabaseSettings
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.execution.worker import STORAGE_ERROR, RunWorker
from hermes_service.llm_mode import LlmMode, resolve_llm_mode
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_tenancy.contracts import TenantComposer, TenantConfigRepository

logger = logging.getLogger("hermes_service.worker")

EXIT_OK, EXIT_CONFIG, EXIT_STORAGE, EXIT_FORCED = 0, 2, 3, 130


def lease_owner_name() -> str:
    host = re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname())[:60] or "host"
    return f"{host}.{os.getpid()}.{uuid.uuid4().hex[:8]}"


def parse_args(argv: Sequence[str] | None, prog: str) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog=prog, description="Run accepted tickets through the tenant runtime (Demo Mode).")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--drain", action="store_true", help="execute runs until none is accepted, then exit")
    mode.add_argument("--once", action="store_true", help="execute at most one run, then exit")
    p.add_argument("--max-runs", type=int, default=None, help="stop after this many runs")
    p.add_argument("--poll-interval", type=float, default=1.0, help="idle sleep in serve mode (seconds)")
    p.add_argument("--max-backoff", type=float, default=30.0, help="cap of the storage-error backoff (seconds)")
    p.add_argument("--lease-seconds", type=int, default=300, help="lease length recorded on a claimed run")
    return p.parse_args(argv)


Assemble = Callable[[TenantConfigRepository], TenantComposer]


def main(
    assemble: Assemble,
    client: object,
    argv: Sequence[str] | None = None,
    env: dict[str, str] | None = None,
    *,
    prog: str = "python -m hermes_demo.worker",
) -> int:
    """``assemble(config_repository) -> TenantComposer``; ``client`` is the injected model client (L4:
    stateless, no tenant state; shared by all runs of this process)."""
    args = parse_args(argv, prog)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    source = os.environ if env is None else env
    try:
        settings = ServiceSettings.from_env(source)
        if resolve_llm_mode(settings) is not LlmMode.DEMO:
            raise ServiceConfigurationError("The worker supports Demo Mode only in Phase 03.")
        db_settings = DatabaseSettings.from_env(source)
        if args.once:
            args.max_runs = 1
        if args.max_runs is not None and args.max_runs < 1:
            raise ServiceConfigurationError("--max-runs must be positive.")
    except ServiceConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)  # fixed texts, never values
        return EXIT_CONFIG

    pool = DatabasePool(DatabaseSettings(dsn=db_settings.dsn, min_size=1, max_size=2,
                                         application_name="hermes-worker"))
    try:
        pool.open()
    except StorageUnavailable:
        print("PostgreSQL is unavailable.", file=sys.stderr)
        return EXIT_STORAGE
    try:
        try:
            if current_version(pool) < len(load_migrations()):
                print("database schema is behind this build: run 'python -m hermes_service.db migrate'",
                      file=sys.stderr)
                return EXIT_CONFIG
        except (StorageUnavailable, StorageFailure, MigrationError):
            print("PostgreSQL is unavailable or the schema cannot be read.", file=sys.stderr)
            return EXIT_STORAGE
        return _run(pool, args, assemble, client)
    finally:
        pool.close()


def _run(pool: DatabasePool, args: argparse.Namespace, assemble: Assemble, client: object) -> int:
    composer = assemble(PgTenantConfigRepository(pool))
    executor = MinimalRunExecutor(PgRunStore(pool), composer, client,
                                  lease_owner=lease_owner_name(), lease_seconds=args.lease_seconds)
    stop = threading.Event()
    worker = RunWorker(executor, stop=stop, poll_interval=args.poll_interval, max_backoff=args.max_backoff)

    def on_signal(signum, _frame):
        if stop.is_set():
            os._exit(EXIT_FORCED)  # second signal: no cleanup, an in-flight run stays 'running'
        logger.info("stop requested (signal %d): finishing the current run", signum)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    logger.info("worker started mode=%s", "drain" if args.drain or args.once else "serve")
    result = worker.drain(max_runs=args.max_runs) if (args.drain or args.once) else worker.serve(max_runs=args.max_runs)
    logger.info("worker finished executed=%d reason=%s storage_errors=%d",
                result.executed, result.reason, result.storage_errors)
    return EXIT_STORAGE if result.reason == STORAGE_ERROR else EXIT_OK
