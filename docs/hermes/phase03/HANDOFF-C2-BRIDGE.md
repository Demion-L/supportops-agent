# Handoff Клода 2 → Клод 1: Operational Execution Bridge (E2P03-06)

Baseline `23a6947` (ff-синхронизация без потери работы). Документ эксплуатации: `OPERATIONS-C2-EXECUTION-BRIDGE.md`.

## Что добавлено
| Компонент | Файл |
|---|---|
| Цикл `RunWorker` (drain / serve, stop, backoff при ошибках хранилища) | `src/hermes_service/execution/worker.py` |
| Generic CLI воркера `main(assemble, client)`, сигналы, коды выхода, отказ при устаревшей схеме | `src/hermes_service/worker.py` |
| `python -m hermes_service.db migrate` | `src/hermes_service/db/__main__.py` |
| Composition root Demo Mode (реальные фабрики/сторы/`DefaultTenantComposer`), `DemoClient` (fake LLM), `seed/submit/show` | новый пакет `src/hermes_demo/` |
| Запуск: `python -m hermes_demo.worker [--drain|--once|--max-runs N]` | `src/hermes_demo/worker.py` |

## Решения
1. **Опрос PG одним процессом**, без брокера/демона/потока в API (обоснование в OPERATIONS). Масштабирование — числом процессов; конкурентные экземпляры безопасны за счёт `PgRunStore`.
2. **Новый пакет `hermes_demo` вне `hermes_service`.** Причина: существующий guard `test_service_package_does_not_import_agent_sources` запрещает сервису любые упоминания `supportops_agent`; guard не ослаблялся, сервис остался доменно-нейтральным (новый тест: ни одного импорта capability/domain в `hermes_service`). `pyproject.toml` не менялся (`packages.find` подхватывает пакет).
3. Воркер **только Demo Mode**; `HERMES_DEMO_MODE=false` → выход 2. Live-клиент per tenant — Phase 08.
4. Воркер **никогда не меняет схему**: на устаревшей — выход 2 до любого захвата.
5. Замороженные контракты, `PgRunStore`, `MinimalRunExecutor`, миграции и все существующие тесты **не менялись**.

## Просьбы к Клоду 1
Решить, остаётся ли `hermes_demo` отдельным пакетом или переедет (например, в `evaluation/`/стенд); учесть в T11/layering, что `hermes_demo` — единственный пакет, соединяющий service, tenancy и capabilities.
