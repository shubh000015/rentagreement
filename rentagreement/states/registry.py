"""Loads and validates every state YAML file at start-up."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

from rentagreement.errors import ConfigurationError
from rentagreement.states.schema import StateConfig

log = logging.getLogger(__name__)


class StateRegistry:
    """Loads `legal/states/<CODE>.yaml`. Adding a state = adding one validated YAML file."""

    def __init__(self, states_dir: Path) -> None:
        self._states: dict[str, StateConfig] = {}
        for path in sorted(states_dir.glob("*.yaml")):
            with path.open(encoding="utf-8") as fh:
                raw = yaml.safe_load(fh)
            try:
                cfg = StateConfig.model_validate(raw)
            except Exception as exc:
                raise ConfigurationError(f"Invalid state config {path.name}: {exc}") from exc
            if cfg.code != path.stem.upper():
                raise ConfigurationError(f"{path.name} declares code {cfg.code}")
            self._states[cfg.code] = cfg
        log.info("loaded state configs", extra={"states": sorted(self._states)})

    def get(self, code: str) -> StateConfig:
        try:
            return self._states[code.upper()]
        except KeyError:
            raise ConfigurationError(
                f"State '{code}' is not supported. Available: {', '.join(self.codes())}"
            ) from None

    def codes(self) -> list[str]:
        return sorted(self._states)

    def all(self) -> list[StateConfig]:
        return [self._states[c] for c in self.codes()]


@lru_cache
def get_registry(states_dir: Path) -> StateRegistry:
    return StateRegistry(states_dir)
