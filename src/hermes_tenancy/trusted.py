"""Trusted Tenant Execution Context: the one place a tenant enters a ``TrustedContext``.

``tenant_id`` is a reserved trusted key. Only composition code (``TenantComposer``) calls
``build_trusted_context``; capabilities contribute *domain* identifiers only and cannot supply or
override the tenant key. The core stays tenant-neutral: for it this is an ordinary declared key.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from hermes_core.contracts import TrustedContext
from hermes_tenancy.config import TENANT_ID_PATTERN

TENANT_KEY: Final = "tenant_id"
_TENANT_ID: Final = TENANT_ID_PATTERN

__all__ = ["TENANT_KEY", "build_trusted_context", "tenant_of"]


def build_trusted_context(tenant_id: str, domain_ids: Mapping[str, str]) -> TrustedContext:
    if type(tenant_id) is not str or not _TENANT_ID.fullmatch(tenant_id):
        raise ValueError("invalid tenant")
    if TENANT_KEY in domain_ids:
        raise ValueError("reserved trusted key")  # a capability cannot name the tenant
    return TrustedContext({TENANT_KEY: tenant_id, **dict(domain_ids)})


def tenant_of(trusted: TrustedContext) -> str | None:
    return trusted.get(TENANT_KEY)
