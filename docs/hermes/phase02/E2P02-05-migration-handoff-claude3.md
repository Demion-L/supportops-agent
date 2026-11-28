# E2P02-05 — migration handoff для Клода 3 (Evaluation Framework)

Я не менял `evaluation/**`, `tests/evaluation/**`, `hermes_core/**`, `tests/hermes_core/**`, `hermes_service/**`.
Чтобы 173 теста evaluation остались зелёными, на старых путях оставлены **три alias-shim'а**
(`sys.modules[__name__] = <новый модуль>`: тот же объект модуля, monkeypatch работает):

| Старый импорт (используется в evaluation) | Новый путь |
|---|---|
| `supportops_agent.runtime.agent` (`SupportAgent`, `MODEL_NAME`, `agent_module.*`) | `hermes_capabilities.supportops.agent` |
| `supportops_agent.tools.definitions` (`TOOL_REGISTRY`) | `hermes_capabilities.supportops.tools` |
| `supportops_agent.tools.authorization` (`support_agent_context`) | `hermes_capabilities.supportops.authorization` |

Места для правки (одна строка каждое):
- `evaluation/invariants.py:14`, `evaluation/runner.py:30,31,34`
- `tests/evaluation/test_dataset_and_runner.py:21`, `tests/evaluation/test_record_replay.py:56,58,59,320` (строка 320 — строковый путь в `monkeypatch.setattr("supportops_agent.runtime.agent.MODEL_NAME", ...)`)
- `tests/service/test_app_skeleton.py:105` (зона «никто»; работает через shim)

После миграции удалить три shim'а: `src/supportops_agent/runtime/agent.py`, `tools/definitions.py`, `tools/authorization.py`
(пустые `__init__.py` пакетов `runtime/`, `tools/` — тоже) и убрать `ALIAS_SHIMS` из `tests/test_core_coupling_baseline.py` вместе с `test_package_layering` (слои `tools`, `runtime`).

Интерфейсы SupportOps для параметризации харнесса:
- `hermes_capabilities.supportops.capability.support_capability(classifier, refund_evaluator) -> Capability`
- `hermes_capabilities.supportops.agent.SupportAgent(client, classifier, context=, policy=, refund_evaluator=)` — прежняя сигнатура.
- Харнесс по-прежнему подменяет **мутируемый** `TOOL_REGISTRY[name].handler` (глобальное состояние, не потокобезопасно). `support_capability` снимает `ToolSpec` из реестра при каждом `run()`.
