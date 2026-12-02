"""Object-graph walker for HX-1-MT T6: which *mutable* objects are reachable from a profile."""

from __future__ import annotations

import types
from collections.abc import Mapping, Set

_ATOMS = (str, bytes, int, float, bool, complex, type(None), type, types.ModuleType,
          types.BuiltinFunctionType)


def mutable_ids(root) -> dict[int, object]:
    found: dict[int, object] = {}
    seen: set[int] = set()
    stack = [root]
    while stack:
        obj = stack.pop()
        if isinstance(obj, _ATOMS) or id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, types.FunctionType):  # code is shared; closures/defaults are state
            stack.extend(c.cell_contents for c in (obj.__closure__ or ()))
            stack.extend(obj.__defaults__ or ())
            stack.extend((obj.__kwdefaults__ or {}).values())
            continue
        if isinstance(obj, types.MappingProxyType):
            stack.extend(list(obj.keys()) + list(obj.values()))
            continue
        if isinstance(obj, (tuple, frozenset)):
            stack.extend(obj)
            continue
        if isinstance(obj, (types.MethodType,)):
            stack.append(obj.__self__)
            continue
        if isinstance(obj, (list, dict, set, bytearray)):
            found[id(obj)] = obj
            if isinstance(obj, dict):
                stack.extend(list(obj.keys()) + list(obj.values()))
            elif not isinstance(obj, bytearray):
                stack.extend(obj)
            continue
        params = getattr(type(obj), "__dataclass_params__", None)
        frozen = bool(params and params.frozen)
        state = getattr(obj, "__dict__", None)
        slots = [getattr(obj, s) for s in getattr(type(obj), "__slots__", ()) if hasattr(obj, s)]
        if state is not None and not frozen:
            found[id(obj)] = obj
        if state:
            stack.extend(state.values())
        stack.extend(slots)
        if isinstance(obj, (Mapping, Set)) and state is None:
            stack.extend(list(obj))
    return found
