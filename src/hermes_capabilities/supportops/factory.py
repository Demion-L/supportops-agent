"""``CapabilityFactory`` of SupportOps (structural implementation of ``hermes_tenancy.contracts``).

* ``build(settings, scope)``: validates settings, takes the tenant's ``SupportStore`` from the
  scope (never from a module global), and returns a NEW ``Capability`` on every call (L2):
  fresh pre-steps, fresh composer, fresh tool set, fresh classifier (via ``classifier_factory``).
* ``prepare(ticket)``: pure mapping ticket -> run input; identity comes from the ticket's
  authenticated customer, the tenant key is added by the composer, never here.
* No ``hermes_tenancy`` import (static layering test); contract types are used duck-typed.

Settings (JSON scalars only): ``refund_evaluation`` (bool, default true). Unknown keys or wrong
types -> ``CapabilityConfigurationError`` before anything is built.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from hermes_core.contracts import Capability

from hermes_capabilities.errors import CapabilityConfigurationError
from hermes_capabilities.supportops.capability import SUPPORT_CAPABILITY_ID, support_capability
from hermes_capabilities.supportops.tools import support_tools
from supportops_agent.business.refund_evaluation import default_refund_evaluator
from supportops_agent.business.store import SupportStore
from supportops_agent.classification import TicketClassifier
from supportops_agent.models import SupportTicket

_ALLOWED_SETTINGS = MappingProxyType({"refund_evaluation": bool})


@dataclass(frozen=True)
class _RunInput:
    """Structurally a ``hermes_tenancy.contracts.RunInput`` (subject_id, message, trusted_ids, payload)."""

    subject_id: str
    message: str
    trusted_ids: Mapping[str, str]
    payload: object | None = None


class SupportOpsCapabilityFactory:
    capability_id = SUPPORT_CAPABILITY_ID
    trusted_keys = frozenset({"customer_id", "ticket_id"})

    def __init__(self, classifier_factory: Callable[[], TicketClassifier] | None = None):
        """``classifier_factory`` is called once per ``build`` (fresh classifier, L2). ``None``:
        no classification step (the refund step then reports not-applicable, fail-closed)."""

        self._classifier_factory = classifier_factory

    def build(self, settings: Mapping[str, object], scope) -> Capability:
        refund_on = _validate(settings)
        store = _store_of(scope)
        classifier = self._classifier_factory() if self._classifier_factory is not None else None
        evaluator = default_refund_evaluator(store) if refund_on else None
        return support_capability(classifier, evaluator, tools=support_tools(store, tenant_bound=True))

    def prepare(self, ticket) -> _RunInput:
        try:
            support_ticket = SupportTicket(
                ticket_id=ticket.ticket_id,
                customer_id=ticket.customer_id,
                message=ticket.message,
                order_id=ticket.order_id,
            )
        except Exception:
            raise CapabilityConfigurationError("invalid ticket") from None
        return _RunInput(
            subject_id=support_ticket.ticket_id,
            message=support_ticket.message,
            trusted_ids={
                "customer_id": support_ticket.customer_id,
                "ticket_id": support_ticket.ticket_id,
            },
            payload=support_ticket,
        )


def _validate(settings: Mapping[str, object]) -> bool:
    if not isinstance(settings, Mapping):
        raise CapabilityConfigurationError("invalid settings")
    for key, value in settings.items():
        expected = _ALLOWED_SETTINGS.get(key)
        if expected is None or type(value) is not expected:
            raise CapabilityConfigurationError("invalid settings")
    return settings.get("refund_evaluation", True)


def _store_of(scope) -> SupportStore:
    try:
        store = scope.store(SUPPORT_CAPABILITY_ID)
    except Exception:
        raise CapabilityConfigurationError("business store unavailable") from None
    if (
        not isinstance(store, SupportStore)
        or store.tenant_id is None
        or store.tenant_id != getattr(scope, "tenant_id", None)
    ):
        raise CapabilityConfigurationError("business store unavailable")
    return store
