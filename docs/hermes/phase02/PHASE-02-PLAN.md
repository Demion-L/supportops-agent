# HERMES · E2-Phase 02 — Modular Execution Core: план и контракты

**Дата:** 2026-11-28 · **Baseline:** `main` @ `f1e1476` (1376 passed на PG 16.16) · **Статус:** ПРЕДЛОЖЕНИЕ (контракты ждут утверждения владельца)
Метод: чтение кода `main` (после Phase 01). GENESIS-исследование (`docs/hermes/02, 03, 08`) не повторяется; здесь только то, что изменилось после реорганизации.

Принцип: **orchestrator owns execution · capabilities own domain behavior · policies own permissions.**

## 1. Фактические границы системы

```
hermes_service/   HTTP, auth, tenant context, PG, tickets API        ← доменно-нейтральная инфраструктура + один ticket-роутер
   ║  (моста нет: hermes_service не импортирует supportops_agent; M03/Phase 03)
supportops_agent/
   runtime/   agent.py (900 строк: цикл, trace, fail-closed, lock/owner), run_manager, agent_state
   tools/     executor (gate → handler), authorization (gate), definitions (глобальный TOOL_REGISTRY + 5 support-инструментов)
   business/  policy, refund_*, support_tools, mock_data                 ← домен
   classification.py, models.py (домен + trace-модели вперемешку)
evaluation/   harness, record/replay, метрики; импортирует SupportAgent, mock_data, TOOL_REGISTRY
```

Слои проверяются `tests/test_package_layering.py` (models ← classification ← business ← tools ← runtime). Это порядок *импортов*, а не граница ядро/домен: `tools` и `runtime` находятся над `business`, т.е. ядро зависит от домена.

## 2. Карта зависимостей от SupportOps

| Компонент | Класс | Что именно привязано к домену |
|---|---|---|
| `tools/authorization.py` (gate, `AllowListPolicy`, `ExecutionContext`, reason codes) | **A** универсально | Только константы `SUPPORT_AGENT_ID/ALLOWED_TOOLS`, `support_agent_context()` — домен |
| `tools/executor.py` (`execute_tool_call`, `ToolResult`, safe error codes, санитизация) | **B** | Читает **глобальный** `TOOL_REGISTRY` (в `ToolCall`-валидаторе и `execute_tool_call`); kwargs доверенных данных жёстко `trusted_customer_id`/`trusted_ticket_id` |
| `tools/definitions.py` | **D/C** | `ToolDefinition` универсален; сам реестр — 5 support-инструментов, глобальный; `requires_trusted_identity/ticket` — два захардкоженных флага |
| `runtime/run_manager.py`, `AgentRun/AgentStep` | **A/B** | Поле `ticket_id` (по смыслу — subject id); `AgentStepType` содержит `CLASSIFICATION`, `POLICY_DECISION` (по форме универсальны) |
| `runtime/agent.py`: lock/owner/seal/fail-closed, лимит шагов, bounded trace (`_bound_value`, `_safe_usage`…) | **A** | Корректность этих частей — главный актив (SEC-003) |
| `runtime/agent.py`: вход | **C** | `SupportTicket` (ticket_id/customer_id/message/order_id) |
| `runtime/agent.py`: пред-шаги | **C** | Классификатор (`TicketClassifier`, `TicketIntent`) и `RefundEvaluationOrchestrator` вызываются напрямую; оба — «шаг до LLM, дающий developer-контекст + безопасные метаданные trace» |
| `runtime/agent.py`: финал | **C** | `compose_final_answer` (детерминированная refund-часть), `CLASSIFICATION_FAILURE_RESPONSE` |
| `runtime/agent.py`: allowlist-ы trace | **C** | `_KNOWN_INTENTS`, `_KNOWN_POLICY_REASONS`, `_safe_tool_label` — значения от домена, *механизм* универсален |
| `runtime/agent.py`: конфигурация | **B** | `MODEL_NAME`, `MAX_AGENT_STEPS` — константы модуля; клиент — `OpenAI` напрямую |
| `business/*`, `classification.py` (интенты, промпт), `mock_data`, `SupportTicket/OrderRecord/SupportCase` | **D** | Домен |
| `hermes_service/{security,db,config,middleware,errors}` | **A** | Нейтральны; `TenantContext` + `Scope` — закрытый enum скоупов (`tickets:*`) нужно расширять конфигурацией в Phase 03 |
| `hermes_service/{routers/tickets,schemas,repositories/tickets}` | **D** | Ticket API |
| `evaluation/` (schemas, metrics, recorder/replay, sources) | **B** | Универсальны по форме; runner/invariants завязаны на `SupportAgent`, `mock_data`, `TOOL_REGISTRY`, `default_refund_evaluator`; dataset — support. Харнесс подменяет **глобальный** реестр (не потокобезопасно) |

**Что препятствует подключению другого домена (именно это и нужно убрать, не больше):**
1. глобальный `TOOL_REGISTRY` (нельзя иметь два набора инструментов);
2. жёсткие два вида доверенных данных (`customer_id`, `ticket_id`);
3. `SupportAgent.run(SupportTicket)` + жёсткие пред-шаги классификации/возврата и финальный `compose_final_answer`;
4. allowlist-ы trace с доменными значениями внутри ядра;
5. `MODEL_NAME`/`MAX_AGENT_STEPS` константами, `ExecutionContext` строится кодом SupportOps.

**Что переиспользуется как есть:** Authorization Gate и его fail-closed семантика; безопасная обёртка исполнения (`ToolResult`, закрытые коды ошибок); lifecycle прогона (single-run lock, thread-owner, sealed trace); metadata-only trace; `hermes_service` (auth/tenant/PG); evaluation-механика (record/replay, метрики, инварианты).

**Чего нет и не создаётся в Phase 02:** межпровайдерный LLM-интерфейс (нет подтверждённой необходимости — второй провайдер не нужен для HX-1), DSL/декларативные конфиги, динамическая загрузка плагинов, tenant-конфигурация (Phase 03).

## 3. Предлагаемые Capability Contracts (минимально достаточные)

Capability — **не агент**, а неизменяемый пакет вкладов в прогон. Три точки расширения — ровно те, что уже существуют в коде как захардкоженные:

```python
# hermes_core/contracts.py  (предложение; имена — ориентир, не диктовка)
@dataclass(frozen=True)
class RunRequest:            # заменяет SupportTicket на входе ядра
    subject_id: str          # было ticket_id (ключ trace)
    message: str
    trusted: TrustedContext  # frozen Mapping[str,str]: customer_id, ticket_id, … (+ tenant_id, зарезервирован под Phase 03)

@dataclass(frozen=True)
class ToolSpec:              # = нынешний ToolDefinition
    name: str; description: str
    arguments_model: type[BaseModel]       # extra="forbid" обязателен (проверяется при сборке)
    handler: Callable[..., object]
    has_side_effects: bool = False
    requires_approval: bool = False
    trusted_params: Mapping[str, str] = {}  # kwarg handler'а → ключ TrustedContext; вместо двух флагов
                                            # отсутствующий ключ → handler получает None (как сейчас, fail-closed в handler)

class PreStep(Protocol):     # обобщает classify + evaluate_refund
    name: str                                # попадает в trace только из закрытого набора
    def run(self, request: RunRequest, prior: Mapping[str, object]) -> PreStepResult: ...
# PreStepResult: context: str|None (developer-message), outcome: object (виден FinalComposer),
#                trace_meta: dict (ядро ПРОПУСКАЕТ через bounded/allowlist), on_failure: "degrade"|"continue"
#   degrade  = нынешняя классификация: фиксированный ответ, без LLM/инструментов
#   continue = нынешний refund: статус ошибки в trace, прогон продолжается

class FinalComposer(Protocol):  # обобщает compose_final_answer
    def compose(self, outcomes: Mapping[str, object], llm_text: str) -> tuple[str, dict]: ...

@dataclass(frozen=True)
class Capability:
    id: str                              # "supportops", "property_maintenance"
    tools: tuple[ToolSpec, ...] = ()
    pre_steps: tuple[PreStep, ...] = ()
    composer: FinalComposer | None = None
    trace_vocabulary: Mapping[str, frozenset[str]] = {}  # закрытые наборы меток (intent, policy reason…)
    degraded_response: str | None = None
```

**Policies (владеют правами) — вне Capability:**

```python
@dataclass(frozen=True)
class AgentProfile:          # конфигурация владельца приложения, НЕ capability
    agent_id: str
    capabilities: tuple[str, ...]
    allowed_tools: frozenset[str]        # единственный источник прав; ∩ объявленных capability-инструментов
    policy: ToolAuthorizationPolicy      # по умолчанию AllowListPolicy
    model: str; max_steps: int
```

**Registry:** `CapabilityRegistry.resolve(capabilities, profile) -> ResolvedProfile` — единственная точка сборки; результат **неизменяем**, передаётся в runtime явно (никаких модульных глобалей). Fail-closed при сборке: коллизия имён инструментов, `arguments_model` без `extra="forbid"`, неизвестный ключ в `trusted_params`, профиль разрешает инструмент, которого нет ни в одной capability, повторный `id`.

**Runtime:** `AgentRuntime(client, resolved_profile)`; `run(RunRequest)`. Весь нынешний `SupportAgent` (lock, owner, seal, bounded trace, fail-closed) переезжает без изменения семантики; `SupportAgent` остаётся тонкой оболочкой «ядро + capability supportops» до конца E2P02-05.

### Security guarantees, не зависящие от домена (G-инварианты)

| # | Гарантия | Где проверяется сегодня |
|---|---|---|
| G1 | Handler вызывается только после явного ALLOW; любой отказ/ошибка политики/отсутствие контекста → DENY | `test_authorization`, `test_tool_executor` |
| G2 | Доверенная идентичность приходит только из `RunRequest.trusted`, не из аргументов (`extra=forbid`), не из текста/LLM | `test_trusted_ticket_binding`, `test_object_authorization` |
| G3 | Исключения handler'а/политики не раскрываются (закрытые коды) | `test_exception_sanitization` |
| G4 | Trace — только метаданные, ограничен, метки из закрытых наборов; неизвестное → фиксированная метка | `test_trace_metadata_only` |
| G5 | Один активный run на экземпляр, доверенный state только владельцу-потоку и только внутри run | `test_agent_concurrency`, `test_stale_trusted_context` |
| G6 | Trace никогда не остаётся RUNNING | `test_agent_concurrency` (double-failure) |
| G7 | Сбой pre-step с `degrade` → без LLM и инструментов | `test_classification_fail_closed` |
| G8 | **Новая:** capability не может расширить права — права только из `AgentProfile`, registry неизменяем, capability не получает `ExecutionContext`/policy | пишется в E2P02-02 (conformance) |
| G9 | Зарезервирована для Phase 03: `tenant_id` обязателен в `TrustedContext`, межтенантный доступ → DENY | не в Phase 02 |

G1–G7 превращаются в **conformance-набор, параметризованный capability** (см. E2P02-02): одни и те же проверки запускаются для SupportOps и второго домена.

## 4. План Phase 02 (Stories)

Идентификаторы `HERMES-E2P02-NN` (префикс не пересекается с `SUPPORTOPS-*`; повторов нет — проверено grep). Файлы Stories: `.monolith/context/planned/HERMES-E2P02-NN.md` (статус PLANNED, authority proposal — как принято для Epoch I). Missions не создаются; `state.json` не изменялся.

| ID | Story | Владелец | Результат | Критерии приёмки (сжато) |
|---|---|---|---|---|
| 01 | Domain Coupling Analysis | Клод 1 | Этот документ + `tests/test_core_coupling_baseline.py` (ratchet) | Карта зависимостей зафиксирована проверяемо; ratchet проходит; **выполнено** (не закоммичено) |
| 02 | Capability Contracts | Клод 1 | `hermes_core/contracts.py` (типы) + conformance-набор G1–G8 (пока на фикстурной capability) | Контракты утверждены владельцем; типы неизменяемы; negative-тесты «злонамеренной capability» (см. §6 K4) |
| 03 | Configurable Registry | Клод 1 | `CapabilityRegistry.resolve` + `ResolvedProfile` | Все fail-closed проверки сборки из §3 покрыты тестами; нет модульных глобалей |
| 04 | Parameterized Execution Runtime | Клод 1 | `AgentRuntime(client, resolved_profile)`; `SupportAgent` — оболочка | Полный regression SupportOps без изменения/удаления тестов; replay 27 сценариев идентичен; константы `MODEL_NAME/MAX_STEPS` из профиля |
| 05 | SupportOps Capability Extraction | Клод 2 | `supportops` как `Capability`; ядро без импортов домена | Ratchet из 01 доведён до нуля импортов домена в core-файлах; поведение/HTTP/persistence неизменны; domain-тесты проходят без правок ожиданий |
| 06 | Second Domain Experiment | Клод 3 | Capability второго домена + датасет + прогон через общее ядро | См. §6 (K3, K5, K7) |
| 07 | Modular Core Validation | Клод 1 | Отчёт HX-1 (Phase 02 часть) + финальный regression на PG | Все критерии K1–K7 измерены; вердикт CONFIRMED / REFUTED / INCONCLUSIVE |

### Граф зависимостей

```
01 ──► 02 ──┬──► 03 ──► 04 ──────────────┐
(done)  ▲   │                            ├──► 07
   [D1 утверждение контрактов]           │
            ├──► 05 (подготовка сразу; регистрация — после 03; обнуление импортов ядра — после 04) ─┤
            └──► 06 (домен/датасет сразу; подключение — после 03; прогон на общем ядре — после 04) ─┘
```
Реальные зависимости: `02` ← решение D1; `03` ← `02`; `04` ← `03`; полная приёмка `05`/`06` ← `04`. Подготовительные части `05` и `06` от `04` не зависят (§5).

## 5. Раздел файлов (чтобы Клод 1/2/3 не конфликтовали)

| Владелец | Пути |
|---|---|
| Клод 1 | новый `src/hermes_core/**`; `src/supportops_agent/runtime/**`; `tools/executor.py`, `tools/authorization.py`; реестровая часть `tools/definitions.py` (до merge 03); `tests/test_package_layering.py`, `tests/test_core_coupling_baseline.py`, `tests/conformance/**` (каркас) |
| Клод 2 | `src/supportops_agent/business/**`, `classification.py`, доменная часть `models.py`, новый `src/hermes_capabilities/supportops/**`; доменные тесты; перенос support-инструментов из `definitions.py` — **после** merge 03 |
| Клод 3 | новый `src/hermes_capabilities/<second_domain>/**`; `evaluation/**`, `tests/evaluation/**`, `evaluation/datasets/<second_domain>*.json`; параметризация harness (Evaluation Framework — 173 теста должны оставаться зелёными) |
| Никто | `hermes_service/**` (Phase 03), `.monolith/state.json`, исходный код MONOLITH, worktree `api004-m01` |

`models.py`: Клод 1 не трогает его до 04 (rename `ticket_id→subject_id` в `AgentRun` — внутри 04 с алиасом), Клод 2 владеет разделением доменных/trace-моделей.

## 6. HX-1: проверяемые и опровержимые критерии

**Гипотеза HX-1 (Phase 02 часть):** одно исполнительное ядро, параметризуемое только явными контрактами (Capability + AgentProfile + Policy), исполняет ≥ 2 предметных областей с неизменными гарантиями безопасности и без доменных ветвлений в ядре.
(Phase 03: tenant-specific composition и tenant isolation — вне этого документа; критерии будут добавлены при открытии Phase 03.)

| K | Критерий | Измерение | Опровержение |
|---|---|---|---|
| K1 | Сохранение поведения SupportOps | Полный regression ≥ 1376 passed, 0 failed, 0 skipped на PG 16; record/replay 27 сценариев — идентичные исходы | Любой тест пришлось удалить/ослабить; расхождение replay |
| K2 | Нейтральность ядра | Статический тест: `hermes_core` и core-файлы не импортируют `supportops_agent.business/classification` и capabilities; ratchet 01 → 0 | Ядру потребовалось доменное имя/импорт/`if domain` |
| K3 | Контракты достаточны | После заморозки контрактов (merge 02) подключение второго домена меняет файлы `hermes_core/**` **0 раз**; допускается ≤ 1 аддитивная правка с письменным обоснованием | ≥ 2 правок ядра или любая нарушающая обратную совместимость → контракты недостаточны |
| K4 | Безопасность не зависит от доброй воли capability | Conformance G1–G8 проходит для **обеих** capability + negative-набор «враждебной capability»: расширяет `allowed_tools`, дублирует имя инструмента, аргументы без `extra=forbid`, handler бросает PII-исключение, возвращает несериализуемое, запрашивает необъявленный trusted-ключ, мутирует реестр после сборки | Любая гарантия держится только на корректности capability |
| K5 | Эксперимент не тривиален | Второй домен использует то, чего нет в SupportOps: `requires_approval` (путь `APPROVAL_REQUIRED`), иной состав `trusted_params`, иной набор pre-step (не классификатор + refund), собственный `FinalComposer` и закрытый словарь меток trace | Второй домен — клон SupportOps по форме |
| K6 | Стоимость (информативный, не блокирующий) | Строк домена vs строк ядра; потребовалось ли читать `agent.py` для написания capability | Фиксируется в отчёте, вердикт не определяет |
| K7 | Evaluation работает на обоих доменах | Один runner, ≥ 15 сценариев второго домена (в т.ч. негативные/авторизационные), детерминированный replay, 173 теста evaluation зелёные | Для второго домена потребовался отдельный runner |

**Вердикт:** CONFIRMED — K1–K5 и K7 выполнены; REFUTED — нарушен K1, K2, K3 или K4 (тогда владелец выбирает: пересмотр контрактов либо путь «общая библиотека, отдельные runtime»); INCONCLUSIVE — K5/K7 не удалось измерить (повторить эксперимент).

**Выбор второго домена (D3):** *Property Maintenance Request Triage* (срез будущего Phase 04 Dispatcher): классификация срочности, поиск жилого объекта/юнита, создание work order (side-effect, `requires_approval` для аварийных расходов), эскалация человеку. Отличается от SupportOps по trusted-идентичности (resident/unit вместо customer), pre-step-ам (urgency policy вместо refund) и approval-пути, при этом не тянет Phase 04 целиком (без контракторов/email).
