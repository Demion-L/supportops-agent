"""Deprecated import path, kept only for the Evaluation Framework (migration owner: Claude 3).

Alias of ``hermes_capabilities.supportops.authorization`` (same module object). Remove after migration.
"""

import sys

from hermes_capabilities.supportops import authorization as _impl

sys.modules[__name__] = _impl
