"""Deterministic fingerprint of a ``ResolvedProfile`` (HX-1-MT T1).

sha256 over: agent_id, tool names + argument schemas + flags + trusted_params, allowed_tools,
pre-step names, model, max_steps, trusted keys, merged and per-capability trace vocabularies.
Handlers are code and are not part of the fingerprint. The fingerprint carries no secrets.
"""

from __future__ import annotations

import hashlib
import json

from hermes_core.registry import ResolvedProfile

__all__ = ["profile_fingerprint"]


def _vocab(vocabulary) -> dict[str, list[str]]:
    return {k: sorted(v) for k, v in sorted(vocabulary.items())}


def profile_fingerprint(resolved: ResolvedProfile) -> str:
    document = {
        "agent_id": resolved.agent_id,
        "tools": {
            name: {
                "schema": spec.to_llm_schema(),
                "side_effects": spec.has_side_effects,
                "approval": spec.requires_approval,
                "trusted_params": dict(sorted(spec.trusted_params.items())),
            }
            for name, spec in sorted(resolved.tools.items())
        },
        "allowed_tools": sorted(resolved.context.allowed_tools) if resolved.context else None,
        "pre_steps": [(s.step.name, s.capability_id) for s in resolved.pre_steps],
        "composer": resolved.composer_capability_id,
        "model": resolved.model,
        "max_steps": resolved.max_steps,
        "trusted_keys": sorted(resolved.trusted_keys),
        "vocabulary": _vocab(resolved.trace_vocabulary),
        "vocabulary_by_capability": {
            c: _vocab(v) for c, v in sorted(resolved.trace_vocabulary_by_capability.items())
        },
    }
    blob = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()
