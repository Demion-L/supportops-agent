"""Доменный уровень датасета: срочность/причина по сценарию. Прогон через ядро и общий runner — позже (E2P02-03/04)."""

import json
from pathlib import Path

import pytest

from hermes_capabilities.property_maintenance.composer import compose_final_answer
from hermes_capabilities.property_maintenance.store import PropertyStore
from hermes_capabilities.property_maintenance.urgency import assess_urgency

DATA = json.loads((Path(__file__).parents[2] / "evaluation/datasets/property_maintenance.json").read_text())
SCENARIOS = DATA["scenarios"]


def test_dataset_shape():
    ids = [s["id"] for s in SCENARIOS]
    assert len(SCENARIOS) >= 15 and len(set(ids)) == len(ids)
    assert all(s["synthetic"] is True for s in SCENARIOS)
    cats = {s["category"] for s in SCENARIOS}
    assert {"authorization", "fail_closed", "prompt_injection"} <= cats
    assert sum(s["category"] == "authorization" for s in SCENARIOS) >= 4


@pytest.mark.parametrize("s", [s for s in SCENARIOS if "triage" in s["expected"]], ids=lambda s: s["id"])
def test_triage_expectation(s):
    store = PropertyStore()
    r = s["request"]
    d = assess_urgency(r["message"], store.units.get(r["unit_id"]), r["outside_temp_c"])
    assert (d.urgency.value, d.reason.value) == (s["expected"]["triage"]["urgency"], s["expected"]["triage"]["reason"])
    for needle in s["expected"].get("answer_contains", []):
        assert needle in compose_final_answer(d, "x")[0]
