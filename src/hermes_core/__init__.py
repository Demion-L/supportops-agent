"""HERMES execution core: domain-neutral orchestration.

The orchestrator owns execution, capabilities own domain behavior, policies own permissions.
This package must not import any domain package (enforced by ``tests/test_core_independence.py``).
"""
