"""Tests for AgentRuntime plugin validation — covers #1378."""

import pytest

from src.agent.runtime import (
    validate_plugin_manifest,
    require_valid_manifest,
    PluginManifestError,
    AgentRuntime,
    RuntimeState,
)


class TestPluginManifestValidation:
    """#1378: Plugin manifests must be validated before loading hooks."""

    def test_valid_manifest_passes(self):
        manifest = {
            "name": "my-plugin",
            "hooks": ["pre_execute", "on_error"],
        }
        issues = validate_plugin_manifest(manifest)
        assert issues == [], f"Expected no issues, got {issues}"

    def test_valid_manifest_with_version(self):
        manifest = {
            "name": "my-plugin",
            "version": "1.0.0",
            "hooks": ["on_complete"],
        }
        assert validate_plugin_manifest(manifest) == []

    def test_missing_name(self):
        issues = validate_plugin_manifest({"hooks": ["pre_execute"]})
        assert any("name" in i for i in issues)

    def test_empty_name(self):
        issues = validate_plugin_manifest({"name": "", "hooks": ["pre_execute"]})
        assert any("non-empty" in i for i in issues)

    def test_missing_hooks(self):
        issues = validate_plugin_manifest({"name": "p"})
        assert any("at least one hook" in i for i in issues)

    def test_empty_hooks_list(self):
        issues = validate_plugin_manifest({"name": "p", "hooks": []})
        assert any("at least one hook" in i for i in issues)

    def test_unknown_hook_name(self):
        issues = validate_plugin_manifest({
            "name": "p",
            "hooks": ["pre_execute", "bad_hook_name"],
        })
        assert any("unknown hook" in i for i in issues)

    def test_non_string_hook(self):
        issues = validate_plugin_manifest({
            "name": "p",
            "hooks": [42],
        })
        assert any("must be a string" in i for i in issues)

    def test_non_dict_manifest(self):
        issues = validate_plugin_manifest("not a dict")
        assert issues == ["manifest must be a dict"]

    def test_require_valid_manifest_raises(self):
        with pytest.raises(PluginManifestError):
            require_valid_manifest({"hooks": ["pre_execute"]})

    def test_require_valid_manifest_passes(self):
        # Should not raise
        require_valid_manifest({"name": "ok", "hooks": ["post_execute"]})


class TestAgentRuntime:
    def test_initial_state(self):
        rt = AgentRuntime()
        assert rt.get_state("any") == RuntimeState.STOPPED

    def test_is_running_false_for_unknown(self):
        rt = AgentRuntime()
        assert rt.is_running("nonexistent") is False
