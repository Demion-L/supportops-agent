"""``RunWorker`` against scripted executors (no database, no clock): modes, stop, backoff."""

from __future__ import annotations

import threading

import pytest

from hermes_service.db.errors import StorageFailure, StorageUnavailable
from hermes_service.execution.worker import IDLE, MAX_RUNS, STOPPED, STORAGE_ERROR, RunWorker


class Script:
    """Executor double: ``steps`` is a list of True/False/exception, consumed in order."""

    def __init__(self, *steps, then=False):
        self.steps, self.then, self.calls = list(steps), then, 0

    def execute_next(self):
        self.calls += 1
        step = self.steps.pop(0) if self.steps else self.then
        if isinstance(step, Exception):
            raise step
        return step


def worker(executor, sleeps=None, **kw):
    sleeps = [] if sleeps is None else sleeps
    return RunWorker(executor, sleep=lambda s: sleeps.append(s) or False, **kw), sleeps


def test_drain_runs_until_nothing_is_claimable_then_returns_idle():
    ex = Script(True, True, True)
    result = worker(ex)[0].drain()
    assert (result.executed, result.reason, ex.calls) == (3, IDLE, 4)


def test_drain_on_an_empty_queue_is_a_clean_noop():
    result = worker(Script())[0].drain()
    assert (result.executed, result.reason) == (0, IDLE)


def test_max_runs_bounds_the_work_and_never_claims_one_more():
    ex = Script(True, True, True, True)
    result = worker(ex)[0].drain(max_runs=2)
    assert (result.executed, result.reason, ex.calls) == (2, MAX_RUNS, 2)


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "1"])
def test_max_runs_must_be_a_positive_integer(bad):
    with pytest.raises(ValueError):
        worker(Script())[0].drain(max_runs=bad)


def test_stop_is_honoured_between_runs_and_the_current_run_is_finished():
    stop = threading.Event()

    class StopsDuringRun(Script):
        def execute_next(self):
            ran = super().execute_next()
            stop.set()  # a signal arrives while this run is being executed
            return ran

    ex = StopsDuringRun(True, True, True)
    result = RunWorker(ex, stop=stop).serve()
    assert (result.executed, result.reason, ex.calls) == (1, STOPPED, 1)  # run completed, none started after


def test_a_set_stop_event_claims_nothing():
    stop = threading.Event()
    stop.set()
    ex = Script(True)
    assert RunWorker(ex, stop=stop).serve().reason == STOPPED and ex.calls == 0


def test_serve_sleeps_the_poll_interval_when_idle_and_resumes_when_work_appears():
    w, sleeps = worker(Script(False, False, True, then=False), poll_interval=0.5)
    stop_after = {"n": 0}
    original = w._executor.execute_next

    def counting():
        stop_after["n"] += 1
        if stop_after["n"] > 5:
            w.stop.set()
        return original()

    w._executor.execute_next = counting
    result = w.serve()
    assert result.executed == 1 and result.reason == STOPPED
    assert sleeps and set(sleeps) == {0.5}  # constant idle poll, no busy loop


def test_serve_backs_off_exponentially_up_to_the_cap_and_recovers():
    errs = [StorageUnavailable()] * 7
    w, sleeps = worker(Script(*errs, True, then=False), poll_interval=1.0, max_backoff=8.0)
    n = {"c": 0}
    original = w._executor.execute_next

    def counting():
        n["c"] += 1
        if n["c"] > 10:
            w.stop.set()
        return original()

    w._executor.execute_next = counting
    result = w.serve()
    assert result.executed == 1 and result.storage_errors == 7
    assert sleeps[:7] == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0, 8.0]  # capped
    assert sleeps[7] == 1.0  # streak reset after the successful claim: back to the idle poll


def test_serve_survives_both_storage_error_kinds():
    w, sleeps = worker(Script(StorageUnavailable(), StorageFailure(), True))
    w._executor.execute_next, original = (lambda: (w.stop.set() if w._executor.calls > 3 else None) or original()), w._executor.execute_next
    assert w.serve().storage_errors == 2


def test_drain_stops_on_the_first_storage_error_so_the_caller_can_exit_nonzero():
    ex = Script(True, StorageUnavailable(), True)
    result = worker(ex)[0].drain()
    assert (result.executed, result.reason, result.storage_errors, ex.calls) == (1, STORAGE_ERROR, 1, 2)


def test_stop_interrupts_a_backoff_sleep_promptly():
    stop = threading.Event()
    w = RunWorker(Script(StorageUnavailable(), then=StorageUnavailable()), stop=stop, poll_interval=30, max_backoff=30)
    t = threading.Thread(target=lambda: results.append(w.serve()))
    results: list = []
    t.start()
    threading.Timer(0.2, stop.set).start()
    t.join(5)
    assert not t.is_alive() and results[0].reason == STOPPED  # did not wait out the 30 s backoff


def test_unexpected_errors_are_not_swallowed():
    with pytest.raises(RuntimeError):
        worker(Script(RuntimeError("bug")))[0].serve()


@pytest.mark.parametrize("kw", [dict(poll_interval=0), dict(poll_interval=-1), dict(poll_interval=2, max_backoff=1),
                                dict(poll_interval=4000, max_backoff=4000)])
def test_timing_is_validated(kw):
    with pytest.raises(ValueError):
        RunWorker(Script(), **kw)
