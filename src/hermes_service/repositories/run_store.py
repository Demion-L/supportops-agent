"""PostgreSQL ``RunStore`` (contract: ``hermes_tenancy.contracts``): claim, pin, complete, fail.

Concurrency and fencing
-----------------------
* ``claim_next`` is ONE statement: ``SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1`` feeding an
  ``UPDATE``. Concurrent claimers never block each other and never obtain the same run; the first
  claim sets ``attempt = 1`` and ``max_attempts = 1`` (the column default, CHECK ``attempt <=
  max_attempts``) makes a second attempt impossible. Only ``accepted`` runs are claimable: a
  ``running`` run is NEVER re-claimed (no reclaim, no retry in Phase 03, D6); one left behind by a
  crash stays ``running`` until Phase 07.
* The fencing token is ``(tenant_id, run_id, attempt, lease_owner)``. Every state change is a
  conditional UPDATE on it plus ``status = 'running'`` and reports ``False`` (writing nothing) when
  the row no longer matches. The terminal state clears the lease, so a second write of the same
  token also matches nothing. ``lease_until`` is recorded for observability and Phase 07; it is not
  an expiry check here, because nothing may reclaim and refusing late results would only lose work.

Tenant identity
---------------
``claim_next`` is the one deliberately tenant-global statement (an executor is trusted service
code, not a tenant request; ADR-001 L-4) -- it is an explicit entry in the SQL-guard allowlist.
The tenant it returns is the one stored on the run row (written by the authenticated create path,
immutable by trigger); the ticket is then read with THAT tenant in the predicate, in the same
transaction. Every other statement is tenant-scoped.

Application-level isolation only: nothing here is enforced by row-level security.
SQL text is constant, every value is a bound parameter; failures surface as fixed-text errors.
"""

from __future__ import annotations

import re
from typing import Final

import psycopg

from hermes_service.db.errors import InvalidRepositoryInput, StorageFailure
from hermes_service.db.pool import DatabasePool
from hermes_service.repositories import _inputs
from hermes_tenancy.contracts import RunClaim, TicketInput
from hermes_tenancy.errors import EXECUTION_FAILURE_CODES

_LEASE_OWNER: Final = re.compile(r"[A-Za-z0-9._:-]{1,128}")
MAX_LEASE_SECONDS: Final = 3600

_CLAIM_NEXT: Final = (
    "WITH next AS ("
    "SELECT run_id FROM runs WHERE status = 'accepted' AND attempt < max_attempts "
    "ORDER BY created_at, run_id LIMIT 1 FOR UPDATE SKIP LOCKED) "
    "UPDATE runs r SET status = 'running', attempt = r.attempt + 1, lease_owner = %s, "
    "lease_until = now() + make_interval(secs => %s::double precision), started_at = now() "
    "FROM next WHERE r.run_id = next.run_id AND r.status = 'accepted' "
    "RETURNING r.run_id, r.tenant_id, r.ticket_id, r.attempt, r.lease_owner, r.execution_profile"
)
_SELECT_TICKET: Final = (
    "SELECT ticket_id, customer_id, message, order_id FROM tickets "
    "WHERE tenant_id = %s AND ticket_id = %s"
)
_FENCE: Final = (
    "WHERE tenant_id = %s AND run_id = %s AND attempt = %s AND lease_owner = %s AND status = 'running'"
)
_RECORD_VERSION: Final = (
    "UPDATE runs SET config_version = %s "
    + _FENCE
    + " AND (config_version IS NULL OR config_version = %s)"
)
_COMPLETE: Final = (
    "UPDATE runs SET status = 'completed', answer = %s, finished_at = now(), "
    "lease_owner = NULL, lease_until = NULL " + _FENCE
)
_FAIL: Final = (
    "UPDATE runs SET status = 'failed', failure_code = %s, finished_at = now(), "
    "lease_owner = NULL, lease_until = NULL " + _FENCE
)

# The only statements ``_fenced`` may run: all of them carry the full fence incl. the tenant.
_FENCED_STATEMENTS: Final = frozenset({_RECORD_VERSION, _COMPLETE, _FAIL})


def _check_claim(claim: object) -> RunClaim:
    if not isinstance(claim, RunClaim):
        raise InvalidRepositoryInput("claim")
    _inputs.validate_tenant_id(claim.tenant_id)
    if (
        not isinstance(claim.run_id, str)
        or re.fullmatch(r"run_[0-9a-f]{32}", claim.run_id) is None
        or type(claim.attempt) is not int
        or claim.attempt < 1
        or not isinstance(claim.lease_owner, str)
        or _LEASE_OWNER.fullmatch(claim.lease_owner) is None
    ):
        raise InvalidRepositoryInput("claim")
    return claim


class PgRunStore:
    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool

    def claim_next(self, *, lease_owner: str, lease_seconds: int) -> RunClaim | None:
        if not isinstance(lease_owner, str) or _LEASE_OWNER.fullmatch(lease_owner) is None:
            raise InvalidRepositoryInput("lease_owner")
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= MAX_LEASE_SECONDS:
            raise InvalidRepositoryInput("lease_seconds")
        failed = False
        claim: RunClaim | None = None
        try:
            with self._pool.connection() as conn:
                with conn.transaction():  # claim + ticket read commit together or not at all
                    run = conn.execute(_CLAIM_NEXT, (lease_owner, lease_seconds)).fetchone()
                    if run is not None:
                        ticket = conn.execute(
                            _SELECT_TICKET, (run["tenant_id"], run["ticket_id"])
                        ).fetchone()
                        if ticket is None:  # impossible (composite FK); roll back the claim
                            raise StorageFailure()
                        claim = RunClaim(
                            run_id=run["run_id"],
                            tenant_id=run["tenant_id"],
                            attempt=run["attempt"],
                            lease_owner=run["lease_owner"],
                            ticket=TicketInput(
                                ticket_id=ticket["ticket_id"],
                                customer_id=ticket["customer_id"],
                                message=ticket["message"],
                                order_id=ticket["order_id"],
                            ),
                            execution_profile=run["execution_profile"],
                        )
        except psycopg.Error:
            failed = True
        if failed:
            raise StorageFailure()
        return claim

    def _fenced(self, sql: str, params: tuple[object, ...]) -> bool:
        if sql not in _FENCED_STATEMENTS:  # the only way a statement reaches execute() here
            raise InvalidRepositoryInput("statement")
        failed = False
        changed = 0
        try:
            with self._pool.connection() as conn:
                changed = conn.execute(sql, params).rowcount
        except psycopg.Error:
            failed = True
        if failed:
            raise StorageFailure()
        return changed == 1

    def record_config_version(self, claim: RunClaim, config_version: int) -> bool:
        c = _check_claim(claim)
        if type(config_version) is not int or not 1 <= config_version <= 2**31 - 1:
            raise InvalidRepositoryInput("config_version")
        # A version that is not one of THIS tenant's published versions violates the composite FK
        # (runs_config_version_fk) and surfaces as StorageFailure: the pin can never name another
        # tenant's configuration.
        return self._fenced(
            _RECORD_VERSION,
            (config_version, c.tenant_id, c.run_id, c.attempt, c.lease_owner, config_version),
        )

    def complete(self, claim: RunClaim, answer: str) -> bool:
        c = _check_claim(claim)
        if not isinstance(answer, str) or not answer.strip():
            raise InvalidRepositoryInput("answer")  # a run never completes without an answer
        if "\x00" in answer:
            raise InvalidRepositoryInput("answer")
        try:
            answer.encode("utf-8")
        except UnicodeEncodeError:
            raise InvalidRepositoryInput("answer") from None
        return self._fenced(_COMPLETE, (answer, c.tenant_id, c.run_id, c.attempt, c.lease_owner))

    def fail(self, claim: RunClaim, failure_code: str) -> bool:
        c = _check_claim(claim)
        if failure_code not in EXECUTION_FAILURE_CODES:
            raise InvalidRepositoryInput("failure_code")
        return self._fenced(_FAIL, (failure_code, c.tenant_id, c.run_id, c.attempt, c.lease_owner))
