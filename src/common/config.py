"""Configuration management module."""

import json
import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# ── #1402: Only AO_CONFIG_* variables are config overrides ──
# Bare AO_* variables (e.g. AO_AGENT_ID) are reserved for runtime
# and must NOT leak into config snapshots.
_CONFIG_ENV_PREFIX = "AO_CONFIG_"

# ── #1036: Boolean-like env values that should be coerced ──
_TRUTHY = frozenset({"true", "1", "yes", "on"})
_FALSY = frozenset({"false", "0", "no", "off", ""})


def _coerce_value(raw: str) -> Any:
    """Parse a raw env-var string into the most appropriate Python type.

    Heuristic:
      - bool:   true/false/1/0/yes/no/on/off  (case-insensitive)
      - int:    decimal digits, possibly signed
      - float:  decimal digits with a single dot
      - str:    everything else (preserves original case)
    """
    lower = raw.lower().strip()
    if lower in _TRUTHY:
        return True
    if lower in _FALSY:
        return False

    # Integer
    if lower.lstrip("-").isdigit():
        return int(raw)

    # Float
    try:
        return float(raw)
    except ValueError:
        pass

    return raw


class Config:
    def __init__(self, config_path: Optional[str] = None):
        self._data: Dict[str, Any] = {}
        if config_path:
            self.load(config_path)
        self._load_env_overrides()

    # ── #1182: atomic reload — validate into locals before swap ──

    def load(self, path: str) -> None:
        """Load and parse *path*, then atomically swap internal state.

        If parsing or validation fails the existing ``_data`` dict is
        *not* modified — callers never see a broken partial state.
        """
        with open(path) as f:
            raw = f.read()

        # Parse + validate into a temporary dict
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise TypeError(f"Config root must be a dict, got {type(parsed)}")

        # ── Atomic swap only after full validation ──
        self._data = parsed
        logger.info("config.reloaded path=%s keys=%d", path, len(parsed))

    # ── #1402 + #1036: scoped prefix + boolean coercion ──

    def _load_env_overrides(self) -> None:
        """Apply ``AO_CONFIG_*`` environment overrides with type coercion.

        Only variables matching the ``AO_CONFIG_`` prefix are imported.
        Bare ``AO_*`` variables (e.g. ``AO_AGENT_ID``) are reserved for
        runtime use and are deliberately ignored.
        """
        for key, value in os.environ.items():
            if not key.startswith(_CONFIG_ENV_PREFIX):
                continue

            config_key = key[len(_CONFIG_ENV_PREFIX):].lower().replace("_", ".")
            coerced = _coerce_value(value)
            self._set_nested(config_key, coerced)
            logger.debug(
                "config.env_override key=%s raw=%r coerced=%r",
                key,
                value,
                coerced,
            )

    def _set_nested(self, key: str, value: Any) -> None:
        parts = key.split(".")
        current = self._data
        for part in parts[:-1]:
            if part not in current:
                current[part] = {}
            current = current[part]
        current[parts[-1]] = value

    def get(self, key: str, default: Any = None) -> Any:
        parts = key.split(".")
        current = self._data
        for part in parts:
            if isinstance(current, dict):
                current = current.get(part)
                if current is None:
                    return default
            else:
                return default
        return current

    def set(self, key: str, value: Any) -> None:
        self._set_nested(key, value)

    def to_dict(self) -> Dict:
        return self._data
