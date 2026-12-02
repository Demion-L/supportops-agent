"""``RunWorker``: the polling loop around ``RunExecutor.execute_next`` (E2P03-06, operational part).

It is deliberately NOT a scheduler. It owns three things and nothing else: *when* to ask for the next
run, *when to stop*, and *what to do when storage is unavailable*. Everything that makes a run safe
(claim, fencing, pinning, fail-closed completion) lives in ``PgRunStore`` / ``MinimalRunExecutor`` and is
not touched or re-implemented here.

Modes
-----
* ``drain``: execute runs until none is claimable, then return (reproducible demos, batch use).
* ``serve``: keep polling until ``stop`` is set; sleeps ``poll_interval`` when idle.
Both honour ``max_runs``.

Stopping
--------
``stop`` is checked BETWEEN runs only. A run that has been claimed is always taken to a terminal state
by the executor (or left ``running`` if the process dies: no reclaim, no retry in Phase 03, D6/L-2);
the worker never abandons a claimed run half-way on purpose.

Storage failures
----------------
Errors raised while *claiming* (nothing was claimed, so nothing is lost) are ``StorageUnavailable`` /
``StorageFailure``. In ``serve`` mode they cause a capped exponential backoff and a retry, forever, or
until ``stop``; in ``drain`` mode they end the loop with ``reason="storage_error"`` so the caller can
exit non-zero. Failures AFTER a claim are handled inside the executor: they can leave that single run
``running`` (never ``completed``), and are not visible here.

At-most-once is an *attempt* guarantee (``attempt`` is 1 for a claimed run and a ``running`` run is never
claimed again). It says nothing about external side effects, which Phase 03 does not have; no exactly-once
claim is made for them.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Protocol

from hermes_service.db.errors import StorageFailure, StorageUnavailable

logger = logging.getLogger("hermes_service.worker")

IDLE: Final = "idle"
MAX_RUNS: Final = "max_runs"
STOPPED: Final = "stopped"
STORAGE_ERROR: Final = "storage_error"


class _Executor(Protocol):
    def execute_next(self) -> bool: ...


@dataclass(frozen=True)
class WorkerResult:
    executed: int  # runs CLAIMED by this worker (each ended completed/failed, or stayed running if storage died mid-run)
    reason: str  # IDLE | MAX_RUNS | STOPPED | STORAGE_ERROR
    storage_errors: int = 0


class RunWorker:
    def __init__(
        self,
        executor: _Executor,
        *,
        stop: threading.Event | None = None,
        poll_interval: float = 1.0,
        max_backoff: float = 30.0,
        sleep: Callable[[float], bool] | None = None,
    ) -> None:
        if not (0 < poll_interval <= 3600) or not (poll_interval <= max_backoff <= 3600):
            raise ValueError("invalid worker timing")
        self._executor = executor
        self.stop = stop if stop is not None else threading.Event()
        self._poll = poll_interval
        self._max_backoff = max_backoff
        # ``sleep`` returns True when interrupted by stop (default: Event.wait), so shutdown is prompt.
        self._sleep = sleep if sleep is not None else self.stop.wait

    def drain(self, *, max_runs: int | None = None) -> WorkerResult:
        return self._loop(serve=False, max_runs=max_runs)

    def serve(self, *, max_runs: int | None = None) -> WorkerResult:
        return self._loop(serve=True, max_runs=max_runs)

    def _loop(self, *, serve: bool, max_runs: int | None) -> WorkerResult:
        if max_runs is not None and (type(max_runs) is not int or max_runs < 1):
            raise ValueError("max_runs must be a positive integer")
        executed = errors = streak = 0
        while True:
            if self.stop.is_set():
                return WorkerResult(executed, STOPPED, errors)
            if max_runs is not None and executed >= max_runs:
                return WorkerResult(executed, MAX_RUNS, errors)
            try:
                claimed = self._executor.execute_next()
            except (StorageUnavailable, StorageFailure) as exc:
                errors += 1
                streak += 1
                logger.warning("claim_failed type=%s consecutive=%d", type(exc).__name__, streak)
                if not serve:
                    return WorkerResult(executed, STORAGE_ERROR, errors)
                self._sleep(min(self._max_backoff, self._poll * 2 ** min(streak - 1, 16)))
                continue
            streak = 0
            if claimed:
                executed += 1
                continue
            if not serve:
                return WorkerResult(executed, IDLE, errors)
            self._sleep(self._poll)
