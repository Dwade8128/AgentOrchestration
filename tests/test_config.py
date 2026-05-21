"""Config tests — covers #1182 (atomic reload), #1036 (boolean coercion),
and #1402 (scoped AO_CONFIG_ prefix)."""

import os
import json

import pytest

from src.common.config import Config, _coerce_value


# ══════════════════════════════════════════════════════════
#  Existing tests — preserved
# ══════════════════════════════════════════════════════════

class TestConfig:
    def test_load_config(self, tmp_path):
        config_file = tmp_path / "config.json"
        config_file.write_text('{"app": {"name": "test", "port": 8080}}')
        config = Config(str(config_file))
        assert config.get("app.name") == "test"
        assert config.get("app.port") == 8080

    def test_default_value(self):
        config = Config()
        assert config.get("nonexistent.key", "default") == "default"

    def test_set_value(self):
        config = Config()
        config.set("database.host", "localhost")
        assert config.get("database.host") == "localhost"

    def test_nested_set(self):
        config = Config()
        config.set("a.b.c.d", "value")
        assert config.get("a.b.c.d") == "value"

    def test_to_dict(self):
        config = Config()
        config.set("key1", "value1")
        config.set("key2", "value2")
        data = config.to_dict()
        assert data["key1"] == "value1"
        assert data["key2"] == "value2"


# ══════════════════════════════════════════════════════════
#  Value coercion — #1036
# ══════════════════════════════════════════════════════════

class TestValueCoercion:
    """#1036: Boolean-looking env values must become real booleans."""

    def test_true_variants(self):
        for v in ("true", "True", "TRUE", "1", "yes", "YES", "on", "ON"):
            assert _coerce_value(v) is True, f"{v!r} should coerce to True"

    def test_false_variants(self):
        for v in ("false", "False", "FALSE", "0", "no", "NO", "off", "OFF", ""):
            assert _coerce_value(v) is False, f"{v!r} should coerce to False"

    def test_integer(self):
        assert _coerce_value("42") == 42
        assert _coerce_value("-7") == -7

    def test_float(self):
        assert _coerce_value("3.14") == 3.14

    def test_string_passthrough(self):
        assert _coerce_value("hello") == "hello"

    def test_env_override_boolean_coerced(self, monkeypatch):
        """AO_CONFIG_FEATURE_ENABLED=false → bool False, not str 'false'."""
        monkeypatch.setenv("AO_CONFIG_FEATURE_ENABLED", "false")
        config = Config()
        # _ → . transformation: FEATURE_ENABLED → feature.enabled
        val = config.get("feature.enabled")
        assert val is False, (
            f"Expected bool False, got {type(val).__name__} {val!r}"
        )

    def test_env_override_true_becomes_bool(self, monkeypatch):
        monkeypatch.setenv("AO_CONFIG_FLAG", "true")
        config = Config()
        assert config.get("flag") is True


# ══════════════════════════════════════════════════════════
#  Scoped prefix — #1402
# ══════════════════════════════════════════════════════════

class TestScopedPrefix:
    """#1402: Only AO_CONFIG_* variables are config overrides.
    Bare AO_* runtime variables must NOT leak into config."""

    def test_ao_config_prefixed_is_imported(self, monkeypatch):
        monkeypatch.setenv("AO_CONFIG_APP_NAME", "my-app")
        config = Config()
        # _ → . transformation: APP_NAME → app.name
        assert config.get("app.name") == "my-app"

    def test_bare_ao_ignored(self, monkeypatch):
        """AO_AGENT_ID is a runtime variable, not a config override."""
        monkeypatch.setenv("AO_AGENT_ID", "agent-42")
        monkeypatch.setenv("AO_CONFIG_KEY", "safe")
        config = Config()
        assert config.get("agent_id") is None, (
            "Bare AO_AGENT_ID must NOT leak into config"
        )
        assert config.get("key") == "safe"

    def test_only_ao_config_in_to_dict(self, monkeypatch):
        monkeypatch.setenv("AO_RUNTIME_SECRET", "leak-me")
        monkeypatch.setenv("AO_CONFIG_PUBLIC", "visible")
        config = Config()
        data = config.to_dict()
        assert "runtime_secret" not in data or data.get("runtime_secret") is None
        assert data.get("public") == "visible"


# ══════════════════════════════════════════════════════════
#  Atomic reload — #1182
# ══════════════════════════════════════════════════════════

class TestAtomicReload:
    """#1182: Reload must swap internal data only after full validation.
    A malformed file must not corrupt existing config."""

    def test_valid_reload_updates_data(self, tmp_path):
        f1 = tmp_path / "c1.json"
        f2 = tmp_path / "c2.json"
        f1.write_text('{"version": 1}')
        f2.write_text('{"version": 2}')

        config = Config(str(f1))
        assert config.get("version") == 1

        config.load(str(f2))
        assert config.get("version") == 2

    def test_malformed_reload_preserves_existing(self, tmp_path):
        f1 = tmp_path / "good.json"
        f2 = tmp_path / "bad.json"
        f1.write_text('{"version": 1, "db": {"host": "localhost"}}')
        f2.write_text('{broken json!!!')  # malformed

        config = Config(str(f1))
        assert config.get("version") == 1
        assert config.get("db.host") == "localhost"

        with pytest.raises(json.JSONDecodeError):
            config.load(str(f2))

        # ── Existing config MUST be intact ──
        assert config.get("version") == 1, (
            "Malformed reload must not corrupt existing config"
        )
        assert config.get("db.host") == "localhost"

    def test_non_dict_root_rejected(self, tmp_path):
        f = tmp_path / "arr.json"
        f.write_text('[1, 2, 3]')

        config = Config()
        config.set("existing", True)

        with pytest.raises(TypeError, match="dict"):
            config.load(str(f))

        assert config.get("existing") is True
