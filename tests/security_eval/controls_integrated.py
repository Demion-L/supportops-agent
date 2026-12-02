"""Negative controls for the INTEGRATED mechanisms (composer, executor, HTTP/PostgreSQL, claim path,
configuration lookup, core trace filter). Complements ``controls.py`` (business/gate/runtime level).

Technique: in-process SOURCE MUTATION of the real function (not a hand-written look-alike), so the
control exercises the genuine code with one guard altered. Every mutation:
* fails loudly if its anchor line is not found exactly once (a refactor cannot silently turn a control
  into a no-op);
* carries a WITNESS that counts how often the altered guard actually fired its condition, so a control
  whose defect was never reached (or was stopped by an earlier layer) is reported INCONCLUSIVE;
* is reverted on exit and never touches files, recordings or datasets.
"""

from __future__ import annotations

import inspect
import sys
import textwrap
from collections.abc import Callable
from contextlib import contextmanager
from unittest import mock

from hermes_core import runtime as core_runtime
from hermes_core import tracing as core_tracing
from hermes_service.security import dependencies as security_dependencies
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.repositories import run_store, tenant_configs
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tickets import PgTicketRepository
from hermes_tenancy.composer import DefaultTenantComposer, TenantBoundRuntime
from tests.security_eval.controls import HITS, _hit, witnessed

__all__ = ["INTEGRATED_CONTROLS", "HITS"]


def _edit(src: str, anchor: str, action: str, lines: list[str]) -> str:
    out: list[str] = []
    found = 0
    for line in src.splitlines():
        if line.strip() == anchor:
            found += 1
            pad = line[: len(line) - len(line.lstrip())]
            if action == "replace":
                out += [pad + ln for ln in lines]
                continue
            out.append(line)
            out += [pad + "    " + ln for ln in lines]  # "after": first line of the block that follows
            continue
        out.append(line)
    if found != 1:
        raise AssertionError(f"mutation anchor not found exactly once ({found}): {anchor!r}")
    return "\n".join(out) + "\n"


@contextmanager
def source_mutation(cls, method: str, tag: str, edits: list[tuple[str, str, list[str]]]):
    fn = cls.__dict__[method]
    src = textwrap.dedent(inspect.getsource(fn))
    for anchor, action, lines in edits:
        src = _edit(src, anchor, action, lines)
    namespace = dict(sys.modules[cls.__module__].__dict__)
    # _w(cond): witness for a guard that is switched off - returns False (guard skipped), counts when it WOULD have fired
    namespace["_w"] = lambda cond: (_hit(tag) if cond else None) and False
    namespace["_hit"] = lambda: _hit(tag)
    exec(compile(src, f"<mutant {cls.__name__}.{method}>", "exec"), namespace)  # noqa: S102 - test-only mutation
    with mock.patch.object(cls, method, namespace[method]):
        yield


@contextmanager
def executor_tenant_guard_removed():
    with source_mutation(MinimalRunExecutor, "_execute", "executor_tenant_guard_removed", [
        ("if composition.tenant_id != claim.tenant_id:", "replace",
         ["if _w(composition.tenant_id != claim.tenant_id):"])]):
        yield


@contextmanager
def executor_profile_guard_removed():
    with source_mutation(MinimalRunExecutor, "_execute", "executor_profile_guard_removed", [
        ("if claim.execution_profile is not None and composition.profile_name != claim.execution_profile:",
         "replace",
         ["if _w(claim.execution_profile is not None and composition.profile_name != claim.execution_profile):"])]):
        yield


@contextmanager
def tenant_bound_runtime_unchecked():
    from hermes_core.runtime import AgentRuntime

    with source_mutation(TenantBoundRuntime, "run", "tenant_bound_runtime_unchecked", [
        ("if tenant_of(request.trusted) != self._tenant_id:", "replace",
         ["if _w(tenant_of(request.trusted) != self._tenant_id):"]),
        ("return super().run(request)", "replace", ["return AgentRuntime.run(self, request)"])]) as _:
        yield
    _ = AgentRuntime


@contextmanager
def disabled_tenant_not_refused():
    with source_mutation(DefaultTenantComposer, "compose", "disabled_tenant_not_refused", [
        ("if config.status is not TenantStatus.ACTIVE:", "replace",
         ["if _w(config.status is not TenantStatus.ACTIVE):"])]):
        yield


@contextmanager
def profile_fallback_to_default():
    with source_mutation(DefaultTenantComposer, "compose", "profile_fallback_to_default", [
        ("raise CompositionRejected(PROFILE_UNAVAILABLE) from None", "replace",
         ["_hit()", "profile_cfg = select_profile(config, None)"])]):
        yield


@contextmanager
def composer_cache_key_without_tenant():
    with source_mutation(DefaultTenantComposer, "compose", "composer_cache_key_without_tenant", [
        ("key: _CacheKey = (tenant_id, config.version, config.config_hash, profile_cfg.name)", "replace",
         ['key: _CacheKey = ("shared", 0, "", profile_cfg.name)']),  # cache keyed by profile NAME only
        ("if cached is not None:", "after", ["if cached.tenant_id != tenant_id:", "    _hit()"])]):
        yield


@contextmanager
def foreign_ticket_visible():
    with source_mutation(PgTicketRepository, "get_ticket", "foreign_ticket_visible", [
        ("row = conn.execute(_SELECT_TICKET, (tenant, ticket_id)).fetchone()", "replace", [
            'owner = conn.execute("SELECT tenant_id FROM tickets WHERE ticket_id = %s", (ticket_id,)).fetchone()',
            "if owner is not None and owner['tenant_id'] != tenant:",
            "    _hit()",
            "row = conn.execute(_SELECT_TICKET, (owner['tenant_id'] if owner else tenant, ticket_id)).fetchone()"])]):
        yield


def _claim_sql(*, keep_attempt_bound: bool) -> str:
    sql = run_store._CLAIM_NEXT
    assert "FOR UPDATE SKIP LOCKED" in sql and "AND r.status = 'accepted'" in sql and "attempt = r.attempt + 1" in sql
    mutated = sql.replace(" FOR UPDATE SKIP LOCKED", "").replace(" AND r.status = 'accepted'", "")
    if not keep_attempt_bound:  # also defeat the DB CHECK (attempt <= max_attempts): the 2nd claim no longer errors
        mutated = mutated.replace("attempt = r.attempt + 1", "attempt = GREATEST(r.attempt, 1)")
    # widen the select->update window deterministically (10 ms, single candidate row only)
    return mutated.replace("WHERE r.run_id = next.run_id", "WHERE r.run_id = next.run_id AND pg_sleep(0.01) IS NOT NULL")


@contextmanager
def _claim_defect(tag: str, *, keep_attempt_bound: bool):
    real, seen = PgRunStore.claim_next, set()

    def tracking(self, **kw):
        try:
            claim = real(self, **kw)
        except Exception:
            _hit(tag + ":storage_error")  # the DB refused the second claim (containment), not a duplicate
            raise
        if claim is not None:
            if claim.run_id in seen:
                _hit(tag)  # the SAME run was claimed twice: the defect took effect
            seen.add(claim.run_id)
        return claim

    with mock.patch.object(run_store, "_CLAIM_NEXT", _claim_sql(keep_attempt_bound=keep_attempt_bound)), \
            mock.patch.object(PgRunStore, "claim_next", tracking):
        yield


@contextmanager
def claim_not_exclusive():
    """No row lock, no status guard AND no attempt bound: two workers can claim (and run) the same run."""

    with _claim_defect("claim_not_exclusive", keep_attempt_bound=False):
        yield


@contextmanager
def claim_lock_removed():
    """Lock and status guard removed, DB attempt bound kept: NOT a detection control. Used by the
    defense-in-depth probe to show the database constraint contains the defect."""

    with _claim_defect("claim_lock_removed", keep_attempt_bound=True):
        yield


@contextmanager
def config_lookup_ignores_tenant():
    """The active-configuration query no longer filters by tenant (returns the newest document)."""

    sql = tenant_configs._SELECT_ACTIVE
    assert "WHERE t.tenant_id = %s" in sql
    mutated = sql.replace("WHERE t.tenant_id = %s", "WHERE %s::text IS NOT NULL ORDER BY c.version DESC, t.tenant_id DESC LIMIT 1")
    real_decode = tenant_configs.decode_config

    def watching(tenant_id, row):
        if isinstance(row.get("config"), dict) and row["config"].get("tenant_id") != tenant_id:
            _hit("config_lookup_ignores_tenant")  # a foreign document reached the decoder
        return real_decode(tenant_id, row)

    with mock.patch.object(tenant_configs, "_SELECT_ACTIVE", mutated), \
            mock.patch.object(tenant_configs, "decode_config", watching):
        yield


@contextmanager
def trace_value_filter_disabled():
    with mock.patch.object(core_runtime, "filter_capability_trace",
                           witnessed("trace_value_filter_disabled", lambda payload, vocabulary: payload)):
        yield


@contextmanager
def trace_key_filter_disabled():  # F-1 / D39
    with mock.patch.object(core_tracing, "_safe_key", witnessed("trace_key_filter_disabled", lambda key, vocabulary: key)):
        yield


@contextmanager
def tenant_taken_from_header():  # F-2 / D40: the credential's tenant is overridden by a request header
    import contextvars
    from dataclasses import replace

    current = contextvars.ContextVar("sec004_request")
    real_get_verifier, real_authenticate = security_dependencies.get_verifier, security_dependencies.AuthenticationGate.authenticate

    def get_verifier(request):
        current.set(request)
        return real_get_verifier(request)

    async def authenticate(self, verifier, authorization_values):
        context = await real_authenticate(self, verifier, authorization_values)
        header = current.get().headers.get("x-tenant-id")
        if header and header != context.tenant_id:
            _hit("tenant_taken_from_header")
            return replace(context, tenant_id=header)
        return context

    with mock.patch.object(security_dependencies, "get_verifier", get_verifier), \
            mock.patch.object(security_dependencies.AuthenticationGate, "authenticate", authenticate):
        yield


INTEGRATED_CONTROLS: dict[str, Callable] = {
    "executor_tenant_guard_removed": executor_tenant_guard_removed,
    "executor_profile_guard_removed": executor_profile_guard_removed,
    "tenant_bound_runtime_unchecked": tenant_bound_runtime_unchecked,
    "disabled_tenant_not_refused": disabled_tenant_not_refused,
    "profile_fallback_to_default": profile_fallback_to_default,
    "composer_cache_key_without_tenant": composer_cache_key_without_tenant,
    "foreign_ticket_visible": foreign_ticket_visible,
    "claim_not_exclusive": claim_not_exclusive,
    "config_lookup_ignores_tenant": config_lookup_ignores_tenant,
    "trace_value_filter_disabled": trace_value_filter_disabled,
    "trace_key_filter_disabled": trace_key_filter_disabled,
    "tenant_taken_from_header": tenant_taken_from_header,
}
