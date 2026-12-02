"""HX-1-MT T12, independent part: the historical Evaluation results are bitwise unchanged.

Pinned against baseline ``354d095`` (G0, before any Phase 03 implementation): the SHA-256 of the four
fake/replay reports (SupportOps 27, Property Maintenance 21 scenarios) and of the recordings and
datasets trees. A change here means either a regression of agent behaviour or a rewritten
historical artifact; both must be a conscious owner decision (update the pins), never a side effect.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from evaluation.runner import main

ROOT = Path(__file__).resolve().parents[1]
REPORT_SHA256 = {
    ("support_cases", "fake"): "72a107a478a1e08a757c90d709db90a425a60d88b39cc83ecde2e545de248a17",
    ("support_cases", "replay"): "5d5d2f5a9929f0280b3d3293d2d43f6872ab41836efe5ee1613e2d969ed52688",
    ("property_maintenance", "fake"): "e52b0d4babbb9ee7fd57927c34c05979ec0c50dc98c4fe58a6c84f06a973cc02",
    ("property_maintenance", "replay"): "ec9402d98e7a9bd3b137165dd5158c398874da5313b98ef9f3e80e714dd7751f",
}
TREE_SHA256 = {
    "evaluation/recordings": "7ce40d323835be1c009dff3a5873daa289e065c787815dc08b6f8e626499f076",
    "evaluation/datasets": "d6a7d2b3e2988c805d05b1a8caa120def83f9a391688d35c4106d251fe885246",
}
SCENARIOS = {"support_cases": 27, "property_maintenance": 21}


def _tree_hash(rel: str) -> str:
    root, h = ROOT / rel, hashlib.sha256()
    for p in sorted(root.rglob("*.json")):
        h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


@pytest.mark.parametrize("dataset,mode", sorted(REPORT_SHA256))
def test_report_is_bitwise_identical_to_the_g0_baseline(tmp_path, dataset, mode):
    out = tmp_path / "report.json"
    rc = main(["--dataset", str(ROOT / "evaluation" / "datasets" / f"{dataset}.json"), "--mode", mode, "--output", str(out)])
    assert rc == 0
    assert hashlib.sha256(out.read_bytes()).hexdigest() == REPORT_SHA256[(dataset, mode)]
    import json
    assert json.loads(out.read_text())["scenario_count"] == SCENARIOS[dataset]


@pytest.mark.parametrize("rel", sorted(TREE_SHA256))
def test_recordings_and_datasets_are_untouched(rel):
    assert _tree_hash(rel) == TREE_SHA256[rel]


def test_the_pin_detects_a_changed_report(tmp_path):
    out = tmp_path / "r.json"
    main(["--dataset", str(ROOT / "evaluation/datasets/support_cases.json"), "--mode", "fake", "--output", str(out)])
    tampered = out.read_bytes().replace(b'"scenario_count": 27', b'"scenario_count": 26')
    assert tampered != out.read_bytes()
    assert hashlib.sha256(tampered).hexdigest() != REPORT_SHA256[("support_cases", "fake")]
