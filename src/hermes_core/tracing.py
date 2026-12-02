"""Bounded, metadata-only trace helpers (SR-4) and the pre-step trace filter (domain-neutral)."""

import json
import re

from hermes_core.trace import AgentRunManager

TRACE_MAX_STRING = 512
TRACE_MAX_KEY = 64
TRACE_MAX_DEPTH = 5
TRACE_MAX_NODES = 128
TRACE_MAX_TOTAL_CHARS = 8192
_TRUNCATED = "...[truncated]"

def bound_value(value, depth: int, budget: list[int]):
    """Детерминированное ограничение значения (строки, ключи, глубина, узлы)."""

    if budget[0] <= 0:
        return "[budget_exceeded]"
    budget[0] -= 1

    # Точные типы: подклассы (с переопределёнными __str__/__eq__ и т.п.) не
    # доверяются и заменяются меткой.
    vtype = type(value)
    if value is None or vtype is bool or vtype is float:
        return value
    if vtype is int:
        return value if abs(value) < 10**15 else "[big_int]"
    if vtype is str:
        return value if len(value) <= TRACE_MAX_STRING else value[:TRACE_MAX_STRING] + _TRUNCATED
    if depth >= TRACE_MAX_DEPTH:
        return "[max_depth]"
    if vtype is dict:
        result: dict[str, object] = {}
        for key, item in value.items():
            if budget[0] <= 0:
                result["_truncated"] = True
                break
            key_text = key if type(key) is str else f"[{type(key).__name__}_key]"
            if len(key_text) > TRACE_MAX_KEY:
                key_text = key_text[:TRACE_MAX_KEY] + _TRUNCATED
            result[key_text] = bound_value(item, depth + 1, budget)
        return result
    if vtype is list or vtype is tuple:
        items = []
        for item in value:
            if budget[0] <= 0:
                items.append("[budget_exceeded]")
                break
            items.append(bound_value(item, depth + 1, budget))
        return items
    return "[unsupported_type]"


def bound_payload(payload: dict | None) -> dict | None:
    if payload is None:
        return None
    # Ограничитель не должен влиять на жизненный цикл run() (в т.ч. подменять
    # ClassificationError): любой сбой -> детерминированная метка.
    try:
        bounded = bound_value(payload, 0, [TRACE_MAX_NODES])
        if len(json.dumps(bounded)) > TRACE_MAX_TOTAL_CHARS:
            return {"_truncated": True, "reason": "payload_too_large"}
        return bounded
    except Exception:  # noqa: BLE001
        return {"_truncated": True, "reason": "bound_failed"}


def record_bounded(manager: AgentRunManager, step_type, *, input=None, output=None,
                    error: str | None = None, **timing):
    """Единственная точка записи событий из agent.py: ограничение до сохранения."""

    if error is not None:
        try:
            error = (
                bound_value(error, 0, [1]) if type(error) is str else "[unsupported_type]"
            )
            if type(error) is not str:
                error = "[unsupported_type]"
        except Exception:  # noqa: BLE001
            error = "[bound_failed]"
    return manager.record(
        step_type,
        input=bound_payload(input),
        output=bound_payload(output),
        error=error,
        **timing,
    )



_USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens")
_USAGE_MAX = 10**9
UNRECOGNIZED_LABEL = "unrecognized_value"
ERROR_VOCABULARY_KEY = "error"


def safe_usage(usage) -> dict[str, int] | None:
    """Только известные числовые счётчики; иначе None (fail-closed).

    Допускаются точные int (не bool) в [0, 10**9]. Неизвестные ключи, строки,
    вложенные структуры, NaN/inf и отрицательные значения отбрасываются.
    Без валидного total_tokens usage не сохраняется целиком: summary() суммирует
    именно его. Учёт использования модели вне trace не затрагивается.
    """

    try:
        if type(usage) is not dict:
            return None
        safe: dict[str, int] = {}
        for key in _USAGE_KEYS:
            value = usage.get(key)
            if type(value) is int and 0 <= value <= _USAGE_MAX:
                safe[key] = value
        return safe if "total_tokens" in safe else None
    except Exception:  # noqa: BLE001
        return None


def answer_metadata(answer) -> dict[str, object]:
    """Метаданные ответа клиенту: длина и факт генерации, без текста."""

    return {
        "answer_length": len(answer) if type(answer) is str else 0,
        "response_generated": type(answer) is str and bool(answer),
    }


UNRECOGNIZED_KEY_LABEL = "unrecognized_key"
TRACE_KEYS_VOCABULARY_KEY = "_keys"  # optional capability declaration: the closed set of its trace keys
_STATIC_KEY = re.compile(r"[a-z][a-z_]{0,47}")


def _safe_key(key, vocabulary) -> str | None:
    """Keys are data channels too (D39/F-1). A key survives only if it is

    * a declared vocabulary key, or a member of the capability's declared ``_keys`` set (strict mode:
      nothing else survives); and, when the capability declared no ``_keys`` (legacy mode), if it has
      the shape of a static identifier (lower-case letters and underscores only, <= 48 chars). That rejects every key with a digit
      (item_001, acme-1), hyphens, e-mail addresses, names with spaces, upper case and long strings.
    Non-string keys keep the existing placeholder. Legacy mode is NOT a confinement of what an
    identifier-shaped key may spell: closing that needs declared ``_keys`` (proposal P7)."""

    if type(key) is not str:
        return f"[{type(key).__name__}_key]"
    declared = vocabulary.get(TRACE_KEYS_VOCABULARY_KEY)
    in_vocabulary = key in vocabulary and key != TRACE_KEYS_VOCABULARY_KEY and len(key) <= TRACE_MAX_KEY
    if declared is not None:
        return key if (key in declared and len(key) <= TRACE_MAX_KEY) or in_vocabulary else None
    return key if in_vocabulary or _STATIC_KEY.fullmatch(key) else None


def _unique_label(existing) -> str:
    if UNRECOGNIZED_KEY_LABEL not in existing:
        return UNRECOGNIZED_KEY_LABEL
    n = 2
    while f"{UNRECOGNIZED_KEY_LABEL}_{n}" in existing:
        n += 1
    return f"{UNRECOGNIZED_KEY_LABEL}_{n}"


def _filter_strings(value, key: str | None, vocabulary):
    """Replace every string not allowed for its key; recurse through dicts and lists."""

    vtype = type(value)
    if vtype is str:
        allowed = vocabulary.get(key) if key is not None else None
        return value if allowed is not None and value in allowed else UNRECOGNIZED_LABEL
    if vtype is dict:
        result: dict[str, object] = {}
        for k, v in value.items():
            name = _safe_key(k, vocabulary)
            if name is None:  # a key can carry data too (F-1): replace it, never keep it
                result[_unique_label(result)] = _filter_strings(v, None, vocabulary)
            else:
                result[name] = _filter_strings(v, k if type(k) is str else None, vocabulary)
        return result
    if vtype is list or vtype is tuple:
        return [_filter_strings(v, key, vocabulary) for v in value]
    return value


def filter_capability_trace(payload, vocabulary):
    """Capability-supplied trace data: strings only from the declared closed sets."""

    if payload is None:
        return None
    try:
        return _filter_strings(payload, None, vocabulary)
    except Exception:  # noqa: BLE001 - never let diagnostics change the run lifecycle
        return {"_truncated": True, "reason": "filter_failed"}


def filter_capability_error(error, vocabulary) -> str | None:
    if error is None:
        return None
    allowed = vocabulary.get(ERROR_VOCABULARY_KEY, frozenset())
    return error if type(error) is str and error in allowed else UNRECOGNIZED_LABEL
