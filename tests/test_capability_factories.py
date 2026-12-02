"""CapabilityFactory implementations (E2P03-05): fresh objects per build, validated settings,
own-tenant store only, structural compatibility with hermes_tenancy contracts."""

import pytest

from hermes_capabilities.errors import CapabilityConfigurationError
from hermes_capabilities.property_maintenance.factory import PropertyMaintenanceCapabilityFactory
from hermes_capabilities.property_maintenance.store import PropertyStore
from hermes_capabilities.supportops.factory import SupportOpsCapabilityFactory
from hermes_tenancy.contracts import CapabilityFactory, TicketInput
from hermes_tenancy.data import InMemoryTenantDataProvider
from hermes_tenancy.errors import CapabilityConfigurationError as TenancyConfigError
from supportops_agent.business.store import SupportStore
from supportops_agent.business.tenant_seed import support_store_factory
from tests.security_eval.rig import MAINTENANCE, SUPPORT, TENANT_A, TENANT_B, TENANT_C, make_provider

FACTORIES = [SupportOpsCapabilityFactory(), PropertyMaintenanceCapabilityFactory()]


@pytest.mark.parametrize("factory", FACTORIES, ids=lambda f: f.capability_id)
def test_factory_is_structurally_a_capability_factory(factory):
    assert isinstance(factory, CapabilityFactory)  # runtime-checkable protocol
    assert factory.capability_id and factory.trusted_keys
    assert "tenant_id" not in factory.trusted_keys  # the composer adds the reserved key


def test_error_type_is_a_value_error_like_the_tenancy_one():
    assert issubclass(CapabilityConfigurationError, ValueError)
    assert issubclass(TenancyConfigError, ValueError)
    assert CapabilityConfigurationError.__name__ == TenancyConfigError.__name__


@pytest.mark.parametrize(
    "factory,tenant", [(FACTORIES[0], TENANT_A), (FACTORIES[1], TENANT_B)], ids=["support", "maintenance"]
)
def test_every_build_returns_new_objects_bound_to_the_same_tenant_store(factory, tenant):
    scope = make_provider().scope_for(tenant)
    one, two = factory.build({}, scope), factory.build({}, scope)
    assert one is not two
    assert one.pre_steps != () and all(a is not b for a, b in zip(one.pre_steps, two.pre_steps)) or one.pre_steps == ()
    assert one.composer is not two.composer or one.composer is None
    assert all(a is not b for a, b in zip(one.tools, two.tools))  # fresh ToolSpec objects
    assert scope.store(factory.capability_id) is scope.store(factory.capability_id)  # one store per tenant


def test_each_tool_declares_the_tenant_trusted_param_and_checks_it():
    scope = make_provider().scope_for(TENANT_A)
    for factory in FACTORIES:
        scope = make_provider().scope_for(TENANT_A if factory.capability_id == SUPPORT else TENANT_B)
        cap = factory.build({}, scope)
        assert cap.tools and all(t.trusted_params.get("trusted_tenant_id") == "tenant_id" for t in cap.tools)


def test_support_classifier_factory_is_called_once_per_build():
    calls = []
    factory = SupportOpsCapabilityFactory(classifier_factory=lambda: calls.append(1) or object())
    scope = make_provider().scope_for(TENANT_A)
    factory.build({}, scope); factory.build({}, scope)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "settings",
    [{"unknown": True}, {"refund_evaluation": "yes"}, {"refund_evaluation": 1}, "x", None, {"refund_evaluation": None}],
)
def test_support_invalid_settings_fail_closed_with_fixed_message(settings):
    scope = make_provider().scope_for(TENANT_A)
    with pytest.raises(CapabilityConfigurationError) as e:
        FACTORIES[0].build(settings, scope)
    assert str(e.value) == "invalid settings"


def test_support_refund_evaluation_setting_toggles_the_step():
    scope = make_provider().scope_for(TENANT_A)
    on = FACTORIES[0].build({"refund_evaluation": True}, scope)
    off = FACTORIES[0].build({"refund_evaluation": False}, scope)
    assert off.composer is None and on.composer is not None


@pytest.mark.parametrize("settings", [{"x": 1}, {"max_steps": 3}, "x", None])
def test_maintenance_settings_schema_is_empty_so_any_key_is_rejected(settings):
    with pytest.raises(CapabilityConfigurationError):
        FACTORIES[1].build(settings, make_provider().scope_for(TENANT_B))


class _Scope:
    def __init__(self, tenant_id, store):
        self.tenant_id, self._store = tenant_id, store

    def store(self, capability_id):
        if self._store is None:
            raise RuntimeError("no store")
        return self._store


@pytest.mark.parametrize(
    "factory,store",
    [
        (FACTORIES[0], SupportStore(tenant_id="tenant-b")),   # bound to ANOTHER tenant
        (FACTORIES[0], SupportStore()),                       # tenantless store is not tenant data
        (FACTORIES[0], object()),                             # wrong type
        (FACTORIES[0], None),                                 # scope has no store
        (FACTORIES[1], PropertyStore(tenant_id="tenant-b")),
        (FACTORIES[1], PropertyStore()),
        (FACTORIES[1], SupportStore(tenant_id="tenant-a")),   # another capability's store
    ],
)
def test_build_refuses_a_store_that_is_not_the_scopes_own_tenant_store(factory, store):
    with pytest.raises(CapabilityConfigurationError) as e:
        factory.build({}, _Scope("tenant-a", store))
    assert str(e.value) == "business store unavailable" and "tenant-" not in str(e.value)


def test_provider_itself_rejects_a_store_bound_to_another_tenant():
    # defence in depth at the data layer: a factory that mis-binds the tenant never gets used
    provider = InMemoryTenantDataProvider({SUPPORT: lambda tid: SupportStore(tenant_id="tenant-other")})
    from hermes_tenancy.errors import TenantDataUnavailable

    with pytest.raises(TenantDataUnavailable):
        provider.scope_for("tenant-a").store(SUPPORT)


def test_support_prepare_maps_ticket_without_inventing_identity_or_tenant():
    ticket = TicketInput(ticket_id="T-9", customer_id="customer_001", message="hi", order_id="order_001")
    run_input = FACTORIES[0].prepare(ticket)
    assert dict(run_input.trusted_ids) == {"customer_id": "customer_001", "ticket_id": "T-9"}
    assert "tenant_id" not in run_input.trusted_ids
    assert run_input.subject_id == "T-9" and run_input.message == "hi"


def test_support_prepare_rejects_an_invalid_ticket_fail_closed():
    with pytest.raises(CapabilityConfigurationError):
        FACTORIES[0].prepare(TicketInput(ticket_id="", customer_id="c", message="m"))


def test_maintenance_prepare_reads_customer_as_resident_and_order_as_unit_L1():
    run_input = FACTORIES[1].prepare(TicketInput("REQ-1", "R-001", "leaking", "U-101"))
    assert dict(run_input.trusted_ids) == {"resident_id": "R-001", "unit_id": "U-101", "request_id": "REQ-1"}


def test_maintenance_prepare_missing_unit_omits_the_key_instead_of_guessing():
    run_input = FACTORIES[1].prepare(TicketInput("REQ-1", "R-001", "leaking", None))
    assert "unit_id" not in run_input.trusted_ids


def test_factories_do_not_hold_business_state_between_tenants():
    provider = make_provider()
    f = SupportOpsCapabilityFactory()
    a = f.build({}, provider.scope_for(TENANT_A))
    c = f.build({}, provider.scope_for(TENANT_C))
    store_a, store_c = provider.scope_for(TENANT_A).store(SUPPORT), provider.scope_for(TENANT_C).store(SUPPORT)
    assert store_a is not store_c and a is not c
