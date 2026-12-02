# Handoff Claude 3 → Claude 1: интегрированный SEC-004 (к G3)

Ветка `e2/p03-c3-domain`, baseline `23a6947`. **Для интеграции брать HEAD ветки** (хэш — в отчёте; код проверок — `ecf1fb8`). Merge/push не выполнялись.

## Что добавлено (только `tests/security_eval/**` и `docs/evaluation/**`)
`src/`, `evaluation/`, recordings, datasets, замороженные контракты, `tests/conftest.py`, `tests/tenancy/**`, `tests/integration/**`, MONOLITH, `state.json` — **не изменялись**.
Запуск: `HERMES_TEST_DATABASE_URL=… HERMES_REQUIRE_PG=1 uv run pytest tests/security_eval` (93 теста, ~45 с; без PG — 41 passed, 52 skipped). 20 повторов T3: `SEC004_CLAIM_REPEATS=20`.

## Что нужно от К1 (не делалось мной: чужая зона)
1. `tests/tenancy/hx1_criteria.py::IMPLEMENTED` / `test_hx1_skeleton.py`: скелеты T4, T5, T7, T8, T10 (и вклад в T3, T9) всё ещё strict xfail. Указать на проверки: T4 → `test_sec004_integrated_checks.py::[state_isolation]` + `tests/test_no_global_business_state.py`; T5 → `[tool_authorization]`, `[no_bypass]`, G2-02/03; T7 → `[identifier_collision_isolation]`, `[foreign_equals_nonexistent]`; T8 → G2-01/02, `[tenant_enforcement]`; T10 → `[trace_privacy]`, G2-07. Вердикт — не «confirmed»: см. `sec-004-integrated-evidence.md` §5.
2. **F-1** (ядро): ключи trace не фильтруются; решение по контракту v1.1 — за К1.
3. **F-2**: поправить ложную часть теста `X-Tenant-Id` в `test_g2_vertical_pg.py` и формулировку D25.
4. Интеграция: `tests/security_eval/conftest.py` реэкспортирует PG-фикстуры из `tests/integration/conftest.py` (через `tests.integration.conftest`); при переносе фикстур обновить импорт.

## Повторить после нового механизма запуска (К2)
G2-02 (исполнитель), G2-04, G2-05, G2-06 (20 повторов) и `test_hx1_mt_integrated_verdict.py`; точка подмены — `IntegratedRig.executor()`.

## Состояние
Регресс на PG 17: **1930 passed, 0 skipped, 9 xfailed** (xfail — скелеты К1). Отчёты fake/replay 27+21 побайтно равны `23a6947` и `354d095`.
