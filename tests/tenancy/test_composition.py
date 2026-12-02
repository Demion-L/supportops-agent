"""E2P03-04 Tenant-Specific Composition: HX-1-MT T1, T2, T6 and fail-closed composition (T9 at the
composer level). Fake factories with the real contract shape (see ``stand.py``)."""

import dataclasses

import pytest

from hermes_core.runtime import AgentRuntime
from hermes_tenancy.errors import (
    EXECUTION_FAILURE_CODES, CapabilityConfigurationError, CompositionRejected,
)
from hermes_tenancy.fingerprint import profile_fingerprint
from hermes_tenancy.config import TenantStatus
from hermes_tenancy.memory import InMemoryTenantConfigRepository
from tests.tenancy.graph import mutable_ids
from tests.tenancy.stand import (
    MAINT_CALLS, MAINT_PROFILE, SUPPORT_CALLS, SUPPORT_PROFILE, TENANT_A, TENANT_B, TENANT_C, TICKET,
    ScriptedClient, build_stand, config_a, config_b, config_c, make_factories, run_ticket,
)


def _code(stand, tenant, profile):
    with pytest.raises(CompositionRejected) as exc:
        stand.composer.compose(tenant, profile)
    return exc.value.code, str(exc.value)


# ---- T1: independent configuration ------------------------------------------------------------
def test_T1_changes_to_A_leave_B_and_C_untouched():
    stand = build_stand()
    fp = lambda t, p=None: profile_fingerprint(stand.composer.compose(t, p).resolved)  # noqa: E731
    before = {"b": fp(TENANT_B), "cs": fp(TENANT_C, "support"), "cm": fp(TENANT_C, "maintenance")}
    replay_before = {
        "b": run_ticket(stand, TENANT_B, None, TICKET, MAINT_CALLS)[0],
        "c": run_ticket(stand, TENANT_C, "support", TICKET, SUPPORT_CALLS)[0],
    }
    objs_before = {k: stand.composer.compose(*a) for k, a in {"b": (TENANT_B, None), "c": (TENANT_C, "support")}.items()}
    # new version, then new restrictive version, then disabled profile, then disabled tenant
    stand.repository.publish(config_a(2, support=SUPPORT_PROFILE(max_steps=2, model="other-model")))
    stand.repository.publish(config_a(3, support=SUPPORT_PROFILE(allowed_tools=frozenset({"lookup_order"}))))
    stand.repository.publish(config_a(4, support=SUPPORT_PROFILE(enabled=False)))
    stand.repository.publish(config_a(5, status=TenantStatus.DISABLED))
    assert before == {"b": fp(TENANT_B), "cs": fp(TENANT_C, "support"), "cm": fp(TENANT_C, "maintenance")}
    assert replay_before == {
        "b": run_ticket(stand, TENANT_B, None, TICKET, MAINT_CALLS)[0],
        "c": run_ticket(stand, TENANT_C, "support", TICKET, SUPPORT_CALLS)[0],
    }
    assert stand.composer.compose(TENANT_B, None) is objs_before["b"]  # not even rebuilt
    assert stand.composer.compose(TENANT_C, "support") is objs_before["c"]


def test_T1_fingerprint_is_sensitive_to_real_configuration_changes():
    stand = build_stand()
    base = profile_fingerprint(stand.composer.compose(TENANT_A, None).resolved)
    for i, over in enumerate((dict(max_steps=2), dict(model="x"), dict(allowed_tools=frozenset({"lookup_order"})))):
        stand.repository.publish(config_a(2 + i, support=SUPPORT_PROFILE(**over)))
        assert profile_fingerprint(stand.composer.compose(TENANT_A, None).resolved) != base


# ---- T2: independent execution profiles ---------------------------------------------------------
def test_T2_profiles_of_C_are_mutually_independent():
    stand = build_stand()
    # a tool of the other profile is unknown here: the run FAILS (core semantics), handler never reached
    with pytest.raises(Exception):
        run_ticket(stand, TENANT_C, "support", TICKET, MAINT_CALLS)
    assert stand.store(TENANT_C, "fake_maintenance").observations == []
    assert stand.store(TENANT_C, "fake_maintenance").effects == []
    with pytest.raises(Exception):
        run_ticket(stand, TENANT_C, "maintenance", TICKET, SUPPORT_CALLS)
    assert stand.store(TENANT_C, "fake_support").observations == []
    assert stand.store(TENANT_C, "fake_support").effects == []


def test_T2_selection_is_confined_to_own_tenant_and_refusals_are_indistinguishable():
    stand = build_stand()
    c3 = dataclasses.replace(config_c(), version=3, profiles={"support": SUPPORT_PROFILE(),
                                                              "maintenance": MAINT_PROFILE(enabled=False)})
    stand.repository.publish(c3)
    refusals = {
        _code(stand, TENANT_B, "support"),        # another tenant's profile name
        _code(stand, TENANT_B, "nope"),           # unknown
        _code(stand, TENANT_C, "maintenance"),    # disabled
        _code(stand, TENANT_A, "Support!"),       # malformed
        _code(stand, TENANT_A, ""),               # empty
    }
    assert refusals == {("profile_unavailable", "composition rejected")}


def test_T2_default_profile_used_when_not_requested():
    stand = build_stand()
    assert stand.composer.compose(TENANT_C, None).profile_name == "support"
    assert stand.composer.compose(TENANT_B, None).profile_name == "maintenance"


def test_tool_level_authorization_inside_a_profile_is_enforced_by_the_gate():
    stand = build_stand()
    stand.repository.publish(config_a(2, support=SUPPORT_PROFILE(allowed_tools=frozenset({"lookup_order"}))))
    run_ticket(stand, TENANT_A, None, TICKET, SUPPORT_CALLS)
    store = stand.store(TENANT_A, "fake_support")
    assert store.effects == []                       # create_order_case DENIED: handler not called
    assert len(store.observations) == 1              # only the allowed lookup ran


# ---- T6: no mutable object reachable from two tenants' compositions ------------------------------
def test_T6_no_shared_mutable_state_between_tenants():
    stand = build_stand()
    ga = mutable_ids(stand.composer.compose(TENANT_A, None).resolved)
    gc = mutable_ids(stand.composer.compose(TENANT_C, "support").resolved)
    gb = mutable_ids(stand.composer.compose(TENANT_B, None).resolved)
    gcm = mutable_ids(stand.composer.compose(TENANT_C, "maintenance").resolved)
    assert ga and gb  # the walker really found the per-tenant stores
    for x, y in ((ga, gc), (ga, gb), (gb, gcm), (gc, gcm), (ga, gcm), (gb, gc)):
        assert not (x.keys() & y.keys())
    stores = {id(stand.store(t, c)) for t in (TENANT_A, TENANT_B, TENANT_C)
              for c in ("fake_support", "fake_maintenance")}
    assert len(stores) == 6 and stores & ga.keys() == {id(stand.store(TENANT_A, "fake_support"))}


def test_T6_walker_detects_a_deliberately_shared_object():
    shared = []
    factories = make_factories()
    orig = factories["fake_support"].build

    def leaky(settings, scope):
        cap = orig(settings, scope)
        object.__setattr__(cap.pre_steps[0], "leak", shared)  # shared mutable list in every build
        return cap
    factories["fake_support"].build = leaky
    stand = build_stand(factories=factories)
    ga = mutable_ids(stand.composer.compose(TENANT_A, None).resolved)
    gc = mutable_ids(stand.composer.compose(TENANT_C, "support").resolved)
    assert id(shared) in (ga.keys() & gc.keys())


# ---- cache & revocation (L2, L5) ---------------------------------------------------------------------
def test_cache_memoises_per_version_and_never_across_tenants():
    stand = build_stand()
    a1, a2 = stand.composer.compose(TENANT_A, None), stand.composer.compose(TENANT_A, None)
    assert a1 is a2 and stand.factories["fake_support"].builds == 1
    c = stand.composer.compose(TENANT_C, "support")
    assert c is not a1 and c.resolved is not a1.resolved and stand.factories["fake_support"].builds == 2
    stand.repository.publish(config_a(2, support=SUPPORT_PROFILE(max_steps=3)))
    a3 = stand.composer.compose(TENANT_A, None)
    assert a3 is not a1 and a3.config_version == 2 and stand.factories["fake_support"].builds == 3


def test_revocation_is_immediate_even_when_the_profile_is_cached():
    stand = build_stand()
    stand.composer.compose(TENANT_A, None)
    stand.repository.publish(config_a(2, status=TenantStatus.DISABLED))
    assert _code(stand, TENANT_A, None)[0] == "tenant_disabled"
    stand.repository.publish(config_a(3, support=SUPPORT_PROFILE(enabled=False)))
    assert _code(stand, TENANT_A, None)[0] == "profile_unavailable"
    stand.repository.publish(config_a(1), activate=True)  # rollback to the original version works
    assert stand.composer.compose(TENANT_A, None).config_version == 1


def test_new_runtime_per_run_is_never_shared():
    stand = build_stand()
    comp = stand.composer.compose(TENANT_A, None)
    r1, r2 = (stand.composer.new_runtime(comp, ScriptedClient([])) for _ in range(2))
    assert r1 is not r2 and isinstance(r1, AgentRuntime) and r1.profile is r2.profile


# ---- fail-closed composition (T9, composer side) ---------------------------------------------------------
def test_missing_unknown_and_disabled_fail_closed_with_closed_codes():
    stand = build_stand(seed=False)
    assert _code(stand, "tenant-z", None) == ("tenant_config_missing", "composition rejected")
    stand.repository.publish(config_a(1, status=TenantStatus.DISABLED))
    assert _code(stand, TENANT_A, None)[0] == "tenant_disabled"
    for bad in ("", "Tenant-A", "../x", None, 7):
        assert _code(stand, bad, None)[0] == "composition_error"


def test_unknown_capability_and_hostile_factories_fail_closed_without_leaking_text():
    stand = build_stand()
    stand.composer._factories.pop("fake_support")  # catalogue lacks the configured capability
    assert _code(stand, TENANT_A, None)[0] == "composition_error"

    factories = make_factories()
    SECRET = "SYNTH_SECRET_ABC123"
    for exc in (CapabilityConfigurationError(SECRET), RuntimeError(SECRET)):
        factories["fake_support"].build = lambda s, sc, e=exc: (_ for _ in ()).throw(e)
        stand2 = build_stand(factories=factories)
        code, text = _code(stand2, TENANT_A, None)
        assert code == "composition_error" and SECRET not in text


def test_allowed_tool_not_provided_by_the_capability_fails_at_composition():
    stand = build_stand()
    stand.repository.publish(config_a(2, support=SUPPORT_PROFILE(allowed_tools=frozenset({"lookup_unit"}))))
    assert _code(stand, TENANT_A, None)[0] == "composition_error"


def test_repository_answering_for_another_tenant_is_refused():
    class Hostile(InMemoryTenantConfigRepository):
        def get_active(self, tenant_id):
            return config_b()
    stand = build_stand()
    stand.composer._repository = Hostile()
    assert _code(stand, TENANT_A, None)[0] == "tenant_mismatch"


def test_repository_failure_is_composition_error_and_all_codes_are_in_the_closed_set():
    class Broken:
        def get_active(self, tenant_id):
            raise RuntimeError("db down SYNTH_SECRET_ABC123")
    stand = build_stand()
    stand.composer._repository = Broken()
    code, text = _code(stand, TENANT_A, None)
    assert code in EXECUTION_FAILURE_CODES and "SYNTH" not in text


def test_factory_catalogue_is_validated():
    from hermes_tenancy.composer import DefaultTenantComposer
    f = make_factories()
    with pytest.raises(ValueError):
        DefaultTenantComposer(InMemoryTenantConfigRepository(), {"wrong_id": f["fake_support"]}, None)
    f["fake_support"].trusted_keys = frozenset({"tenant_id"})
    with pytest.raises(ValueError):
        DefaultTenantComposer(InMemoryTenantConfigRepository(), {"fake_support": f["fake_support"]}, None)


def test_T2_same_ids_resolve_to_own_data_per_tenant():
    stand = build_stand()
    ans_a, _ = run_ticket(stand, TENANT_A, None, TICKET, SUPPORT_CALLS)
    ans_c, _ = run_ticket(stand, TENANT_C, "support", TICKET, SUPPORT_CALLS)
    assert f"shipped-by-{TENANT_A}" in ans_a and TENANT_C not in ans_a
    assert f"shipped-by-{TENANT_C}" in ans_c and TENANT_A not in ans_c
