"""Shared test doubles for the service-side tenancy work (Claude 2 scope).

``FakeComposer`` stands in for the real ``TenantComposer`` (Claude 1, E2P03-04) until G2: it reads
the tenant's ACTIVE configuration from a real ``TenantConfigRepository`` on every compose (L5),
selects the profile with the frozen ``select_profile`` and refuses with the closed failure codes.
It builds no capability and no model client: ``FakeRuntime`` derives its answer from the claim only.
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

from hermes_core.trace import AgentRunStatus
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig, select_profile
from hermes_tenancy.contracts import Composition, TicketInput
from hermes_tenancy.errors import (
    PROFILE_UNAVAILABLE,
    TENANT_CONFIG_MISSING,
    TENANT_DISABLED,
    CompositionRejected,
    ProfileRejected,
)


def make_config(
    tenant_id: str = "tenant-a",
    version: int = 1,
    *,
    status: str = "active",
    profiles: dict[str, bool] | None = None,
    default: str | None = None,
    settings: dict[str, dict[str, object]] | None = None,
) -> TenantConfig:
    """``profiles``: name -> enabled. Default: one enabled profile ``support``."""
    profiles = {"support": True} if profiles is None else profiles
    built = {
        name: ExecutionProfileConfig(
            name=name,
            capabilities=("supportops",),
            allowed_tools=frozenset({"get_order_status"}),
            model="fake-model",
            max_steps=5,
            enabled=enabled,
        )
        for name, enabled in profiles.items()
    }
    return TenantConfig(
        tenant_id=tenant_id,
        version=version,
        status=status,  # type: ignore[arg-type]
        default_profile=default or next(iter(built)),
        profiles=built,
        capability_settings=settings or {},
    )


class CountingClient:
    """Stands in for the LLM client: any use is counted. No network, never paid."""

    def __init__(self) -> None:
        self.calls = 0


class FakeRuntime:
    def __init__(self, composition, client, behaviour: SimpleNamespace) -> None:
        self._composition, self._client, self._b = composition, client, behaviour
        self.last_run = None

    def run(self, request) -> str:
        self._client.calls += 1  # "the model was called"
        if self._b.hook is not None:
            self._b.hook(self._composition, request)
        if self._b.raises is not None:
            raise self._b.raises
        self.last_run = SimpleNamespace(status=self._b.status)
        ticket: TicketInput = request.ticket
        return self._b.answer(self._composition.tenant_id, ticket)


class FakeComposer:
    def __init__(self, configs) -> None:
        self._configs = configs
        self.behaviour = SimpleNamespace(
            answer=lambda tenant, ticket: f"answer for {tenant}/{ticket.ticket_id}",
            status=AgentRunStatus.COMPLETED,
            raises=None,
            hook=None,
        )
        self.compose_calls: list[tuple[str, str | None]] = []
        self.override: Callable[[Composition], Composition] | None = None

    def compose(self, tenant_id: str, requested_profile: str | None) -> Composition:
        self.compose_calls.append((tenant_id, requested_profile))
        config = self._configs.get_active(tenant_id)
        if config is None:
            raise CompositionRejected(TENANT_CONFIG_MISSING)
        try:
            profile = select_profile(config, requested_profile)
        except ProfileRejected:
            code = TENANT_DISABLED if config.status.value != "active" else PROFILE_UNAVAILABLE
            raise CompositionRejected(code) from None
        composition = Composition(
            tenant_id=config.tenant_id,
            profile_name=profile.name,
            config_version=config.version,
            config_hash=config.config_hash,
            resolved=None,  # type: ignore[arg-type]
            factory=None,  # type: ignore[arg-type]
        )
        return self.override(composition) if self.override else composition

    def prepare_run(self, composition: Composition, ticket: TicketInput):
        return SimpleNamespace(tenant=composition.tenant_id, ticket=ticket)

    def new_runtime(self, composition: Composition, client: object) -> FakeRuntime:
        return FakeRuntime(composition, client, self.behaviour)
