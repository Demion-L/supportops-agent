# Рабочий пакет — Клод 2: SupportOps Capability (HERMES-E2P02-05)

Контекст: `docs/hermes/phase02/PHASE-02-PLAN.md` (читать §2, §3, §5). Принцип: *orchestrator owns execution, capabilities own domain behavior, policies own permissions.*

## Цель
Превратить доменную часть SupportOps (классификация, refund-политика, support-инструменты, доменные модели) в самодостаточную Capability так, чтобы ядро не знало о домене, а поведение SupportOps осталось прежним.

## Ожидаемый результат
- `hermes_capabilities/supportops/` (имя пакета — предложение, см. решение D2): `Capability`, собирающая 5 инструментов, пред-шаги (классификация — режим `degrade`; оценка возврата — режим `continue`), `FinalComposer` (refund-часть ответа), закрытые словари меток trace, `degraded_response`.
- Доменные модели (`SupportTicket`, `OrderRecord`, `SupportCase`, enum'ы) отделены от trace-моделей (`AgentRun/AgentStep`).
- Core-файлы (`runtime/*`, `tools/executor.py`, `tools/authorization.py`) не импортируют домен: ratchet `tests/test_core_coupling_baseline.py` доведён до нулей (правится *осознанно*, вместе с Клодом 1).

## Критерии приёмки
1. Полный regression на PG 16: ≥ 1376 passed, 0 failed, 0 skipped; ни один существующий тест не удалён и не ослаблен (изменение *импортов* допустимо, ожиданий — нет).
2. Record/replay 27 сценариев SupportOps — идентичные исходы и trace-последовательности.
3. Поведение handler'ов, refund-политики, ответов и reason codes неизменно; HTTP API и persistence не затронуты.
4. Conformance-набор G1–G8 (пишет Клод 1) проходит для SupportOps capability без исключений.
5. Capability не получает `ExecutionContext`/policy и не может расширить права (G8).

## Необходимые контракты
Черновик §3 плана: `Capability`, `ToolSpec` (`trusted_params`), `PreStep` (`degrade`/`continue`), `FinalComposer`, `trace_vocabulary`. **Не утверждены (D1)** — реализацию против них не начинать до утверждения; изменения контракта ведёт Клод 1.

## Реальные зависимости
- Подготовка (можно сейчас, независимо от D1): определить границу извлечения, перечень доменных символов в `models.py`, зафиксировать characterization-тесты там, где доменное поведение сегодня покрыто только через `SupportAgent`.
- Регистрация capability и перенос определений инструментов из `tools/definitions.py` — после merge E2P02-03 (Клод 1 владеет реестровой частью этого файла до тех пор).
- Обнуление доменных импортов в `runtime/agent.py` — после E2P02-04.

## Условия начала реализации
D1 утверждён; контракты заморожены (merge E2P02-02). До этого — только подготовка. Работать в отдельном worktree от `e2/phase02-modular-core`. Пути, которыми владеет Клод 2, перечислены в плане §5; `runtime/**` и `hermes_core/**` не править — оформить запрос Клоду 1.

## Свобода исполнителя
Структура модулей внутри capability, порядок переноса, имена внутренних функций, способ разделения `models.py` — на усмотрение исполнителя при соблюдении критериев.
