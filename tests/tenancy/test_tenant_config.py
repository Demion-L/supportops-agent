import copy

import pytest

from hermes_tenancy.config import (
    ExecutionProfileConfig, TenantConfig, TenantStatus, select_profile,
)
from hermes_tenancy.errors import ProfileRejected, TenantConfigInvalid


def profile(name="support", **kw):
    base = dict(name=name, capabilities=("supportops",), allowed_tools=frozenset({"lookup_order"}), model="m")
    base.update(kw)
    return ExecutionProfileConfig(**base)


def config(tenant="tenant-a", version=1, **kw):
    base = dict(
        tenant_id=tenant, version=version, status=TenantStatus.ACTIVE, default_profile="support",
        profiles={"support": profile(), "maint": profile("maint", capabilities=("property_maintenance",))},
        capability_settings={"supportops": {"refund_window_days": 30}},
        credential_refs={"crm": "vault:crm/main"},
    )
    base.update(kw)
    return TenantConfig(**base)


def test_roundtrip_and_hash_are_deterministic():
    c = config()
    again = TenantConfig.from_dict(copy.deepcopy(c.to_dict()))
    assert again == c and again.config_hash == c.config_hash
    assert config(version=2).config_hash != c.config_hash
    assert config(tenant="tenant-b").config_hash != c.config_hash


def test_config_is_immutable():
    c = config()
    with pytest.raises(TypeError):
        c.profiles["x"] = profile("x")
    with pytest.raises(TypeError):
        c.capability_settings["supportops"]["k"] = 1
    with pytest.raises(Exception):
        c.version = 2


@pytest.mark.parametrize("kw", [
    dict(tenant="Tenant_A"), dict(version=0), dict(default_profile="nope"),
    dict(status="weird"), dict(capability_settings={"unused_cap": {"a": 1}}),
    dict(capability_settings={"supportops": {"a": [1]}}),
    dict(credential_refs={"crm": "bad ref with spaces"}),
    dict(profiles={}),
])
def test_invalid_configs_fail_closed_with_fixed_message(kw):
    with pytest.raises((TenantConfigInvalid, ValueError)) as e:
        config(**kw)
    assert "tenant-a" not in str(e.value)


def test_profile_limits_and_single_capability_rule():
    with pytest.raises(TenantConfigInvalid):
        profile(capabilities=("supportops", "property_maintenance"))  # D1: no combined profile
    with pytest.raises(TenantConfigInvalid):
        profile(max_steps=0)
    with pytest.raises(TenantConfigInvalid):
        profile(model="")


def test_from_dict_is_strict():
    d = config().to_dict()
    d["extra"] = 1
    with pytest.raises(TenantConfigInvalid):
        TenantConfig.from_dict(d)
    d = config().to_dict()
    d["profiles"]["support"]["secret"] = "x"
    with pytest.raises(TenantConfigInvalid):
        TenantConfig.from_dict(d)


def test_select_profile_default_explicit_and_indistinguishable_rejections():
    c = config(profiles={"support": profile(), "maint": profile("maint", enabled=False)})
    assert select_profile(c, None).name == "support"
    assert select_profile(c, "support").name == "support"
    messages = set()
    for requested in ("maint", "unknown", "SUPPORT", "", 5):
        with pytest.raises(ProfileRejected) as e:
            select_profile(c, requested)
        messages.add((str(e.value), e.value.code))
    assert len(messages) == 1  # disabled == unknown == malformed
    with pytest.raises(ProfileRejected):
        select_profile(None, None)
    with pytest.raises(ProfileRejected):
        select_profile(config(status=TenantStatus.DISABLED), None)
