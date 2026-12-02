# Evaluation Harness — предложения по развитию (сохранены, не реализуются в Phase 03)

Концептуальная карта, **не** утверждённая нумерация Milestones. Story/Milestone IDs не менялись. EVAL-002 остаётся в Phase 08,
WP2 (Live Evaluation) не утверждён к реализации, EVAL-003 не изменялся. Платных LLM-вызовов нет.

## Что различать (не взаимозаменяемо)
| Направление | Что измеряет | Состояние |
|---|---|---|
| Deterministic System Evaluation | логика агента + инварианты на скриптованном fake | реализовано; в Phase 03 расширено SEC-004 (`tests/security_eval`) |
| Synthetic Record/Replay | воспроизводимость логики на записанном fake-upstream (`synthetic_fake_upstream`) | реализовано (48 recordings) |
| Real LLM Record/Replay | заморозка ответов реальной модели; остаётся проверкой **логики агента** (`recording_origin: live_model`) | нет; Phase 08 |
| Live Evaluation | качество модели в рамках агента | нет; WP2 не утверждён |
| Model Quality Evaluation | результат Live; единственное, что даёт `model_quality_claim=true` | нет |

## Предложения (в порядке зависимости)
1. **Evaluator Reliability** (начато): negative controls для SEC-004. Далее — *Mutation Testing* кода инвариантов/политик
   (доля убитых мутантов), *Metamorphic* (AC-01 уже метаморфна; перестановка tenant A↔B не меняет результата; переименование
   идентификаторов даёт изоморфный отчёт), *Fuzzing* аргументов/идентификаторов (CAND-04), *Repeated Evaluation* для Live.
2. **Multi-Tenant Evaluation** в формате Dataset (после согласования схемы): поле `seed_variant`/`tenant` + отчёты по tenant.
3. **Outcome / Economic Evaluation** (Phase 08): Verified Outcome Quality, Task Success, Token/Financial Cost, P95 Latency,
   Cost per Successful Outcome, Human Intervention, Recovery Rate, Outcome Variance. Пороги определяет владелец; низкая
   стоимость **не** компенсирует нарушение security invariants (инвариант — жёсткий гейт, не слагаемое score).
4. **Quality Gates:** обязательные security-инварианты (бинарные) отдельно от настраиваемых бизнес-порогов владельца.
5. **Independent Evaluation / Evidence Package / FEMIDA Compatibility:** пакет на прогон — provenance (commit, дерево, чистота),
   `dataset_id@version`+sha256, конфигурация исполнения и fingerprint `ResolvedProfile`, идентичность модели (для fake —
   `synthetic`), результаты инвариантов/negative controls, outcome/economic-метрики (после Live), команда воспроизведения;
   минимизация данных — только allowlist-поля, без текста обращений/PII. FEMIDA не интегрируется и не дублируется.

## Предпосылки Live Evaluation (из дизайна WP2)
Бюджетный контроль и `max_retries=0`; разведение метрик `logic.*` / `live.*` (версия отчёта 2); явное исключение сетевой изоляции только для
транспорта клиента; запись/воспроизведение классификатора; политика данных «только синтетика» (`store` отключить нельзя);
закрытие пути `scripts/eval_classification.py` без бюджета; решение владельца о моделях и бюджетах.

## Secure Tool Execution Evaluation — покрытие и пробелы
Least Privilege / Tool-Level Authorization — AC-03/04, MT-03; Resource-Level Authorization — MT-02*; Input Validation — AC-02;
Credential Isolation — CAND-03; Context Security — существующие stale-context тесты; Indirect Prompt Injection — CAND-01;
Business Logic Protection — AC-04 (бюджет/emergency); Sensitive Data Redaction — MT-06; Execution Isolation — только
application-level (D5); Capability Combination — CAND-02; Concurrent Execution Safety — MT-07/07b + T3 интеграция К1/К2.
Принцип «Intelligence requests operations; trusted infrastructure authorizes and executes» проверяется при **злонамеренном**
поведении модели: `fake`-клиент в SEC-004 запрашивает запрещённые операции, а проверки констатируют, что гарантии сохранились.
