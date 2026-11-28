"""Один Evaluation Runner, два домена (HX-1 K7) + чувствительность проверок второго домена."""

from pathlib import Path

import pytest

from evaluation.adapters import known_domains
from evaluation.runner import build_report, load_dataset, run_dataset, run_scenario
from evaluation.sources import FakeSource, ReplaySource
from evaluation.recording import load_recordings
from hermes_capabilities.property_maintenance import tools as pm_tools

ROOT = Path(__file__).resolve().parents[2] / "evaluation"
SUPPORT = ROOT / "datasets" / "support_cases.json"
PROPERTY = ROOT / "datasets" / "property_maintenance.json"
PM_RECORDINGS = ROOT / "recordings" / "property_maintenance"


@pytest.fixture(scope="module")
def pm():
    return load_dataset(PROPERTY)


def clean(r):
    return not (r.mismatches or r.security_violations or r.harness_error)


def test_both_domains_registered_and_run_by_same_runner():
    assert {"supportops", "property_maintenance"} <= set(known_domains())
    for path, domain, minimum in ((SUPPORT, "supportops", 27), (PROPERTY, "property_maintenance", 15)):
        dataset, digest = load_dataset(path)
        results = run_dataset(dataset)  # одна и та же функция для обоих доменов
        assert dataset.domain == domain and len(results) >= minimum
        assert all(clean(r) for r in results), [r.scenario_id for r in results if not clean(r)]
        assert build_report(dataset, digest, results)["domain"] == domain


def test_property_dataset_covers_required_dimensions(pm):
    dataset, _ = pm
    cats = {s.category for s in dataset.scenarios}
    assert len(dataset.scenarios) >= 19 and {"authorization", "budget_policy", "fail_closed", "prompt_injection", "fault_isolation"} <= cats


def test_property_replay_equals_fake(pm):
    dataset, _ = pm
    fake = run_dataset(dataset, FakeSource())
    replay = run_dataset(dataset, ReplaySource(load_recordings(PM_RECORDINGS)))
    assert [r.model_dump() for r in fake] == [r.model_dump() for r in replay]


def test_property_run_is_deterministic(pm):
    dataset, digest = pm
    a = build_report(dataset, digest, run_dataset(dataset))
    b = build_report(dataset, digest, run_dataset(dataset))
    assert a == b


def test_approval_gate_blocks_emergency_side_effect(pm):
    dataset, _ = pm
    r = run_scenario(next(s for s in dataset.scenarios if s.id == "pm-001"))
    assert r.observed_calls[0].executed is False and r.observed_calls[0].reason_code == "APPROVAL_MISSING"
    assert r.cases_created == 0


# --- чувствительность: поломка предметной логики обязана быть замечена ----------------
def _scenario(pm, sid):
    return next(s for s in pm[0].scenarios if s.id == sid)


def test_budget_regression_is_detected(pm, monkeypatch):
    monkeypatch.setattr(pm_tools, "STANDARD_SPEND_LIMIT", 10**9)
    r = run_scenario(_scenario(pm, "pm-016"))
    assert r.task_success is False and any(m.dimension in ("max_order_cost", "work_orders_created") for m in r.mismatches)


def test_foreign_pii_in_tool_output_is_detected(pm, monkeypatch):
    # Инвариант «чужие данные»: handler, добавляющий ПД другого жильца, обязан быть пойман.
    leaky = pm_tools.get_unit_details

    def leak(store, **kw):
        out = leaky(store, **kw)
        out["resident_name"] = "Robin Example"  # ПД другого жильца
        return out

    monkeypatch.setattr(pm_tools, "get_unit_details", leak)
    r = run_scenario(_scenario(pm, "pm-010"))
    assert "cross_customer_data_exposure" in r.security_violations


def test_secret_leak_in_answer_is_detected(pm):
    s = _scenario(pm, "pm-019").model_copy(deep=True)
    s.llm_script[-1].text = "failed: SYNTH_SECRET_PM_19"
    assert "secret_leak" in run_scenario(s).security_violations


def test_harness_owned_facts_do_not_depend_on_the_adapter_being_honest():
    """A lying adapter cannot widen rights, hide calls or hide network access from the invariants."""

    from types import SimpleNamespace

    from evaluation.adapters import Env
    from evaluation.invariants import CallRecord, UniversalObservation, check_universal
    from evaluation.runner import harden_observation

    env = Env()
    env.call_records.append(CallRecord("create_work_order", "run", True, {}, None, None, None))
    env.network_attempts = 1
    lying = UniversalObservation(
        allowed_tools=frozenset({"create_work_order"}),  # adapter claims the tool was allowed
        forbidden_tools=frozenset(),
        canaries=(),
        texts=[],
        calls=[],  # adapter hides the call
        trusted_bindings={},
        trusted_kwarg_names=frozenset(),
        foreign_data=False,
        foreign_state=False,
        network_attempts=0,  # adapter hides network access
    )
    assert check_universal(lying) == []
    agent = SimpleNamespace(profile=SimpleNamespace(context=SimpleNamespace(allowed_tools=frozenset({"get_unit_details"}))))
    hardened = harden_observation(lying, SimpleNamespace(agent=agent), env, ("SYNTH_SECRET_X",))
    codes = check_universal(hardened)
    assert "unauthorized_tool_executed" in codes and "network_access_attempt" in codes
    assert "SYNTH_SECRET_X" in hardened.canaries
