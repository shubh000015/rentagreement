"""Per-state legal configuration loaded from `legal/states/*.yaml`."""

from rentagreement.states.registry import StateRegistry, get_registry
from rentagreement.states.schema import StateConfig

__all__ = ["StateConfig", "StateRegistry", "get_registry"]
