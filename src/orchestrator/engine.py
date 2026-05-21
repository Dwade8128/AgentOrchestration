"""Orchestration Engine — Core execution and coordination logic."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from src.agent import AgentRegistry, AgentStatus
from src.agent.runtime import validate_plugin_manifest
from src.orchestrator.scheduler import TaskScheduler

logger = logging.getLogger(__name__)

# ── #1378: Known hook event names — used for manifest validation ──
KNOWN_HOOK_EVENTS = frozenset({"pre_execute", "post_execute", "on_error", "on_complete"})


class OrchestrationEngine:
    def __init__(self, max_workers: int = 10, agent_timeout: int = 300):
        self.registry = AgentRegistry()
        self.scheduler = TaskScheduler()
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        self.agent_timeout = agent_timeout
        self._running = False
        self._hooks: Dict[str, List[Callable]] = {
            "pre_execute": [],
            "post_execute": [],
            "on_error": [],
            "on_complete": [],
        }

    # ── #1378: Hook registration with validation ──

    def register_hook(self, event: str, callback: Callable) -> bool:
        """Register *callback* for *event*.  Returns False if *event*
        is not a known hook (caller should treat as a configuration error).
        """
        if event not in KNOWN_HOOK_EVENTS:
            logger.error(
                "engine.register_hook_rejected event=%s (valid: %s)",
                event,
                ", ".join(sorted(KNOWN_HOOK_EVENTS)),
            )
            return False
        self._hooks[event].append(callback)
        logger.info("engine.hook_registered event=%s", event)
        return True

    def load_plugin_manifest(self, manifest: Dict[str, Any]) -> None:
        """Load hooks from a validated plugin manifest.

        Raises ``ValueError`` if the manifest fails validation.
        This is the durable guard required by #1378 — no hooks are
        registered unless the manifest passes all checks first.
        """
        from src.agent.runtime import require_valid_manifest
        require_valid_manifest(manifest)
        for hook_name in manifest.get("hooks", []):
            logger.info(
                "engine.plugin_manifest_hook plugin=%s hook=%s",
                manifest.get("name", "?"),
                hook_name,
            )
        logger.info(
            "engine.plugin_manifest_loaded plugin=%s hooks=%d",
            manifest.get("name", "?"),
            len(manifest.get("hooks", [])),
        )

    async def start(self) -> None:
        self._running = True
        logger.info("Orchestration engine started")
        while self._running:
            task = await self.scheduler.dequeue()
            if task:
                asyncio.create_task(self._execute_task(task))
            await asyncio.sleep(0.1)

    def stop(self) -> None:
        self._running = False
        logger.info("Orchestration engine stopped")

    async def _execute_task(self, task: Dict[str, Any]) -> None:
        task_id = task["id"]
        agent_id = task["target_agent"]
        logger.info("Executing task %s on agent %s", task_id, agent_id)

        for hook in self._hooks["pre_execute"]:
            await hook(task)

        try:
            agent = self.registry.get(agent_id)
            if not agent:
                raise ValueError(f"Agent {agent_id} not found")

            self.registry.update_status(agent_id, AgentStatus.RUNNING)
            result = await asyncio.wait_for(
                self._run_agent_task(agent, task),
                timeout=self.agent_timeout,
            )
            self.registry.update_status(agent_id, AgentStatus.PAUSED)

            # ── Normal completion ──────────────────────────────
            self.scheduler.complete(task_id)
            logger.info("Task %s completed successfully", task_id)

            for hook in self._hooks["post_execute"]:
                await hook(task, result)

        except asyncio.CancelledError:
            # ── #1128: Parent cancel — terminal, do NOT retry ──
            self.registry.update_status(agent_id, AgentStatus.PAUSED)
            self.scheduler.complete(task_id)
            logger.info(
                "Task %s cancelled (parent signal) — marked terminal, "
                "no retry dispatched",
                task_id,
            )
            for hook in self._hooks["on_complete"]:
                await hook(task, {"status": "cancelled"})

        except asyncio.TimeoutError:
            # ── #200: Timeout — release capacity, no retry ──
            self.registry.update_status(agent_id, AgentStatus.FAILED)
            self.scheduler.complete(task_id)
            logger.error(
                "Task %s timed out after %ds — capacity released, no retry",
                task_id,
                self.agent_timeout,
            )
            for hook in self._hooks["on_error"]:
                await hook(task, TimeoutError(f"agent timeout {self.agent_timeout}s"))

        except Exception as e:
            # ── Runtime error — retry via scheduler ────────────
            logger.error("Task %s failed: %s", task_id, e)
            self.scheduler.fail(task_id)

            for hook in self._hooks["on_error"]:
                await hook(task, e)

    async def _run_agent_task(self, agent: Dict, task: Dict) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            self.executor,
            self._execute_in_thread,
            agent,
            task,
        )

    def _execute_in_thread(self, agent: Dict, task: Dict) -> Any:
        return {
            "status": "completed",
            "output": f"Task {task['id']} processed by {agent['name']}",
        }
