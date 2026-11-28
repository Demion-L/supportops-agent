"""Deprecated import path, kept only for the Evaluation Framework (migration owner: Claude 3).

Alias of ``hermes_capabilities.supportops.agent`` (same module object, so patching works).
Remove once ``evaluation/**`` and ``tests/evaluation/**`` import the new path.
"""

import sys

from hermes_capabilities.supportops import agent as _impl

sys.modules[__name__] = _impl
