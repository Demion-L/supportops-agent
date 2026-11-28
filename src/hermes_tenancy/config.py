"""``TenantConfig``: immutable, versioned, validated configuration of one enterprise.

Pure data + validation (no I/O, no secrets). Persistence is the repository's job
(``contracts.TenantConfigRepository``); this module defines the exact shape that is stored.

Phase 03 scope: capabilities/execution profiles, allowed tools, model label, step limit, validated
per-capability settings, opaque credential references (never resolved here). Not in scope: secret
resolution, quotas, per-tenant live model clients, provisioning.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from hermes_tenancy.errors import ProfileRejected, TenantConfigInvalid

__all__ = [
    "MAX_CAPABILITIES_PER_PROFILE",
    "ExecutionProfileConfig",
    "TenantConfig",
    "TenantStatus",
    "select_profile",
]

TENANT_ID_PATTERN: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # same as the service/DB check
PROFILE_NAME_PATTERN: Final = re.compile(r"[a-z][a-z0-9_]{0,31}")
CAPABILITY_ID_PATTERN: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
TOOL_NAME_PATTERN: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
CREDENTIAL_REF_PATTERN: Final = re.compile(r"[A-Za-z0-9_.:/-]{1,128}")

# D1: a profile selects exactly one capability in Phase 03 (Combined Capability Profile = P6).
MAX_CAPABILITIES_PER_PROFILE: Final = 1
MAX_PROFILES: Final = 16
MAX_SETTINGS_PER_CAPABILITY: Final = 32
MAX_SETTING_STRING: Final = 200
MAX_STEPS_LIMIT: Final = 50


class TenantStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


def _bad(reason: str = "invalid tenant configuration") -> TenantConfigInvalid:
    return TenantConfigInvalid(reason)  # fixed text, never the offending value


@dataclass(frozen=True)
class ExecutionProfileConfig:
    name: str
    capabilities: tuple[str, ...]
    allowed_tools: frozenset[str]
    model: str
    max_steps: int = 10
    enabled: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "capabilities", tuple(self.capabilities))
        object.__setattr__(self, "allowed_tools", frozenset(self.allowed_tools))
        if type(self.name) is not str or not PROFILE_NAME_PATTERN.fullmatch(self.name):
            raise _bad()
        if not (1 <= len(self.capabilities) <= MAX_CAPABILITIES_PER_PROFILE):
            raise _bad()
        if any(type(c) is not str or not CAPABILITY_ID_PATTERN.fullmatch(c) for c in self.capabilities):
            raise _bad()
        if any(type(t) is not str or not TOOL_NAME_PATTERN.fullmatch(t) for t in self.allowed_tools):
            raise _bad()
        if type(self.model) is not str or not (1 <= len(self.model) <= 100):
            raise _bad()
        if type(self.max_steps) is not int or not (1 <= self.max_steps <= MAX_STEPS_LIMIT):
            raise _bad()
        if type(self.enabled) is not bool:
            raise _bad()

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "capabilities": list(self.capabilities),
            "allowed_tools": sorted(self.allowed_tools),
            "model": self.model,
            "max_steps": self.max_steps,
            "enabled": self.enabled,
        }


def _freeze_settings(raw: object) -> Mapping[str, Mapping[str, object]]:
    if not isinstance(raw, Mapping):
        raise _bad()
    out: dict[str, Mapping[str, object]] = {}
    for cap_id, values in raw.items():
        if type(cap_id) is not str or not CAPABILITY_ID_PATTERN.fullmatch(cap_id):
            raise _bad()
        if not isinstance(values, Mapping) or len(values) > MAX_SETTINGS_PER_CAPABILITY:
            raise _bad()
        checked: dict[str, object] = {}
        for key, value in values.items():
            if type(key) is not str or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key):
                raise _bad()
            vt = type(value)
            if vt is str:
                if len(value) > MAX_SETTING_STRING:
                    raise _bad()
            elif vt is int or vt is bool:
                pass
            elif vt is float:
                if value != value or value in (float("inf"), float("-inf")):
                    raise _bad()
            else:  # only JSON scalars: no nesting, no null, no objects
                raise _bad()
            checked[key] = value
        out[cap_id] = MappingProxyType(checked)
    return MappingProxyType(out)


@dataclass(frozen=True)
class TenantConfig:
    tenant_id: str
    version: int
    status: TenantStatus
    default_profile: str
    profiles: Mapping[str, ExecutionProfileConfig]
    capability_settings: Mapping[str, Mapping[str, object]] = MappingProxyType({})
    credential_refs: Mapping[str, str] = MappingProxyType({})  # opaque; not resolved in Phase 03

    def __post_init__(self) -> None:
        if type(self.tenant_id) is not str or not TENANT_ID_PATTERN.fullmatch(self.tenant_id):
            raise _bad()
        if type(self.version) is not int or self.version < 1:
            raise _bad()
        object.__setattr__(self, "status", TenantStatus(self.status))  # ValueError -> fail closed
        profiles = dict(self.profiles)
        if not (1 <= len(profiles) <= MAX_PROFILES):
            raise _bad()
        for name, profile in profiles.items():
            if not isinstance(profile, ExecutionProfileConfig) or profile.name != name:
                raise _bad()
        if self.default_profile not in profiles:
            raise _bad()
        object.__setattr__(self, "profiles", MappingProxyType(profiles))
        settings = _freeze_settings(self.capability_settings)
        used = {c for p in profiles.values() for c in p.capabilities}
        if not set(settings) <= used:  # settings for a capability no profile uses are a mistake
            raise _bad()
        object.__setattr__(self, "capability_settings", settings)
        refs = dict(self.credential_refs)
        for key, ref in refs.items():
            if (
                type(key) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key)
                or type(ref) is not str
                or not CREDENTIAL_REF_PATTERN.fullmatch(ref)
            ):
                raise _bad()
        object.__setattr__(self, "credential_refs", MappingProxyType(refs))

    # --- canonical (de)serialisation: the exact shape persisted by the repository -------------
    def to_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "version": self.version,
            "status": self.status.value,
            "default_profile": self.default_profile,
            "profiles": {n: self.profiles[n].to_dict() for n in sorted(self.profiles)},
            "capability_settings": {
                c: dict(sorted(v.items())) for c, v in sorted(self.capability_settings.items())
            },
            "credential_refs": dict(sorted(self.credential_refs.items())),
        }

    @classmethod
    def from_dict(cls, data: object) -> TenantConfig:
        """Strict: unknown or missing keys are rejected (a stored document is not trusted blindly)."""

        allowed = {
            "tenant_id", "version", "status", "default_profile", "profiles",
            "capability_settings", "credential_refs",
        }
        if not isinstance(data, Mapping) or set(data) != allowed:
            raise _bad()
        raw_profiles = data["profiles"]
        if not isinstance(raw_profiles, Mapping):
            raise _bad()
        profile_keys = {"name", "capabilities", "allowed_tools", "model", "max_steps", "enabled"}
        profiles: dict[str, ExecutionProfileConfig] = {}
        for name, p in raw_profiles.items():
            if not isinstance(p, Mapping) or set(p) != profile_keys:
                raise _bad()
            try:
                profiles[name] = ExecutionProfileConfig(
                    name=p["name"], capabilities=tuple(p["capabilities"]),
                    allowed_tools=frozenset(p["allowed_tools"]), model=p["model"],
                    max_steps=p["max_steps"], enabled=p["enabled"],
                )
            except TypeError:
                raise _bad() from None
        try:
            return cls(
                tenant_id=data["tenant_id"], version=data["version"], status=data["status"],
                default_profile=data["default_profile"], profiles=profiles,
                capability_settings=data["capability_settings"],
                credential_refs=data["credential_refs"],
            )
        except (TypeError, ValueError) as exc:
            if isinstance(exc, TenantConfigInvalid):
                raise
            raise _bad() from None

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    @property
    def config_hash(self) -> str:
        """sha256 over the canonical form: identity of the exact configuration content."""

        return hashlib.sha256(self.canonical_json().encode()).hexdigest()


def select_profile(config: TenantConfig | None, requested: str | None) -> ExecutionProfileConfig:
    """Resolve the effective execution profile inside ONE tenant's trusted configuration.

    ``requested=None`` means "omitted" -> ``config.default_profile``. A missing config, a disabled
    tenant, an unknown or disabled profile, or a malformed name all raise the same
    ``ProfileRejected`` (fail-closed, indistinguishable). A profile of another tenant can never be
    selected: the lookup is only into ``config.profiles``.
    """

    if config is None or config.status is not TenantStatus.ACTIVE:
        raise ProfileRejected("profile unavailable")
    name = config.default_profile if requested is None else requested
    if type(name) is not str:
        raise ProfileRejected("profile unavailable")
    profile = config.profiles.get(name)
    if profile is None or not profile.enabled:
        raise ProfileRejected("profile unavailable")
    return profile
