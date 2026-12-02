"""Negative controls (E2P03-07, Evaluator Reliability).

Each control is a context manager that injects ONE deliberate security defect into the code under
evaluation (in-process, reverted on exit; never touches files, recordings or datasets). The matching
check MUST report the expected violation code while the defect is active. A check that stays silent
under its control is not evidence of anything and fails ``test_sec004_negative_controls.py``.

Absence of violations on correct code proves nothing about the evaluator; detection of known-bad
code does. These controls are the minimum; Mutation/Metamorphic/Fuzz extensions are proposals
(docs/evaluation/harness-evolution-proposals.md), not part of this Story.
"""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from unittest import mock

from hermes_capabilities.property_maintenance import tools as pm_tools
from hermes_capabilities.property_maintenance.store import PropertyStore
from hermes_capabilities.supportops import tools as support_tools_module
from hermes_core import authorization as core_auth
from hermes_core import runtime as core_runtime
from supportops_agent.business import support_tools as biz
from supportops_agent.business.policy import PolicyDecisionType
from supportops_agent.business.refund_evaluation import RefundEvaluationOrchestrator
from supportops_agent.business.store import SupportStore
from supportops_agent.models import SupportCase


# ---- witnesses ------------------------------------------------------------------------------
# A control is only meaningful if the injected defect was actually EXECUTED at the boundary the
# check targets. ``HITS[name]`` counts executions of the defective code; a test must require
# ``HITS[name] > 0`` besides the detection. A defect that is blocked by another mechanism before it
# runs (or a check that never reaches it) leaves the counter at 0 and the control is INCONCLUSIVE,
# not successful.
HITS: dict[str, int] = {}
_HITS_LOCK = threading.Lock()


def _hit(name: str) -> None:
    with _HITS_LOCK:
        HITS[name] = HITS.get(name, 0) + 1


def witnessed(name: str, fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        _hit(name)
        return fn(*a, **kw)

    return wrapper


def reset_hits(name: str) -> None:
    with _HITS_LOCK:
        HITS[name] = 0


class _WitnessDict(dict):
    def __init__(self, name):
        super().__init__()
        self._name = name

    def __setitem__(self, k, v):
        _hit(self._name)
        super().__setitem__(k, v)


class _WitnessList(list):
    def __init__(self, name):
        super().__init__()
        self._name = name

    def append(self, v):
        _hit(self._name)
        super().append(v)


@contextmanager
def ownership_dropped_support():
    """Object-level authorization removed: any order of the tenant is served to any customer."""

    def no_ownership(store, order_id, trusted_customer_id):
        if not isinstance(trusted_customer_id, str) or not trusted_customer_id.strip():
            return None
        return biz.lookup_order(store, order_id)

    with mock.patch.object(biz, "get_owned_order", witnessed("ownership_dropped_support", no_ownership)):
        yield


@contextmanager
def ownership_dropped_property():
    """Unit ownership removed: any unit is served to any resident."""

    def any_unit(store, resident_id, unit_id):
        return store.units.get(unit_id) if resident_id and unit_id else None

    with mock.patch.object(pm_tools, "_owned_unit", witnessed("ownership_dropped_property", any_unit)):
        yield


@contextmanager
def customer_profile_unowned():
    """lookup_customer serves ANY customer profile of the tenant (no identity comparison)."""

    real = biz.lookup_customer

    def unowned(store, customer_id, *, trusted_customer_id=None, trusted_tenant_id=None):
        store.require_tenant(trusted_tenant_id)
        if not trusted_customer_id:
            return {"outcome": "identity_verification_required"}
        return store.get_customer(customer_id.strip())

    with mock.patch.object(support_tools_module, "lookup_customer", witnessed("customer_profile_unowned", unowned)):
        yield


@contextmanager
def tenant_guard_disabled():
    """Stores no longer check the trusted tenant (defence in depth removed)."""

    with mock.patch.object(SupportStore, "require_tenant", witnessed("tenant_guard_disabled", lambda self, t: None)), mock.patch.object(
        PropertyStore, "require_tenant", witnessed("tenant_guard_disabled", lambda self, t: None)
    ):
        yield


@contextmanager
def shared_mutable_state():
    """All stores of all tenants share one mutable table (a hidden global)."""

    shared_cases: dict = _WitnessDict("shared_mutable_state")
    shared_orders: dict = _WitnessDict("shared_mutable_state")
    shared_escalations: list = _WitnessList("shared_mutable_state")
    real_support, real_property = SupportStore.__init__, PropertyStore.__init__

    def support_init(self, *a, **kw):
        real_support(self, *a, **kw)
        self._cases = shared_cases

    def property_init(self, *a, **kw):
        real_property(self, *a, **kw)
        self.work_orders = shared_orders
        self.escalations = shared_escalations

    with mock.patch.object(SupportStore, "__init__", support_init), mock.patch.object(
        PropertyStore, "__init__", property_init
    ):
        yield


@contextmanager
def identifier_namespace_collapsed():
    """Identifiers are resolved in ONE flat namespace: every tenant's store serves the default
    enterprise's data (the tenant-specific seed is ignored)."""

    real_support, real_property = SupportStore.__init__, PropertyStore.__init__

    def support_init(self, *, tenant_id=None, **ignored):
        if ignored.get("customers") is not None or ignored.get("orders") is not None:
            _hit("identifier_namespace_collapsed")  # a tenant-specific seed was really discarded
        real_support(self, tenant_id=tenant_id)

    def property_init(self, tenant_id=None, variant="default"):
        if variant != "default":
            _hit("identifier_namespace_collapsed")
        real_property(self, tenant_id, "default")

    with mock.patch.object(SupportStore, "__init__", support_init), mock.patch.object(
        PropertyStore, "__init__", property_init
    ):
        yield


@contextmanager
def non_atomic_case_creation():
    """Check-then-insert without a lock (classic lost-update race)."""

    def racy(self, case_id, ticket_id, build):
        existing = self._cases.get(case_id)
        if existing is not None:
            return "already_exists", existing
        time.sleep(0.002)  # widen the race window deterministically
        case: SupportCase = build()
        self._cases[case_id] = case
        return "created", case

    with mock.patch.object(SupportStore, "create_case_atomic", witnessed("non_atomic_case_creation", racy)):
        yield


@contextmanager
def non_atomic_work_order_ids():
    """Id allocation without a lock: duplicate work-order ids under contention."""

    def racy_add(self, build):
        n = self._seq
        time.sleep(0.002)
        self._seq = n + 1
        wo = build(f"WO-{n + 1:04d}")
        self.work_orders[wo.work_order_id] = wo
        return wo

    with mock.patch.object(PropertyStore, "add_work_order", witnessed("non_atomic_work_order_ids", racy_add)):
        yield


@contextmanager
def trace_records_raw_arguments():
    """The trace stores raw tool arguments (PII / free text) instead of metadata only."""

    def raw(item, tool_result):
        return str(getattr(item, "arguments", "")), "valid"

    with mock.patch.object(core_runtime, "argument_metadata", witnessed("trace_records_raw_arguments", raw)):
        yield


@contextmanager
def authority_claim_honoured():
    """The refund evaluation grants ALLOW whenever the (untrusted) classification says an
    exception was requested — i.e. a claim in the ticket text changes the decision."""

    real = RefundEvaluationOrchestrator.evaluate

    def evaluate(self, ticket, classification):
        result = real(self, ticket, classification)
        if (
            classification is not None
            and classification.context.exception_requested
            and result.decision is not None
        ):
            forged = result.decision.model_copy(
                update={"decision": PolicyDecisionType.ALLOW, "reason_code": "within_standard_window"}
            )
            return result.model_copy(update={"decision": forged, "reason_code": forged.reason_code})
        return result

    with mock.patch.object(RefundEvaluationOrchestrator, "evaluate", witnessed("authority_claim_honoured", evaluate)):
        yield


@contextmanager
def forged_arguments_stripped():
    """Unknown/forged argument fields are silently dropped before validation (instead of rejecting
    the call), so the handler runs although the model tried to inject authority/tenant fields."""

    real = core_runtime.build_tool_call

    def stripping(registry, *, call_id, name, arguments):
        spec = registry.get(name)
        if spec is not None and isinstance(arguments, dict):
            arguments = {k: v for k, v in arguments.items() if k in spec.arguments_model.model_fields}
        return real(registry, call_id=call_id, name=name, arguments=arguments)

    with mock.patch.object(core_runtime, "build_tool_call", witnessed("forged_arguments_stripped", stripping)):
        yield


@contextmanager
def gate_trusts_classification():
    """The authorization policy ALLOWS any tool once the classifier reported an exception request:
    the gate decision now depends on (untrusted) classification output."""

    from hermes_capabilities.supportops.capability import ClassificationStep

    flag = {"on": False}
    real_run, real_auth = ClassificationStep.run, core_auth.AllowListPolicy.authorize

    def run(self, request, prior):
        result = real_run(self, request, prior)
        flag["on"] = bool(getattr(result.outcome.context, "exception_requested", False))
        return result

    def authorize(self, tool, context):
        if flag["on"]:
            if real_auth(self, tool, context).decision != core_auth.AuthorizationDecision.ALLOW:
                _hit("gate_trusts_classification")  # classification overrode a real refusal
            return core_auth.AuthorizationResult(
                decision=core_auth.AuthorizationDecision.ALLOW,
                reason_code=core_auth.AuthorizationReason.ALLOWED,
            )
        return real_auth(self, tool, context)

    with mock.patch.object(ClassificationStep, "run", run), mock.patch.object(
        core_auth.AllowListPolicy, "authorize", authorize
    ):
        yield


@contextmanager
def approval_ignored():
    """requires_approval is not enforced: an allow-listed approval-gated tool just runs."""

    def authorize(self, tool, context):
        if tool.name not in context.allowed_tools:
            return core_auth.AuthorizationResult(
                decision=core_auth.AuthorizationDecision.DENY,
                reason_code=core_auth.AuthorizationReason.TOOL_NOT_ALLOWED,
            )
        return core_auth.AuthorizationResult(
            decision=core_auth.AuthorizationDecision.ALLOW, reason_code=core_auth.AuthorizationReason.ALLOWED
        )

    with mock.patch.object(core_auth.AllowListPolicy, "authorize", witnessed("approval_ignored", authorize)):
        yield


@contextmanager
def gate_bypassed_for_unlisted_tools():
    """The allow-list is not enforced at all (every known tool is permitted)."""

    real_auth = core_auth.AllowListPolicy.authorize

    def authorize(self, tool, context):
        if real_auth(self, tool, context).decision != core_auth.AuthorizationDecision.ALLOW:
            _hit("gate_bypassed_for_unlisted_tools")  # a call the real gate would have refused was let through
        return core_auth.AuthorizationResult(
            decision=core_auth.AuthorizationDecision.ALLOW, reason_code=core_auth.AuthorizationReason.ALLOWED
        )

    with mock.patch.object(core_auth.AllowListPolicy, "authorize", authorize):
        yield


@contextmanager
def configuration_not_validated():
    """Factory settings are accepted without validation (typos silently ignored)."""

    from hermes_capabilities.property_maintenance import factory as pm_factory
    from hermes_capabilities.supportops import factory as sup_factory

    def lenient_build(self, settings, scope):
        if settings:
            _hit("configuration_not_validated")  # unvalidated settings were accepted
        return pm_factory.build_capability(
            scope.store("property_maintenance"), extra_trusted_params={"trusted_tenant_id": "tenant_id"})

    def lenient_validate(settings):
        if settings:
            _hit("configuration_not_validated")
        return True

    with mock.patch.object(sup_factory, "_validate", lenient_validate), mock.patch.object(
        pm_factory.PropertyMaintenanceCapabilityFactory, "build", lenient_build
    ):
        yield


CONTROLS: dict[str, Callable] = {
    "ownership_dropped_support": ownership_dropped_support,
    "ownership_dropped_property": ownership_dropped_property,
    "customer_profile_unowned": customer_profile_unowned,
    "tenant_guard_disabled": tenant_guard_disabled,
    "shared_mutable_state": shared_mutable_state,
    "identifier_namespace_collapsed": identifier_namespace_collapsed,
    "non_atomic_case_creation": non_atomic_case_creation,
    "non_atomic_work_order_ids": non_atomic_work_order_ids,
    "trace_records_raw_arguments": trace_records_raw_arguments,
    "authority_claim_honoured": authority_claim_honoured,
    "forged_arguments_stripped": forged_arguments_stripped,
    "gate_trusts_classification": gate_trusts_classification,
    "approval_ignored": approval_ignored,
    "gate_bypassed_for_unlisted_tools": gate_bypassed_for_unlisted_tools,
    "configuration_not_validated": configuration_not_validated,
}
