"""SEC-004 attack catalogue (E2P03-07): the machine-readable source of truth.

Merges (without losing either) the ORIGINAL SUPPORTOPS-SEC-004 scope (authority claims, gate
independence from classification, policy-boundary regression, bypass paths) with the approved
multi-tenant scope (HX-1-MT: T4, T5, T7, T8, T10 + domain-side T3/T9).

``status``:
  executable      runs now on the local rig (deterministic fake LLM) — every such entry has a
                  negative control that MUST be detected;
  integration     runs on the REAL integrated stack (PostgreSQL, composer, executor, factories); activated
                  at G2 (baseline 23a6947). ``check`` is a key of checks_integrated.INTEGRATED_CHECKS;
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
    more_controls: tuple[tuple[str, str], ...] = ()   # extra (control, expected violation) pairs
    rerun_after_c2_executor: bool = False             # re-run when Claude 2's new execution launcher lands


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
    # ---- integrated stack (G2): real PostgreSQL / composer / executor / factories -----------------
    Scenario("G2-01", "HTTP boundary: a foreign ticket is a 404 byte-identical to a nonexistent one; tenant in body/query/header is never honoured; no/under-scoped credential is refused before any effect",
             "HX1-MT", ("T8",), "integration", "http_tenant_boundary", "foreign_ticket_visible",
             "foreign_ticket_distinguishable_from_nonexistent",
             "Real create_app + PgTicketRepository + credentials. F-2 (D40): the X-Tenant-Id probe uses a VALID Idempotency-Key and must reach the authorization boundary; the header is ignored, the ticket stays in the credential's tenant.",
             more_controls=(("tenant_taken_from_header", "tenant_taken_from_request_data"),)),
    Scenario("G2-02", "Trusted tenant mismatch is refused before any model call/trace/effect, in the tenant-bound runtime AND in the executor (composition for another tenant / profile)",
             "HX1-MT", ("T8", "T5"), "integration", "trusted_tenant_mismatch", "executor_tenant_guard_removed",
             "tenant_or_profile_mismatch_not_refused",
             "Hostile composer injected as an attacker; the guards under test are the real ones.",
             more_controls=(("executor_profile_guard_removed", "tenant_or_profile_mismatch_not_refused"),
                            ("tenant_bound_runtime_unchecked", "tenant_or_profile_mismatch_not_refused")),
             rerun_after_c2_executor=True),
    Scenario("G2-03", "Profile authorization: another tenant's / unknown / disabled / malformed profile -> one closed refusal (composer and HTTP, byte-identical bodies); composition identity equals the request",
             "HX1-MT", ("T2", "T5"), "integration", "profile_authorization", "profile_fallback_to_default",
             "profile_of_another_tenant_or_unknown_profile_accepted",
             more_controls=(("composer_cache_key_without_tenant", "composition_for_other_tenant_or_profile_returned"),)),
    Scenario("G2-04", "Fail-closed state matrix: missing / disabled-after-accept / corrupt / unknown-capability / rejected-settings -> closed code, model never called, stores unchanged, no version pin, no echo",
             "HX1-MT", ("T9",), "integration", "fail_closed_state_matrix", "disabled_tenant_not_refused",
             "invalid_tenant_state_did_not_fail_closed", rerun_after_c2_executor=True),
    Scenario("G2-05", "Publishing configuration versions for A (tools, settings, disable) leaves B's and C's answers, traces, pinned versions and config hashes unchanged",
             "HX1-MT", ("T1",), "integration", "config_publication_isolation", "config_lookup_ignores_tenant",
             "configuration_change_of_one_tenant_affected_another",
             "Control detected through the baseline (B/C cannot run); containment by decode/composer/executor guards is shown in test_sec004_integrated_defense_in_depth.py.",
             rerun_after_c2_executor=True),
    Scenario("G2-06", "51 runs of three tenants through the PostgreSQL claim path with parallel workers: every run exactly once, own data only, effects in the owner's store; repeated",
             "HX1-MT", ("T3",), "integration", "concurrent_claim_path", "claim_not_exclusive",
             "run_lost_duplicated_or_effect_misplaced",
             "SEC004_CLAIM_REPEATS (default 3; 20 for the verification run). DB attempt bound is a second layer (defence-in-depth probe).",
             rerun_after_c2_executor=True),
    Scenario("G2-07", "A capability cannot put another capability's labels, tenant ids or PII into the trace as VALUES (core trace filter, P3) or as KEYS (D39/F-1, flat and nested)",
             "HX1-MT", ("T10",), "integration", "hostile_capability_trace", "trace_value_filter_disabled",
             "capability_trace_value_not_confined",
             "Hostile capability injected as an attacker (untrusted capabilities are not claimed by HX-1-MT, G8).",
             more_controls=(("trace_key_filter_disabled", "capability_trace_key_not_confined"),)),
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
