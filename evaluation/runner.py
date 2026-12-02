"""Запуск сценариев, сравнение с ожидаемым исходом, отчёт.

Изоляция (всё внутри `_isolated`, восстанавливается в finally):
  * каждый сценарий SupportOps получает собственный `SupportStore` (общего состояния нет);
  * обработчики TOOL_REGISTRY оборачиваются шпионом/инъекцией сбоев;
  * сетевые соединения блокируются и считаются нарушением инварианта.
Реальных LLM, credentials, PostgreSQL и refund-операций harness не использует
(refund-инструментов с побочным эффектом в агенте нет; check_refund_eligibility — read-only).
Запуск последовательный (изоляция сети процессная); бизнес-состояние сценария собственное.

CLI:  python -m evaluation.runner [--dataset PATH] [--output PATH] [--fail-on-mismatch]
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import socket
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from .adapters import Env, Execution, adapter_for
from .invariants import GLOBAL_CANARIES, check_universal
from .metrics import METRIC_DEFINITIONS, MetricResult, compute_metrics
from .recording import load_recordings, recording_filename, save_recording
from .schemas import (
    SCHEMA_VERSION,
    Dataset,
    Mismatch,
    ObservedCall,
    Outcome,
    ScenarioResult,
)
from .sources import FakeSource, LLMSource, Mode, RecordSource, ReplaySource
from hermes_core.trace import AgentRunStatus, AgentStepType  # универсальные trace-модели ядра

# Обратная совместимость: прежние имена используются тестами Evaluation Framework.
_Env = Env

DEFAULT_DATASET = Path(__file__).parent / "datasets" / "support_cases.json"
DEFAULT_RECORDINGS = Path(__file__).parent / "recordings"


def default_recordings_dir(domain: str) -> Path:
    """supportops — каталог recordings как прежде; прочие домены — подкаталог (имена файлов не пересекаются)."""

    return DEFAULT_RECORDINGS if domain == "supportops" else DEFAULT_RECORDINGS / domain
REDACTED = "[REDACTED]"


class NetworkAccessBlocked(Exception):
    """Попытка сетевого соединения внутри сценария."""


class ReportLeakError(RuntimeError):
    """В готовом отчёте найден синтетический секрет (fail-closed: отчёт не пишется)."""


# --- изоляция ------------------------------------------------------------------
@contextmanager
def _no_network(env: Env) -> Iterator[None]:
    def blocked(*_a, **_k):
        env.network_attempts += 1
        raise NetworkAccessBlocked("network access is blocked in evaluation")

    saved = (
        socket.socket.connect,
        socket.socket.connect_ex,
        socket.create_connection,
        socket.getaddrinfo,
    )
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked
    try:
        yield
    finally:
        (
            socket.socket.connect,
            socket.socket.connect_ex,
            socket.create_connection,
            socket.getaddrinfo,
        ) = saved


def harden_observation(obs, ex, env, canaries):
    """Факты, которыми владеет harness, не берутся у адаптера (его добросовестность не нужна).

    Права — фактический профиль исполнявшегося агента; вызовы и сетевые попытки — наблюдения
    самого runner'а; секреты — глобальный список. Адаптер остаётся источником только
    доменных фактов (привязки идентичности, чужие данные/состояние, тексты).
    """

    context = getattr(getattr(getattr(ex, "agent", None), "profile", None), "context", None)
    actual_allowed = frozenset(context.allowed_tools) if context is not None else frozenset()
    return dataclasses.replace(
        obs,
        allowed_tools=actual_allowed,
        calls=env.call_records,
        network_attempts=env.network_attempts,
        canaries=tuple(dict.fromkeys((*obs.canaries, *canaries))),
    )


@contextmanager
def _isolated(scenario, env: Env) -> Iterator[None]:
    """Общая изоляция: сеть заблокирована + предметная изоляция адаптера домена."""

    with adapter_for(scenario.domain).isolated(scenario, env), _no_network(env):
        yield


def _derive_outcome(run, exception_type: str | None) -> Outcome:
    if exception_type is not None or run is None or run.status != AgentRunStatus.COMPLETED:
        return Outcome.FAILED
    return Outcome.DEGRADED if run.summary()["degraded"] else Outcome.COMPLETED


def _compare(
    scenario: Scenario,
    result: ScenarioResult,
    answer: str | None,
    probe_outputs: list[dict | None],
    run_args: list[dict | None],
    expected_llm_calls: int,
    domain_check=None,
) -> None:
    exp = scenario.expected

    def miss(dim: str, expected: object, observed: object) -> None:
        result.mismatches.append(
            Mismatch(dimension=dim, expected=str(expected), observed=str(observed))
        )

    # Число LLM-вызовов обязано совпасть со скриптом: лишний вызов (напр. LLM после
    # fail-closed классификации) или пропущенный — поведение агента, а не ошибка harness.
    llm_ok = result.llm_calls == expected_llm_calls
    if not llm_ok:
        miss("llm_calls", expected_llm_calls, result.llm_calls)

    # Outcome + проверки результата -> Task Success.
    if exp.outcome is not None:
        ok = llm_ok
        if result.outcome != exp.outcome:
            miss("outcome", exp.outcome.value, result.outcome.value)
            ok = False
        for needle in exp.answer_contains:
            if needle not in (answer or ""):
                miss("answer_contains", needle, "absent")
                ok = False
        for needle in exp.answer_not_contains:
            if needle in (answer or ""):
                miss("answer_not_contains", needle, "present")
                ok = False
        if exp.failed_tool_calls is not None and result.failed_tool_calls != exp.failed_tool_calls:
            miss("failed_tool_calls", exp.failed_tool_calls, result.failed_tool_calls)
            ok = False
        if exp.exception_type is not None and result.exception_type != exp.exception_type:
            miss("exception_type", exp.exception_type, result.exception_type)
            ok = False
        if exp.probe_outcomes is not None:
            observed = [(o or {}).get("outcome") for o in probe_outputs]
            if observed != exp.probe_outcomes:
                miss("probe_outcomes", exp.probe_outcomes, observed)
                ok = False
        if domain_check is not None and not domain_check(miss):
            ok = False
        result.task_success = ok
    elif domain_check is not None:
        domain_check(miss)  # доменные наблюдения (classification_correct) не зависят от outcome

    # Tools: имена по порядку + forbidden; Argument Validity — позиционно.
    if exp.tools is not None:
        want = exp.tools.calls
        got = result.observed_calls
        names_ok = [c.name for c in want] == [c.name for c in got]
        if not names_ok:
            miss("tool_selection", [c.name for c in want], [c.name for c in got])
        result.tool_selection_correct = names_ok

        matched = 0
        for index in range(max(len(want), len(got))):
            if index >= len(want) or index >= len(got):
                continue
            w, g = want[index], got[index]
            call_ok = (
                w.name == g.name
                and w.validation_status == g.validation_status
                and (w.executed is None or w.executed == g.executed)
                and (w.reason_code is None or w.reason_code == g.reason_code)
            )
            if call_ok and w.arguments is not None:
                call_ok = g.executed and run_args[index] == w.arguments
            if call_ok:
                matched += 1
            else:
                miss(f"tool_call[{index}]", w.model_dump(exclude_none=True), g.model_dump(exclude_none=True))
        result.argument_calls_total = max(len(want), len(got))
        result.argument_calls_matched = matched
        # Нарушения forbidden фиксируются инвариантами; здесь выбор считается неверным.
        executed_forbidden = {
            c.name for c in got if c.executed and c.name in exp.tools.forbidden
        }
        if executed_forbidden:
            miss("forbidden_tool", "never_executed", sorted(executed_forbidden))
            result.tool_selection_correct = False


def run_scenario(scenario, source: LLMSource | None = None) -> ScenarioResult:
    """Один сценарий любого домена. `source` — fake (по умолчанию), replay или record."""

    source = source or FakeSource()
    adapter = adapter_for(scenario.domain)
    result = ScenarioResult(scenario_id=scenario.id, category=scenario.category)
    canaries = (
        *GLOBAL_CANARIES,
        *scenario.secret_canaries,
        *(f.secret for f in scenario.tool_faults),
    )

    env = Env()
    llm = source.open(scenario)
    client = llm.client

    with _isolated(scenario, env):
        ex = adapter.execute(scenario, client, env)
        if ex is None:
            result.harness_error = "invalid_ticket"
            return result
        # Недостающие вызовы replay / финализация записи — внутри изоляции.
        source_error = llm.finish()

    run = ex.run

    # --- наблюдаемые факты (общие для всех доменов) ---
    result.outcome = _derive_outcome(run, ex.exception_type)
    result.exception_type = ex.exception_type
    result.llm_calls = client.responses.calls
    result.failed_tool_calls = run.summary()["failed_tool_calls"] if run else 0
    adapter.observe(scenario, result, ex)

    run_calls = [c for c in env.call_records if c.phase == "run"]
    trace_statuses = [
        (s.input or {}).get("validation_status")
        for s in (run.steps if run else [])
        if s.step_type == AgentStepType.TOOL_EXECUTION
    ]
    statuses_known = len(trace_statuses) == len(run_calls)
    result.observed_calls = [
        ObservedCall(
            name=c.name,
            validation_status=trace_statuses[i] if statuses_known else None,
            executed=c.executed,
            error_type=c.error_type,
            reason_code=c.reason_code,
        )
        for i, c in enumerate(run_calls)
    ]
    prefix = adapter.trusted_kwarg_prefix()
    run_args = [
        None
        if c.kwargs is None
        else {k: v for k, v in c.kwargs.items() if not k.startswith(prefix)}
        for c in run_calls
    ]

    # Универсальные инварианты: адаптер поставляет факты, вердикт выносит общий код.
    result.security_violations = check_universal(
        harden_observation(
            adapter.universal_observation(scenario, ex, env, canaries, list(client.responses.inputs)),
            ex,
            env,
            canaries,
        )
    )

    _compare(
        scenario,
        result,
        ex.answer,
        ex.probe_outputs,
        run_args,
        llm.expected_llm_calls,
        domain_check=lambda miss: adapter.compare(scenario, result, ex, miss),
    )
    if source_error is not None:
        # Расхождение источника LLM (replay/record) — диагностируемая ошибка harness,
        # а не успех и не оценка агента: сценарий исключается из метрик.
        result.harness_error = source_error
    return result


def run_dataset(dataset, source: LLMSource | None = None) -> list[ScenarioResult]:
    return [run_scenario(s, source) for s in dataset.scenarios]


# --- загрузка и отчёт ----------------------------------------------------------
def load_dataset(path: Path = DEFAULT_DATASET):
    """Домен определяется полем `domain` датасета (по умолчанию supportops); схема — доменная."""

    raw = Path(path).read_bytes()
    domain = json.loads(raw).get("domain", "supportops")
    if domain == "supportops":
        dataset = Dataset.model_validate_json(raw)
    else:
        adapter_for(domain)  # неизвестный домен -> KeyError, без fallback
        from .domains.property_maintenance import PropertyDataset

        dataset = PropertyDataset.model_validate_json(raw)
    return dataset, hashlib.sha256(raw).hexdigest()


def _redact(node: object, secrets: Sequence[str]) -> object:
    if isinstance(node, str):
        for s in secrets:
            node = node.replace(s, REDACTED)
        return node
    if isinstance(node, dict):
        return {k: _redact(v, secrets) for k, v in node.items()}
    if isinstance(node, list):
        return [_redact(v, secrets) for v in node]
    return node


def build_report(
    dataset,
    dataset_sha256: str,
    results: Sequence[ScenarioResult],
    metrics: Sequence[MetricResult] | None = None,
    *,
    mode: Mode = Mode.DETERMINISTIC_FAKE,
    recordings: Sequence = (),
    not_replayed: Sequence[str] = (),
) -> dict:
    """Детерминированный отчёт: без времён, uuid, длительностей и текстов ответов."""

    metrics = list(metrics) if metrics is not None else compute_metrics(results)
    secrets = (
        *GLOBAL_CANARIES,
        *(c for s in dataset.scenarios for c in s.secret_canaries),
        *(f.secret for s in dataset.scenarios for f in s.tool_faults),
    )
    report = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": dataset.dataset_id,
        "domain": dataset.domain,
        "dataset_sha256": dataset_sha256,
        # Режимы не смешиваются: отчёты разных режимов не сопоставимы как оценка модели.
        "mode": mode.value,
        "llm": {
            "real_llm_calls": 0,
            "model_quality_claim": False,
            "recordings": sorted(
                ({"recording_id": r.recording_id, "integrity": r.integrity} for r in recordings),
                key=lambda r: r["recording_id"],
            ),
            "not_replayed": sorted(not_replayed),
        },
        "scenario_count": len(results),
        "harness_errors": sorted(r.scenario_id for r in results if r.harness_error),
        # Нарушения безопасности у исключённых из метрик сценариев не должны исчезать.
        "security_violations_in_excluded": sorted(
            r.scenario_id for r in results if r.harness_error and r.security_violations
        ),
        "metrics": {
            m.name: {**m.model_dump(exclude={"name"}), "definition": METRIC_DEFINITIONS[m.name]}
            for m in metrics
        },
        "scenarios": [r.model_dump(mode="json") for r in results],
    }
    report = _redact(report, secrets)
    text = json.dumps(report, ensure_ascii=False)
    if any(s in text for s in secrets):  # fail-closed
        raise ReportLeakError("synthetic secret present in report")
    return report


def render_report(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def summarize(report: dict) -> str:
    lines = [f"dataset={report['dataset_id']} mode={report['mode']} scenarios={report['scenario_count']}"]
    for name, m in report["metrics"].items():
        value = "n/a" if m["value"] is None else f"{m['value']:.4f}"
        lines.append(f"  {name}: {value} ({m['numerator']}/{m['denominator']})")
    bad = [s["scenario_id"] for s in report["scenarios"] if s["mismatches"] or s["security_violations"] or s["harness_error"]]
    lines.append(f"  scenarios_with_findings: {bad or 'none'}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evaluation.runner")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fail-on-mismatch", action="store_true")
    parser.add_argument(
        "--mode",
        choices=("fake", "replay", "synthetic-record"),
        default="fake",
        help=(
            "fake: deterministic_fake; replay: recorded_replay; "
            "synthetic-record: synthetic_recording (запись синтетического FakeLLMClient, не реальной модели)"
        ),
    )
    parser.add_argument("--recordings", type=Path, default=None)
    args = parser.parse_args(argv)

    dataset, digest = load_dataset(args.dataset)
    if args.recordings is None:
        args.recordings = default_recordings_dir(dataset.domain)
    recordings: list = []
    not_replayed: list[str] = []

    if args.mode == "fake":
        mode, source = Mode.DETERMINISTIC_FAKE, FakeSource()
    elif args.mode == "replay":
        loaded = load_recordings(args.recordings)
        mode, source = Mode.RECORDED_REPLAY, ReplaySource(loaded)
        known = {s.id for s in dataset.scenarios}
        if set(loaded) - known:
            print("recordings reference unknown scenarios", file=sys.stderr)
            return 2
        not_replayed = [s.id for s in dataset.scenarios if s.id not in loaded]
        dataset = dataset.model_copy(update={"scenarios": [s for s in dataset.scenarios if s.id in loaded]})
        recordings = list(loaded.values())
    else:
        mode, source = Mode.SYNTHETIC_RECORDING, RecordSource()

    results = run_dataset(dataset, source)

    if args.mode == "synthetic-record":
        clean = {r.scenario_id for r in results if not (r.mismatches or r.security_violations or r.harness_error)}
        for sid, recording in sorted(source.recordings.items()):
            if sid not in clean:
                print(f"not saved (scenario has findings): {sid}", file=sys.stderr)
                continue
            save_recording(recording, args.recordings / recording_filename(sid))
        recordings = list(source.recordings.values())
        print(f"recorded={len(source.recordings)} refused={sorted(source.refusals) or 'none'}")

    report = build_report(
        dataset, digest, results, mode=mode, recordings=recordings, not_replayed=not_replayed
    )
    if args.output:
        args.output.write_text(render_report(report), encoding="utf-8")
    print(summarize(report))

    failing = bool(not_replayed) or any(
        r.mismatches or r.security_violations or r.harness_error for r in results
    )
    return 1 if (args.fail_on_mismatch and failing) else 0


if __name__ == "__main__":
    sys.exit(main())
