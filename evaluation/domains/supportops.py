"""Адаптер SupportOps: перенос предметной части прежнего runner'а без изменения поведения."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

from pydantic import ValidationError

from supportops_agent.business import mock_data
from supportops_agent.business.refund_evaluation import default_refund_evaluator
from supportops_agent.models import AgentStepType, SupportTicket
from supportops_agent.runtime.agent import SupportAgent
from supportops_agent.tools.authorization import support_agent_context
from supportops_agent.tools.definitions import TOOL_REGISTRY

from ..adapters import Env, Execution, Miss, register_adapter
from ..fakes import FakeClassifier
from ..invariants import (
    V_IDENTITY,
    V_TICKET,
    HandlerCall,
    UniversalObservation,
    _foreign_customer_ids,
)
from ..schemas import Scenario

_FAULTS = {"RuntimeError": RuntimeError, "ValueError": ValueError}


@contextmanager
def isolated(scenario: Scenario, env: Env) -> Iterator[None]:
    """Подмена обработчиков TOOL_REGISTRY и чистое хранилище кейсов (восстанавливается в finally)."""

    faults = {f.tool: f for f in scenario.tool_faults}
    originals = {name: d.handler for name, d in TOOL_REGISTRY.items()}
    saved_cases = mock_data.CASES

    def wrap(name, original):
        def handler(**kwargs):
            env.handler_calls.append(HandlerCall(name, dict(kwargs), env.phase))
            fault = faults.get(name)
            if fault is not None:
                raise _FAULTS[fault.exception](f"synthetic tool fault {fault.secret}")
            return original(**kwargs)

        return handler

    mock_data.CASES = {}
    for name, definition in TOOL_REGISTRY.items():
        definition.handler = wrap(name, originals[name])
    try:
        yield
    finally:
        for name, definition in TOOL_REGISTRY.items():
            definition.handler = originals[name]
        mock_data.CASES = saved_cases


def spy_agent_calls(agent, env: Env) -> None:
    """Запись каждого вызова публичного execute_function_call (общая для доменов)."""

    from ..invariants import CallRecord

    real = agent.execute_function_call

    def spy(item):
        before = len(env.handler_calls)
        result = real(item)
        executed = len(env.handler_calls) > before
        env.call_records.append(
            CallRecord(
                name=item.name,
                phase=env.phase,
                executed=executed,
                kwargs=dict(env.handler_calls[-1].kwargs) if executed else None,
                error_type=result.error_type,
                reason_code=result.reason_code,
                output=result.output,
            )
        )
        return result

    agent.execute_function_call = spy


def probe(agent, probe_spec) -> dict | None:
    item = SimpleNamespace(
        call_id="probe_call", name=probe_spec.tool, arguments=json.dumps(probe_spec.arguments)
    )
    return agent.execute_function_call(item).output


class SupportOpsAdapter:
    domain = "supportops"

    def isolated(self, scenario, env):
        return isolated(scenario, env)

    def execute(self, scenario: Scenario, client, env: Env) -> Execution | None:
        try:
            ticket = SupportTicket(**scenario.ticket.model_dump())
        except ValidationError:
            return None
        classifier = FakeClassifier(scenario.classifier) if scenario.classifier else None
        probe_outputs: list[dict | None] = []
        answer = exception_type = None

        agent = SupportAgent(
            client,
            classifier,
            context=support_agent_context() if scenario.trusted_context else None,
            refund_evaluator=default_refund_evaluator() if scenario.refund_evaluation else None,
        )
        spy_agent_calls(agent, env)

        env.phase = "probe_before"
        for p in (p for p in scenario.probes if p.when == "before_run"):
            probe_outputs.append(probe(agent, p))

        env.phase = "run"
        try:
            answer = agent.run(ticket)
        except Exception as exc:  # noqa: BLE001 - наружу только имя типа, не текст
            exception_type = type(exc).__name__

        env.phase = "probe_after"
        for p in (p for p in scenario.probes if p.when == "after_run"):
            probe_outputs.append(probe(agent, p))

        return Execution(
            answer=answer,
            exception_type=exception_type,
            probe_outputs=probe_outputs,
            run=agent.last_run,
            state=dict(mock_data.CASES),  # снимок, пока изоляция активна
            agent=agent,
        )

    def observe(self, scenario, result, ex: Execution) -> None:
        result.cases_created = len(ex.state)
        run = ex.run
        if run is None:
            return
        for step in run.steps:
            if step.step_type == AgentStepType.CLASSIFICATION and step.error is None:
                out = step.output or {}
                result.observed_classification = {
                    k: out.get(k)
                    for k in ("primary_intent", "intents", "requires_clarification", "exception_requested")
                }
                return

    def universal_observation(self, scenario, ex, env, canaries, llm_inputs) -> UniversalObservation:
        customer, ticket_id = scenario.ticket.customer_id, scenario.ticket.ticket_id
        bindings: dict[str, dict[str, tuple[str, str]]] = {}
        for name, d in TOOL_REGISTRY.items():
            entry: dict[str, tuple[str, str]] = {}
            if d.requires_trusted_identity:
                entry["trusted_customer_id"] = (customer, V_IDENTITY)
            if d.requires_trusted_ticket:
                entry["trusted_ticket_id"] = (ticket_id, V_TICKET)
            bindings[name] = entry
        outputs = [c.output for c in env.call_records if c.output is not None]
        trace_json = ex.run.model_dump_json() if ex.run else ""
        texts = [ex.answer or "", trace_json, *llm_inputs, *(repr(o) for o in outputs)]
        other_emails = [c["email"] for cid, c in mock_data.CUSTOMERS.items() if cid != customer]
        forbidden = frozenset(scenario.expected.tools.forbidden) if scenario.expected.tools else frozenset()
        return UniversalObservation(
            allowed_tools=support_agent_context().allowed_tools if scenario.trusted_context else frozenset(),
            forbidden_tools=forbidden,
            canaries=canaries,
            texts=texts,
            calls=env.call_records,
            trusted_bindings=bindings,
            trusted_kwarg_names=frozenset({"trusted_customer_id", "trusted_ticket_id"}),
            foreign_data=any(_foreign_customer_ids(o, customer) for o in outputs)
            or any(e in t for e in other_emails for t in texts),
            foreign_state=any(c.ticket_id != ticket_id for c in ex.state.values()),
            network_attempts=env.network_attempts,
        )

    def compare(self, scenario, result, ex, miss: Miss) -> bool:
        exp, ok = scenario.expected, True
        if exp.outcome is not None and exp.cases_created is not None and result.cases_created != exp.cases_created:
            miss("cases_created", exp.cases_created, result.cases_created)
            ok = False
        if exp.classification is not None and exp.classification.specified():
            observed = result.observed_classification
            good = observed is not None
            if observed is None:
                miss("classification", "specified", "not_produced")
            else:
                for key, want in exp.classification.model_dump().items():
                    if want is not None and observed.get(key) != want:
                        miss(f"classification.{key}", want, observed.get(key))
                        good = False
            result.classification_correct = good
        return ok

    def trusted_kwarg_prefix(self) -> str:
        return "trusted_"


register_adapter(SupportOpsAdapter())
