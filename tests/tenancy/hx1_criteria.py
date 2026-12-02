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

# Criteria whose executable check exists. ``level`` states what the evidence covers; a criterion is
# only *confirmed for the experiment* when the real capabilities replace the fakes (G2/E2P03-08).
IMPLEMENTED = {
    "T1": ("tests/tenancy/test_composition.py", "test_T1_changes_to_A_leave_B_and_C_untouched", "composition level, fake factories"),
    "T2": ("tests/tenancy/test_composition.py", "test_T2_profiles_of_C_are_mutually_independent", "composition level, fake factories"),
    "T6": ("tests/tenancy/test_composition.py", "test_T6_no_shared_mutable_state_between_tenants", "object graph, fake factories"),
}
# Stand ready, final verdict pending real components (kept as strict xfail in the skeleton).
STAND_READY = {
    "T3": ("tests/tenancy/test_stand_concurrency.py", "test_T3_stand_50_plus_concurrent_runs_20_repeats_no_cross_tenant_observation"),
}
