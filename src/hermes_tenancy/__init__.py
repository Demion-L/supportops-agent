"""HERMES tenancy layer (E2-Phase 03, contracts ``hermes-tenancy-contracts-v1``).

Sits between the service (``hermes_service``) and the tenant-neutral execution core
(``hermes_core``). Dependency direction: ``hermes_service -> hermes_tenancy -> hermes_core``;
capabilities never import this package (they only satisfy its structural protocols).
``hermes_core`` knows nothing about tenants: ``tenant_id`` is just a trusted key to it.
See ``docs/hermes/phase03/ADR-001-tenancy-contracts.md``.
"""
