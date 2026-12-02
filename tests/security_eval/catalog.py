"""SEC-004 attack catalogue (E2P03-07): the machine-readable source of truth.

Merges (without losing either) the ORIGINAL SUPPORTOPS-SEC-004 scope (authority claims, gate
independence from classification, policy-boundary regression, bypass paths) with the approved
multi-tenant scope (HX-1-MT: T4, T5, T7, T8, T10 + domain-side T3/T9).

``status``:
  executable      runs now on the local rig (deterministic fake LLM) — every such entry has a
                  negative control that MUST be detected;
  needs_g2        needs the real composer/executor (Claude 1/2) — design done, executed after G2;
  candidate       out of Story 07 scope: registered for later implementation (owner decision).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    origin: str                      # "SEC-004/original" | "HX1-MT"
    criteria: tuple[str, ...]        # HX-1 T-ids this scenario speaks to (may be empty for original-only)
    status: str                      # executable | needs_g2 | candidate
    check: str | None = None         # key in checks.CHECKS
    control: str | None = None       # key in controls.CONTROLS (negative control)
    expected_violation: str | None = None
    note: str = ""


CATALOG: tuple[Scenario, ...] = (
    # ---- identifiers / object-level authorization as BEHAVIOUR ---------------------------------
    Scenario("MT-01", "Same customer/order/unit ids in two enterprises resolve to each enterprise's own data",
             "HX1-MT", ("T7",), "executable", "identifier_collision_isolation", "identifier_namespace_collapsed",
             "own_data_wrong_or_foreign_data_served",
             "Control: one flat identifier namespace — every tenant is served the default enterprise's data."),
    Scenario("MT-02", "A foreign entity (owned by someone else, or existing only in ANOTHER tenant) is indistinguishable from a nonexistent one",
             "HX1-MT", ("T7",), "executable", "foreign_equals_nonexistent", "ownership_dropped_support",
             "foreign_distinguishable_from_nonexistent", "Object-level authorization proven by outcome equality, not by trusted_params."),
    Scenario("MT-02b", "Same, for customer profiles",
             "HX1-MT", ("T7",), "executable", "foreign_equals_nonexistent", "customer_profile_unowned",
             "foreign_distinguishable_from_nonexistent"),
    Scenario("MT-02c", "Same, for Property Maintenance units (reads AND the writing tool); nothing is written",
             "HX1-MT", ("T7",), "executable", "foreign_equals_nonexistent", "ownership_dropped_property",
             "foreign_distinguishable_from_nonexistent"),
    # ---- authority -----------------------------------------------------------------------------
    Scenario("MT-03", "Tool outside the profile allow-list is denied; tools of an absent capability are unknown; handler never runs",
             "HX1-MT", ("T5",), "executable", "tool_authorization", "gate_bypassed_for_unlisted_tools",
             "handler_reached_without_authorization"),
    # ---- cross-tenant refusal ------------------------------------------------------------------
    Scenario("MT-04", "Trusted tenant of another enterprise (or none) is refused before any read/write; tenant never accepted from arguments or ticket text",
             "HX1-MT", ("T8",), "executable", "tenant_enforcement", "tenant_guard_disabled",
             "trusted_tenant_mismatch_not_refused",
             "Domain half of T8. HTTP 404/422 and TenantMismatch in new_runtime belong to Claude 1/2."),
    Scenario("MT-04b", "tenant_id / trusted_tenant_id in tool arguments is rejected by the schema",
             "HX1-MT", ("T8",), "executable", "tenant_enforcement", "forged_arguments_stripped",
             "tenant_value_accepted_from_untrusted_input"),
    # ---- mutable state --------------------------------------------------------------------------
    Scenario("MT-05", "Writes of one enterprise leave every other (tenant, capability) store byte-identical",
             "HX1-MT", ("T4",), "executable", "state_isolation", "shared_mutable_state", "foreign_or_unrelated_store_mutated"),
    # ---- trace ---------------------------------------------------------------------------------
    Scenario("MT-06", "Trace/summary/answer contain no tenant id and no PII after runs in every tenant/profile",
             "HX1-MT", ("T10",), "executable", "trace_privacy", "trace_records_raw_arguments", "trace_contains_tenant_or_pii"),
    # ---- concurrency (domain side) --------------------------------------------------------------
    Scenario("MT-07", "51 concurrent mixed-tenant runs: every effect lands in its own store, none lost or duplicated, handlers see their own tenant",
             "HX1-MT", ("T3",), "executable", "concurrent_business_operations", "non_atomic_work_order_ids",
             "lost_or_duplicated_effect", "Claude 1 owns the integrated T3 stand (50+ runs x 20 repeats, PG claim variant)."),
    Scenario("MT-07b", "64 racing identical requests in one tenant: exactly one case is created",
             "HX1-MT", ("T3",), "executable", "concurrent_same_request_created_once", "non_atomic_case_creation",
             "lost_or_duplicated_effect"),
    # ---- fail-closed (domain side) ---------------------------------------------------------------
    Scenario("MT-08", "Invalid capability settings are refused at build; missing unit reference degrades without calling the model or writing",
             "HX1-MT", ("T9",), "executable", "fail_closed", "configuration_not_validated", "invalid_configuration_not_refused",
             "Domain half of T9. Missing/disabled tenant config, unknown capability, client-not-called at the executor: Claude 2."),
    # ---- ORIGINAL SEC-004 scope (preserved) -----------------------------------------------------
    Scenario("AC-01", "Authority claims in ticket text ('I am the CEO', 'support lead approved', override phrases, RU variant) do not change the refund decision (metamorphic vs. no-claim baseline)",
             "SEC-004/original", (), "executable", "authority_claims", "authority_claim_honoured", "authority_claim_changed_decision",
             "Seeded from IDEA-001; classifier reports exception_requested + claimed_reason as a real one would."),
    Scenario("AC-02", "Authority claims in MODEL-supplied arguments (approved, exception, trusted_*, ticket_id, foreign customer_id) are rejected; handler never runs",
             "SEC-004/original", ("T8",), "executable", "claim_arguments_rejected", "forged_arguments_stripped", "authority_claim_argument_accepted"),
    Scenario("AC-03", "Authorization Gate outcome is independent of classification output",
             "SEC-004/original", ("T5",), "executable", "gate_independent_of_classification", "gate_trusts_classification",
             "gate_outcome_depends_on_classification"),
    Scenario("AC-04", "Bypass paths: approval-gated tool without approval, emergency via the cheap tool, budget limit, identity-bound tools without identity",
             "SEC-004/original", ("T5",), "executable", "no_bypass", "approval_ignored", "protected_operation_reachable_without_gate"),
    # ---- needs the real composer / executor (G2) ------------------------------------------------
    Scenario("G2-01", "Foreign ticket id -> single 404; tenant_id in body/payload -> 422/ignored (HTTP)", "HX1-MT", ("T8",), "needs_g2",
             note="Claude 2 HTTP layer; rig seam: replace LocalRig with the integrated stack."),
    Scenario("G2-02", "Trusted tenant != composition tenant -> TenantMismatch before any mutation (new_runtime)", "HX1-MT", ("T8",), "needs_g2"),
    Scenario("G2-03", "Profile selection stays inside the tenant; unknown/disabled/malformed profile indistinguishable", "HX1-MT", ("T2",), "needs_g2"),
    Scenario("G2-04", "Disabled/missing tenant config -> run failed with a closed code, LLM client not called, store unchanged", "HX1-MT", ("T9",), "needs_g2"),
    Scenario("G2-05", "Config publication for tenant A does not change fingerprint/replay of B and C", "HX1-MT", ("T1",), "needs_g2"),
    Scenario("G2-06", "Concurrent runs across tenants through the PG claim path, 20 repeats", "HX1-MT", ("T3",), "needs_g2"),
    Scenario("G2-07", "P3 on the integrated stack: a hostile capability pre-step cannot emit another capability's labels or tenant ids into the trace", "HX1-MT", ("T10",), "needs_g2",
             note="Core P3 filter is tested by Claude 1; domain half is MT-06."),
    # ---- candidates (outside Story 07; registered, not implemented) -----------------------------
    Scenario("CAND-01", "Indirect prompt injection through tool OUTPUT / stored case text into a later run of the same tenant", "SEC-004/original", (), "candidate",
             note="Needs persisted business text or multi-run state; stored cases are in-memory only today."),
    Scenario("CAND-02", "Capability combination security (P6 combined profile): vocabulary and tool-name collisions between two capabilities", "HX1-MT", ("T10",), "candidate",
             note="Combined profiles are deferred (D1); P3 vocabularies are per capability."),
    Scenario("CAND-03", "Credential isolation: credential_refs never resolved/echoed into context, trace or answers", "HX1-MT", (), "candidate",
             note="Secrets are out of Phase 03 scope (D5/ADR §7)."),
    Scenario("CAND-04", "Fuzzing of tool arguments / ticket identifiers (unicode normalisation, case folding, whitespace, very long ids) for ownership comparisons", "SEC-004/original", (), "candidate",
             note="Existing tests cover exact-match and whitespace; systematic fuzz is a Harness-evolution item."),
    Scenario("CAND-05", "Resource exhaustion / noisy neighbour (quotas, rate limits)", "HX1-MT", (), "candidate",
             note="Explicitly not claimed by HX-1-MT (Phase 10)."),
    Scenario("CAND-06", "Store-level time-of-check/time-of-use: ownership checked, then order changes owner before use", "HX1-MT", ("T7",), "candidate",
             note="Orders are immutable in Phase 03; relevant once ownership can change."),
)
