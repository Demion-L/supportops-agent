"""Deprecated import path, kept only for the Evaluation Framework (migration owner: Claude 3).

Alias of ``hermes_capabilities.supportops.tools`` (same module object). Remove after migration.
"""

import sys

from hermes_capabilities.supportops import tools as _impl

sys.modules[__name__] = _impl
