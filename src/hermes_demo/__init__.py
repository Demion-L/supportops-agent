"""Composition root (Demo Mode): runtime assembly: REAL capability factories and tenant stores, a deterministic FAKE model.

Lives outside ``hermes_service`` on purpose: the service layer knows no capability or domain
(``tests/service/test_app_skeleton.py``). Everything in this package is for reproducible demonstrations and tests. It never creates a network
client and never reads credentials (Demo Mode, ``llm_mode``). Business data is in-memory (D4): it is
seeded when the process starts and disappears when it exits.
"""
