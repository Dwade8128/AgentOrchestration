"""Agent Runtime — Manages agent process lifecycle and plugin validation."""

import logging
import os
import signal
import subprocess
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class RuntimeState(Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    CRASHED = "crashed"


# ── #1378: Plugin manifest validation ──────────────────────

class PluginManifestError(ValueError):
    """Raised when a plugin manifest fails validation."""


def validate_plugin_manifest(manifest: Dict[str, Any]) -> List[str]:
    """Validate a plugin manifest dict before loading hooks.

    Returns a list of validation issues.  An empty list means the
    manifest is valid and safe to load.

    Required fields: ``name`` (str), ``hooks`` (list of str).
    Each hook name must be one of the known hook events:
    ``pre_execute``, ``post_execute``, ``on_error``, ``on_complete``.
    """
    issues: List[str] = []

    if not isinstance(manifest, dict):
        return ["manifest must be a dict"]

    # Required: name
    name = manifest.get("name")
    if not name or not isinstance(name, str):
        issues.append("manifest.name is required and must be a non-empty string")

    # Required: hooks
    hooks = manifest.get("hooks", [])
    if not isinstance(hooks, list):
        issues.append("manifest.hooks must be a list")
        return issues  # can't validate further

    if not hooks:
        issues.append("manifest.hooks must contain at least one hook name")

    _KNOWN_HOOKS = frozenset({
        "pre_execute",
        "post_execute",
        "on_error",
        "on_complete",
    })
    for i, hook_name in enumerate(hooks):
        if not isinstance(hook_name, str):
            issues.append(f"manifest.hooks[{i}] must be a string, got {type(hook_name)}")
        elif hook_name not in _KNOWN_HOOKS:
            issues.append(
                f"manifest.hooks[{i}] unknown hook '{hook_name}' "
                f"(valid: {', '.join(sorted(_KNOWN_HOOKS))})"
            )

    # Optional: version
    version = manifest.get("version")
    if version is not None and not isinstance(version, str):
        issues.append("manifest.version must be a string if provided")

    return issues


def require_valid_manifest(manifest: Dict[str, Any]) -> None:
    """Like ``validate_plugin_manifest()`` but raises ``PluginManifestError``
    on the first issue instead of collecting all issues."""
    issues = validate_plugin_manifest(manifest)
    if issues:
        raise PluginManifestError(issues[0])


class AgentRuntime:
    def __init__(self):
        self._processes: Dict[str, subprocess.Popen] = {}
        self._states: Dict[str, RuntimeState] = {}

    def start(
        self, agent_id: str, command: list, env: Optional[Dict] = None
    ) -> bool:
        if agent_id in self._processes and self._processes[agent_id].poll() is None:
            logger.warning("Agent %s is already running", agent_id)
            return False

        self._states[agent_id] = RuntimeState.STARTING
        process_env = os.environ.copy()
        if env:
            process_env.update(env)
        process_env["AO_AGENT_ID"] = agent_id

        try:
            proc = subprocess.Popen(
                command,
                env=process_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._processes[agent_id] = proc
            self._states[agent_id] = RuntimeState.RUNNING
            logger.info("Agent %s started (PID: %s)", agent_id, proc.pid)
            return True
        except Exception as e:
            self._states[agent_id] = RuntimeState.CRASHED
            logger.error("Failed to start agent %s: %s", agent_id, e)
            return False

    def stop(self, agent_id: str, timeout: int = 10) -> bool:
        proc = self._processes.get(agent_id)
        if not proc or proc.poll() is not None:
            return False

        self._states[agent_id] = RuntimeState.STOPPING
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

        self._states[agent_id] = RuntimeState.STOPPED
        logger.info("Agent %s stopped", agent_id)
        return True

    def get_state(self, agent_id: str) -> RuntimeState:
        proc = self._processes.get(agent_id)
        if proc and proc.poll() is not None:
            self._states[agent_id] = RuntimeState.CRASHED
        return self._states.get(agent_id, RuntimeState.STOPPED)

    def is_running(self, agent_id: str) -> bool:
        proc = self._processes.get(agent_id)
        return proc is not None and proc.poll() is None
