"""``ToolSpec``: everything the core knows about one capability tool (immutable)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from pydantic import BaseModel


@dataclass(frozen=True)
class ToolSpec:
    """Immutable description of a tool contributed by a capability.

    ``trusted_params`` maps a handler keyword argument to a key of the run's ``TrustedContext``.
    The executor injects those values after the model arguments are dumped, so neither the
    model nor the arguments schema can override them. A missing trusted key is passed as
    ``None`` (the handler must fail closed on it).
    """

    name: str
    description: str
    arguments_model: type[BaseModel]
    handler: Callable[..., object]
    has_side_effects: bool = False
    requires_approval: bool = False
    trusted_params: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "trusted_params", MappingProxyType(dict(self.trusted_params)))

    def to_llm_schema(self) -> dict[str, object]:
        """Provider-neutral JSON-schema function spec (OpenAI Responses shape)."""

        parameters = self.arguments_model.model_json_schema()
        parameters.pop("title", None)
        for prop in parameters.get("properties", {}).values():
            prop.pop("title", None)

        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": parameters,
        }
