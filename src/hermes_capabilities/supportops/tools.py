"""Tool metadata: the single source of truth for execution and LLM schemas.

E2P03-05: tools are built PER STORE by ``support_tools(store)`` (handlers bound with ``partial``);
there is no module-level tool set holding or reaching shared business state. With
``tenant_bound=True`` every tool also declares ``trusted_params`` for the reserved ``tenant_id``
key and the store refuses a tenant that is not its own (T8) before touching data.
"""

import dataclasses
from functools import partial
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict, Field

from hermes_core.tools import ToolSpec

from supportops_agent.business.store import SupportStore
from supportops_agent.models import CasePriority
from supportops_agent.business.refund_evaluation import check_refund_eligibility
from supportops_agent.business.support_tools import (
    create_support_case,
    get_order_tracking,
    lookup_customer,
    lookup_order_for_tool,
)


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LookupOrderArguments(_Arguments):
    """Validated arguments for the lookup_order tool."""

    order_id: str = Field(min_length=1, max_length=100, description="The ID of the order to look up.")


class LookupCustomerArguments(_Arguments):
    """Validated arguments for the lookup_customer tool."""

    customer_id: str = Field(min_length=1, max_length=100, description="The ID of the customer to look up.")


class GetOrderTrackingArguments(_Arguments):
    """Validated arguments for the get_order_tracking tool."""

    order_id: str = Field(min_length=1, max_length=100, description="The ID of the order to track.")


class CheckRefundEligibilityArguments(_Arguments):
    """Validated arguments for the check_refund_eligibility tool."""

    order_id: str = Field(min_length=1, max_length=100, description="The ID of the order to check.")


class CreateSupportCaseArguments(_Arguments):
    """Validated arguments for the create_support_case tool."""

    reason: str = Field(min_length=1, max_length=1000, description="Why the case is being opened.")
    priority: CasePriority = Field(description="Case priority.")


_CUSTOMER = MappingProxyType({"trusted_customer_id": "customer_id"})
_CUSTOMER_AND_TICKET = MappingProxyType({**_CUSTOMER, "trusted_ticket_id": "ticket_id"})
_RESERVED_ID = "tenant_id"  # reserved trusted key (set only by the tenant composer)

SUPPORT_ARGUMENT_MODELS: Mapping[str, type[BaseModel]] = MappingProxyType(
    {
        "lookup_order": LookupOrderArguments,
        "lookup_customer": LookupCustomerArguments,
        "get_order_tracking": GetOrderTrackingArguments,
        "check_refund_eligibility": CheckRefundEligibilityArguments,
        "create_support_case": CreateSupportCaseArguments,
    }
)  # immutable schema catalogue (no business data, no handlers)

SUPPORT_TOOL_NAMES = frozenset(
    {"lookup_order", "lookup_customer", "get_order_tracking", "check_refund_eligibility", "create_support_case"}
)


def support_tools(store: SupportStore | None = None, *, tenant_bound: bool = False) -> tuple[ToolSpec, ...]:
    """Immutable ``ToolSpec`` tuple bound to ``store`` (``None`` -> a NEW seeded private store).

    ``tenant_bound`` adds the ``trusted_tenant_id`` <- ``tenant_id`` trusted param to each tool;
    use it only when the run's profile declares the ``tenant_id`` trusted key (tenant composer).
    """

    bound_store = store if store is not None else SupportStore()
    extra = {"trusted_tenant_id": _RESERVED_ID} if tenant_bound else {}

    def tp(base):
        return {**base, **extra}

    return (
        ToolSpec(
            name="lookup_order",
            description="Look up an order by its order ID and return its current status and details.",
            arguments_model=LookupOrderArguments,
            handler=partial(lookup_order_for_tool, bound_store),
            trusted_params=tp(_CUSTOMER),
        ),
        ToolSpec(
            name="lookup_customer",
            description="Look up a customer by their customer ID and return their details.",
            arguments_model=LookupCustomerArguments,
            handler=partial(lookup_customer, bound_store),
            trusted_params=tp(_CUSTOMER),
        ),
        ToolSpec(
            name="get_order_tracking",
            description=(
                "Get shipment tracking (carrier, tracking number, shipment status) for an order. "
                "The result 'outcome' says whether tracking exists, the order is not shipped yet, "
                "has no shipment, or was not found."
            ),
            arguments_model=GetOrderTrackingArguments,
            handler=partial(get_order_tracking, bound_store),
            trusted_params=tp(_CUSTOMER),
        ),
        ToolSpec(
            name="check_refund_eligibility",
            description=(
                "Assess whether the customer's own order meets the company refund policy "
                "(the decision comes from the policy engine; the customer identity is "
                "verified by the system, not by arguments). "
                "Read-only: it does NOT issue a refund and does NOT approve exceptions."
            ),
            arguments_model=CheckRefundEligibilityArguments,
            handler=partial(check_refund_eligibility, bound_store),
            trusted_params=tp(_CUSTOMER),
        ),
        ToolSpec(
            name="create_support_case",
            description=(
                "Open an internal support case for the current ticket so a human agent can follow up. "
                "The ticket and customer are set by the system, not by arguments. "
                "Retrying with the same reason returns the existing case "
                "instead of creating a duplicate."
            ),
            arguments_model=CreateSupportCaseArguments,
            handler=partial(create_support_case, bound_store),
            has_side_effects=True,
            trusted_params=tp(_CUSTOMER_AND_TICKET),
        ),
    )


HandlerWrapper = Callable[[str, Callable[..., object]], Callable[..., object]]


def wrap_tools(tools: Sequence[ToolSpec], wrap: HandlerWrapper) -> tuple[ToolSpec, ...]:
    """Local copy of ``tools`` with every handler wrapped (spy / fault injection); no global state."""

    return tuple(dataclasses.replace(t, handler=wrap(t.name, t.handler)) for t in tools)


def with_tool(tools: Sequence[ToolSpec], name: str, **changes) -> tuple[ToolSpec, ...]:
    """Local copy of ``tools`` where tool ``name`` has the given fields replaced (tests, harness)."""

    if name not in {t.name for t in tools}:
        raise KeyError(name)
    return tuple(dataclasses.replace(t, **changes) if t.name == name else t for t in tools)


def tools_by_name(tools: Sequence[ToolSpec]) -> Mapping[str, ToolSpec]:
    """Read-only name -> spec view of a local tool configuration."""

    return MappingProxyType({t.name: t for t in tools})


def get_llm_tool_schemas(tools: Sequence[ToolSpec] | None = None) -> list[dict[str, object]]:
    """LLM function schemas for the given tools (default: the SupportOps tools)."""

    return [t.to_llm_schema() for t in (tools if tools is not None else support_tools())]
