"""Fixtures shared by the PG service-slice tests (profile selection, executor)."""

from __future__ import annotations

import uuid

import pytest
from test_alpha_beta_integration_pg import SETTINGS, bearer, issue
from test_tickets_post_pg import BODY, post

from hermes_service.app import create_app
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.repositories.credentials import PostgresCredentialRepository
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_service.repositories.tickets import PgTicketRepository
from hermes_service.routers.tickets import create_tickets_router
from tests.c2_support import CountingClient, FakeComposer


@pytest.fixture
def svc(pool):
    class S:
        configs = PgTenantConfigRepository(pool)
        store = PgRunStore(pool)
        tickets = PgTicketRepository(pool)
        composer = FakeComposer(configs)
        client = CountingClient()
        app = create_app(SETTINGS, credentials=PostgresCredentialRepository(pool, touch_min_interval_seconds=0),
                         v1_routers=[create_tickets_router(tickets)])
        executor = MinimalRunExecutor(store, composer, client, lease_owner="w-test")

        @staticmethod
        def headers(tenant):
            return bearer(issue(pool, tenant=tenant, scopes=("tickets:write", "tickets:read"))[0])

        @staticmethod
        def row(ticket_id):
            with pool.connection() as c:
                return c.execute("SELECT r.* FROM runs r JOIN tickets t ON t.ticket_id=r.ticket_id "
                                 "WHERE t.ticket_id=%s", (ticket_id,)).fetchone()

    S.pool = pool
    return S


def new(svc, tenant, body=None, key=None):
    h = svc.headers(tenant)
    r = post(svc.app, h, body or BODY, key=key or "k-" + uuid.uuid4().hex[:12])
    return h, r



def new(svc, tenant, body=None, key=None):
    h = svc.headers(tenant)
    r = post(svc.app, h, body or BODY, key=key or "k-" + uuid.uuid4().hex[:12])
    return h, r
