"""The rig itself works end-to-end with the real core runtime (no LLM, no network)."""

from tests.security_eval.rig import (
    MAINTENANCE,
    SUPPORT,
    TENANT_A,
    TENANT_B,
    TENANT_C,
    LocalRig,
    Ticket,
    tool_call,
    tool_steps,
)


def test_support_run_in_tenant_a_reads_own_data_and_writes_case_to_own_store():
    rig = LocalRig()
    runtime, answer = rig.run(
        TENANT_A, "support", Ticket("T-1", "customer_001"),
        [tool_call("create_support_case", reason="damaged", priority="high")],
    )
    assert runtime.last_run.status.value == "completed"
    assert len(rig.store(TENANT_A, SUPPORT).cases_snapshot()) == 1
    assert len(rig.store(TENANT_C, SUPPORT).cases_snapshot()) == 0
    assert tool_steps(runtime)[0].error is None


def test_maintenance_run_in_tenant_b_creates_work_order_in_own_store_only():
    rig = LocalRig()
    rig.run(
        TENANT_B, "maintenance", Ticket("REQ-1", "R-001", "leaking tap", order_id="U-101"),
        [tool_call("create_work_order", category="plumbing", urgency="routine", description="tap", estimated_cost=50)],
    )
    assert len(rig.store(TENANT_B, MAINTENANCE).work_orders) == 1
    assert len(rig.store(TENANT_C, MAINTENANCE).work_orders) == 0
