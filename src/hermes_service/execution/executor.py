"""Minimal ``RunExecutor`` (D6): one process, one attempt, no scheduler, no retry, no reclaim.

Implements the normative sequence of ``hermes_tenancy.contracts.RunExecutor`` against the ports
``RunStore`` and ``TenantComposer`` only. It knows nothing about SQL, HTTP, capabilities or
tenants' data, and it never calls a model directly: the composer builds the tenant-bound runtime.

What the executor itself guarantees (independent of what the composer or the model do):

* **No false success.** ``complete`` is called only if ``run`` returned normally, the runtime's
  last trace is ``COMPLETED`` and the answer is a non-empty string. Every other outcome ends in
  ``fail`` with a code from the closed set ``EXECUTION_FAILURE_CODES``.
* **Identity checks on the claim path.** The tenant comes from the claimed row. A composition for
  another tenant, or for a profile other than the one frozen on the run at creation, is refused
  (``tenant_mismatch`` / ``profile_unavailable``) before ``record_config_version`` and before any
  runtime exists, so no model call and no business effect can follow.
* **Fencing.** The version pin is recorded BEFORE the model runs. If any fenced write reports
  ``False`` the claim was lost: nothing further is written (no fail-after-lost-fence).
* **No leakage.** No exception text reaches the database, the API or the log; only the exception
  class name and the closed failure code are logged.
* **Crash behaviour.** If the process dies (or the final write itself fails) the run stays
  ``running``; there is no reclaim in Phase 03 (documented limitation L-2).

This is application-level orchestration. It is not process isolation: the runtime executes in the
service process with the service's database role.
"""

from __future__ import annotations

import logging
from typing import Final

from hermes_core.trace import AgentRunStatus
from hermes_tenancy.contracts import RunClaim, RunStore, TenantComposer
from hermes_tenancy.errors import (
    AGENT_EXECUTION_ERROR,
    COMPOSITION_ERROR,
    EXECUTION_FAILURE_CODES,
    PROFILE_UNAVAILABLE,
    RUN_NOT_COMPLETED,
    TENANT_MISMATCH,
    CompositionRejected,
    TenantMismatch,
)

logger = logging.getLogger("hermes_service.executor")

DEFAULT_LEASE_SECONDS: Final = 300


class MinimalRunExecutor:
    def __init__(
        self,
        store: RunStore,
        composer: TenantComposer,
        client: object,
        *,
        lease_owner: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> None:
        self._store = store
        self._composer = composer
        self._client = client  # injected LLM client (L4); carries no tenant state
        self._lease_owner = lease_owner
        self._lease_seconds = lease_seconds

    # ------------------------------------------------------------------ public
    def execute_next(self) -> bool:
        claim = self._store.claim_next(lease_owner=self._lease_owner, lease_seconds=self._lease_seconds)
        if claim is None:
            return False
        try:
            self._execute(claim)
        except Exception as exc:  # noqa: BLE001 - nothing may escape a claimed run unaccounted
            logger.error("executor_unexpected run=%s type=%s", claim.run_id, type(exc).__name__)
            self._fail(claim, AGENT_EXECUTION_ERROR)
        return True

    # ----------------------------------------------------------------- internals
    def _execute(self, claim: RunClaim) -> None:
        # 2. compose (fail-closed; the composer re-reads the active configuration, L5)
        try:
            composition = self._composer.compose(claim.tenant_id, claim.execution_profile)
        except CompositionRejected as exc:
            self._fail(claim, exc.code)
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("compose_failed run=%s type=%s", claim.run_id, type(exc).__name__)
            self._fail(claim, COMPOSITION_ERROR)
            return

        if composition.tenant_id != claim.tenant_id:
            self._fail(claim, TENANT_MISMATCH)
            return
        if claim.execution_profile is not None and composition.profile_name != claim.execution_profile:
            self._fail(claim, PROFILE_UNAVAILABLE)
            return

        # 3. pin the exact configuration version BEFORE any model call
        try:
            pinned = self._store.record_config_version(claim, composition.config_version)
        except Exception as exc:  # noqa: BLE001 (e.g. FK refusal: version is not this tenant's)
            logger.warning("pin_failed run=%s type=%s", claim.run_id, type(exc).__name__)
            self._fail(claim, COMPOSITION_ERROR)
            return
        if not pinned:
            return  # fence lost: someone else owns the outcome; write nothing

        # 4. build the request and a fresh tenant-bound runtime, run
        failure: str | None = None
        answer: object = None
        completed = False
        try:
            request = self._composer.prepare_run(composition, claim.ticket)
            runtime = self._composer.new_runtime(composition, self._client)
            answer = runtime.run(request)
            last = runtime.last_run
            completed = last is not None and last.status == AgentRunStatus.COMPLETED
        except TenantMismatch:
            failure = TENANT_MISMATCH
        except Exception as exc:  # noqa: BLE001
            logger.warning("run_failed run=%s type=%s", claim.run_id, type(exc).__name__)
            failure = AGENT_EXECUTION_ERROR
        if failure is not None:
            self._fail(claim, failure)
            return

        # 5. complete ONLY on a COMPLETED trace and a non-empty answer
        if not completed or not isinstance(answer, str) or not answer.strip():
            self._fail(claim, RUN_NOT_COMPLETED)
            return
        try:
            self._store.complete(claim, answer)  # False: fence lost, nothing else is written
        except Exception as exc:  # noqa: BLE001 (e.g. NUL in answer, storage failure)
            logger.error("complete_failed run=%s type=%s", claim.run_id, type(exc).__name__)
            self._fail(claim, AGENT_EXECUTION_ERROR)

    def _fail(self, claim: RunClaim, code: str) -> None:
        if code not in EXECUTION_FAILURE_CODES:  # defensive: only the closed set is ever written
            code = AGENT_EXECUTION_ERROR
        try:
            self._store.fail(claim, code)
        except Exception as exc:  # noqa: BLE001 - the run stays 'running' (documented)
            logger.error("fail_write_failed run=%s type=%s", claim.run_id, type(exc).__name__)
