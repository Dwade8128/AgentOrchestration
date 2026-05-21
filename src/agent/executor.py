"""Agent Executor — Handles task execution within agent sandboxes."""

import asyncio
import logging
import time
from typing import Any, Callable, Dict, Optional
from uuid import uuid4

logger = logging.getLogger(__name__)


class AgentExecutor:
    """Manages concurrent task execution with cancellation support.

    Each execution produces a stored result — even when cancelled —
    so polling clients never wait forever.
    """

    def __init__(self, max_concurrent: int = 5):
        self.max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._active_tasks: Dict[str, asyncio.Task] = {}
        self._results: Dict[str, Any] = {}

    async def execute(
        self, agent_id: str, task: Dict[str, Any], handler: Callable
    ) -> str:
        execution_id = str(uuid4())
        async with self._semaphore:
            task_obj = asyncio.create_task(
                self._run_execution(execution_id, agent_id, task, handler)
            )
            self._active_tasks[execution_id] = task_obj
            try:
                result = await task_obj
                self._results[execution_id] = result
            except asyncio.CancelledError:
                # ── #185: Store cancellation result so polling
                #          clients receive a terminal outcome ──
                self._results[execution_id] = {
                    "execution_id": execution_id,
                    "agent_id": agent_id,
                    "task_id": task.get("id"),
                    "status": "cancelled",
                    "timestamp": time.time(),
                }
                logger.info(
                    "executor.cancelled execution_id=%s agent_id=%s",
                    execution_id,
                    agent_id,
                )
            except Exception as e:
                self._results[execution_id] = {"error": str(e)}
                logger.error(
                    "executor.failed execution_id=%s error=%s", execution_id, e
                )
            finally:
                self._active_tasks.pop(execution_id, None)
        return execution_id

    async def _run_execution(
        self, exec_id: str, agent_id: str, task: Dict, handler: Callable
    ) -> Any:
        start = time.time()
        result = await handler(agent_id, task)
        duration = time.time() - start
        return {
            "execution_id": exec_id,
            "agent_id": agent_id,
            "task_id": task.get("id"),
            "status": "completed",
            "result": result,
            "duration": duration,
            "timestamp": time.time(),
        }

    def get_result(self, execution_id: str) -> Optional[Any]:
        return self._results.get(execution_id)

    def cancel(self, execution_id: str) -> bool:
        task = self._active_tasks.get(execution_id)
        if task and not task.done():
            task.cancel()
            return True
        return False

    @property
    def active_count(self) -> int:
        """Number of currently-executing tasks (for capacity introspection)."""
        return len(self._active_tasks)

    async def shutdown(self) -> None:
        for task in self._active_tasks.values():
            task.cancel()
        if self._active_tasks:
            await asyncio.gather(
                *self._active_tasks.values(), return_exceptions=True
            )
