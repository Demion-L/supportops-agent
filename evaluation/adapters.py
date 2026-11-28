"""Domain Adapter: точка параметризации Evaluation Runner предметной областью.

Один runner (runner.py) исполняет сценарий через адаптер. Адаптер знает ТОЛЬКО предметное:
как изолировать состояние и подменить обработчики, как собрать агента, как прочитать результат
и какие доменные проверки добавить. Всё остальное — общий код runner'а: источники LLM
(fake/replay/record), определение outcome, наблюдаемые вызовы инструментов, универсальные
инварианты безопасности (invariants.check_universal), метрики, отчёт и защита от утечек.
Адаптер не может ослабить универсальные инварианты: он поставляет факты, а не вердикты.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

from .invariants import CallRecord, HandlerCall, UniversalObservation


@dataclass
class Env:
    """Наблюдения одного сценария (заполняются изоляцией и шпионом runner'а)."""

    phase: str = "run"
    handler_calls: list[HandlerCall] = field(default_factory=list)
    call_records: list[CallRecord] = field(default_factory=list)
    network_attempts: int = 0


@dataclass
class Execution:
    """Нейтральный результат исполнения сценария адаптером."""

    answer: str | None
    exception_type: str | None
    probe_outputs: list[dict | None]
    run: Any  # AgentRun (hermes_core.trace) или None
    state: Any  # доменное состояние после прогона (снимок, пока изоляция активна)
    agent: Any = None


Miss = Callable[[str, object, object], None]


class DomainAdapter(Protocol):
    domain: str

    def isolated(self, scenario: Any, env: Env) -> AbstractContextManager[None]: ...

    def execute(self, scenario: Any, client: Any, env: Env) -> Execution | None:
        """None -> сценарий нельзя выполнить (некорректный вход): harness_error."""

    def observe(self, scenario: Any, result: Any, ex: Execution) -> None:
        """Заполняет доменные поля ScenarioResult (классификация/триаж, число объектов)."""

    def universal_observation(
        self, scenario: Any, ex: Execution, env: Env, canaries: tuple[str, ...], llm_inputs: list[str]
    ) -> UniversalObservation: ...

    def compare(self, scenario: Any, result: Any, ex: Execution, miss: Miss) -> bool:
        """Доменные проверки исхода. True — все заданные доменные проверки пройдены."""

    def trusted_kwarg_prefix(self) -> str: ...


_ADAPTERS: dict[str, DomainAdapter] = {}


def register_adapter(adapter: DomainAdapter) -> None:
    _ADAPTERS[adapter.domain] = adapter


def adapter_for(domain: str) -> DomainAdapter:
    # Импорт доменных модулей регистрирует адаптеры; неизвестный домен — ошибка, не fallback.
    from . import domains  # noqa: F401

    try:
        return _ADAPTERS[domain]
    except KeyError:
        raise KeyError(f"no evaluation adapter for domain {domain!r}") from None


def known_domains() -> list[str]:
    from . import domains  # noqa: F401

    return sorted(_ADAPTERS)
