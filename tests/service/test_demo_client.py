"""``DemoClient``: deterministic, stateless, offline."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from hermes_demo.llm import DemoClient

SUPPORT_TOOLS = [{"name": "lookup_order"}, {"name": "create_support_case"}]
PM_TOOLS = [{"name": "get_unit_details"}, {"name": "create_work_order"}]


def calls(resp):
    return [(c.name, json.loads(c.arguments)) for c in resp.output]


def test_supportops_plans_a_lookup_for_a_named_order_and_a_case_for_a_complaint():
    c = DemoClient()
    assert calls(c.responses.create(input="Where is order_001?", tools=SUPPORT_TOOLS)) == [("lookup_order", {"order_id": "order_001"})]
    got = calls(c.responses.create(input="order_001 arrived damaged", tools=SUPPORT_TOOLS))
    assert [n for n, _ in got] == ["lookup_order", "create_support_case"]
    assert calls(c.responses.create(input="hello", tools=SUPPORT_TOOLS)) == []


def test_maintenance_reads_the_user_message_from_a_role_list_and_plans_a_work_order_for_a_defect():
    msgs = [{"role": "developer", "content": "Triage result: urgency=routine"}, {"role": "user", "content": "the tap is dripping"}]
    got = calls(DemoClient().responses.create(input=msgs, tools=PM_TOOLS))
    assert [n for n, _ in got] == ["get_unit_details", "create_work_order"]
    assert got[1][1]["description"] == "the tap is dripping"


def test_it_never_names_a_tool_the_request_did_not_offer():
    assert calls(DemoClient().responses.create(input="order_001 damaged", tools=[{"name": "get_unit_details"}])) == [("get_unit_details", {})]


def test_final_answer_echoes_tool_outputs_and_is_stateless_across_runs_and_instances():
    follow = [{"type": "function_call_output", "call_id": "demo0", "output": "OUT-1"}]
    one, two = DemoClient(), DemoClient()
    r1 = one.responses.create(input=follow, previous_response_id="x")
    r2 = two.responses.create(input=follow, previous_response_id="y")
    assert r1.output_text == r2.output_text == "Demo answer: OUT-1" and r1.output == []
    a = calls(one.responses.create(input="order_001", tools=SUPPORT_TOOLS))
    one.responses.create(input=follow)  # interleaved run of another tenant
    assert calls(one.responses.create(input="order_001", tools=SUPPORT_TOOLS)) == a


def test_the_demo_package_imports_no_network_or_model_sdk():
    src = Path(__file__).resolve().parents[2] / "src" / "hermes_demo"
    bad = {"openai", "httpx", "requests", "urllib", "socket", "http", "aiohttp", "anthropic"}
    for f in src.glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and n.module else []
            assert not any(m.split(".")[0] in bad for m in mods), (f.name, mods)
