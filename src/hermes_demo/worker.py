"""``python -m hermes_demo.worker``: the Phase 03 execution bridge in Demo Mode.

Real capability factories and tenant stores, a deterministic fake model. Options, exit codes and stop
semantics are documented in ``hermes_service.worker`` and ``docs/hermes/phase03/OPERATIONS-C2-EXECUTION-BRIDGE.md``.
"""

from __future__ import annotations

import sys

from hermes_demo.assembly import build_composer
from hermes_demo.llm import DemoClient
from hermes_service import worker


def main(argv=None, env=None) -> int:
    return worker.main(build_composer, DemoClient(), argv, env)


if __name__ == "__main__":
    sys.exit(main())
