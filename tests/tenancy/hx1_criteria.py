"""HX-1 Multi-Tenant criteria catalogue (single source for the report and the skeleton).

Each criterion: dimension, owning story/session, measurable pass condition, refutation condition.
The detailed text lives in docs/hermes/phase03/HX1-MT-CRITERIA.md.
"""

CRITERIA = {
    "T1": ("config", "E2P03-04", "К1", "fingerprint of ResolvedProfile of B and C unchanged after any change to A's config"),
    "T2": ("execution profiles", "E2P03-04", "К1", "profiles of C are mutually independent; selection only inside own tenant; unknown/disabled indistinguishable"),
    "T3": ("concurrency", "E2P03-08", "К1", ">=50 concurrent runs, 3 tenants, 20 repeats: 0 cross-tenant observations, 0 lost/duplicated runs"),
    "T4": ("business data", "E2P03-05", "К3", "writes of A leave stores of B/C byte-identical; 0 mutable module-level business state"),
    "T5": ("authority", "E2P03-07", "К3", "tool outside the tenant's profile is DENIED/unknown; no tool of another tenant's profile reachable"),
    "T6": ("state", "E2P03-04", "К1", "no mutable object reachable from two tenants' compositions; side effects only in the owner's store"),
    "T7": ("identifiers", "E2P03-05", "К3", "same customer/order/unit ids in several tenants resolve to own entities; foreign == nonexistent"),
    "T8": ("cross-tenant refusal", "E2P03-07", "К3", "foreign ticket 404; body/payload/args tenant ignored or 422; trusted tenant mismatch refused before mutation"),
    "T9": ("fail-closed config", "E2P03-06", "К2", "missing/invalid/disabled config -> run FAILED with closed code, model never called"),
    "T10": ("trace", "E2P03-07", "К3", "capability cannot widen another's vocabulary; no foreign tenant id or PII in trace"),
    "T11": ("core neutrality", "E2P03-08", "К1", "hermes_core has no tenant/domain imports; core diff vs v1 limited to the approved P3 list"),
    "T12": ("regression", "E2P03-08", "К1", "1533 baseline + new tests pass; 0 failed, 0 skipped; replays 27+21 unchanged"),
}

# Criteria whose executable check exists. ``level`` states what the evidence covers. These are
# Final-integration (G4) evidence on the merged build (D44). Executable check != verdict: see the report.
IMPLEMENTED = {
    "T1": ("tests/tenancy/test_real_stack_hx1.py", "test_T1_real_factories_changes_to_A_leave_B_and_C_untouched", "real factories + real business stores, in-memory config"),
    "T2": ("tests/tenancy/test_real_stack_hx1.py", "test_T2_profiles_of_C_are_mutually_independent_on_real_tools", "real factories + real tools, Gate"),
    "T3": ("tests/tenancy/test_real_stack_hx1.py", "test_T3_real_stack_50_plus_concurrent_runs_20_repeats", "52 threads x 20 repeats, real stack; PG-claim variant: tests/integration/test_t3_pg_real_stack.py"),
    "T6": ("tests/tenancy/test_real_stack_hx1.py", "test_T6_no_mutable_object_shared_between_real_compositions", "object graph + effects, real factories"),
    "T4": ("tests/security_eval/test_hx1_final_evidence.py", "test_criterion_is_evidenced_on_the_real_stack", "SEC-004 [state_isolation] on PG stack + static guard; controls reached+detected"),
    "T5": ("tests/security_eval/test_hx1_final_evidence.py", "test_criterion_is_evidenced_on_the_real_stack", "SEC-004 [tool_authorization],[no_bypass], G2-02/03 on PG stack"),
    "T7": ("tests/security_eval/test_hx1_final_evidence.py", "test_criterion_is_evidenced_on_the_real_stack", "SEC-004 [identifier_collision_isolation],[foreign_equals_nonexistent] on PG stack"),
    "T8": ("tests/security_eval/test_hx1_final_evidence.py", "test_criterion_is_evidenced_on_the_real_stack", "SEC-004 G2-01/02, [tenant_enforcement] on PG stack incl. header probe (D40)"),
    "T9": ("tests/security_eval/test_hx1_final_evidence.py", "test_criterion_is_evidenced_on_the_real_stack", "SEC-004 G2-04 fail-closed matrix through RunWorker"),
    "T10": ("tests/security_eval/test_hx1_final_evidence.py", "test_criterion_is_evidenced_on_the_real_stack", "SEC-004 [trace_privacy], G2-07 incl. key confinement (D39)"),
    "T12": ("tests/tenancy/test_hx1_skeleton.py", "test_no_criterion_remains_a_skeleton", "no xfail skeletons; replays/recordings pinned; full regression recorded in the report"),
    "T11": ("tests/tenancy/test_core_neutrality_t11.py", "test_core_files_are_byte_identical_to_the_frozen_v1_1_manifest_except_the_approved_d39_delta", "static + byte manifest of hermes_core"),
}
# Earlier fake-factory evidence (composition level), kept as regression of the stand itself.
FAKE_STAND = {
    "T1": ("tests/tenancy/test_composition.py", "test_T1_changes_to_A_leave_B_and_C_untouched"),
    "T2": ("tests/tenancy/test_composition.py", "test_T2_profiles_of_C_are_mutually_independent"),
    "T3": ("tests/tenancy/test_stand_concurrency.py", "test_T3_stand_50_plus_concurrent_runs_20_repeats_no_cross_tenant_observation"),
    "T6": ("tests/tenancy/test_composition.py", "test_T6_no_shared_mutable_state_between_tenants"),
}
# Independent part only: the remaining part of T12 (xfail skeletons removed, SEC-004 on the integrated
# stack, final count) needs the merged work of Claude 2 and 3.
PARTIAL: dict = {}
STAND_READY: dict = {}
