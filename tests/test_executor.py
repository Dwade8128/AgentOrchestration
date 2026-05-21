"""Regression tests for AgentExecutor — covers #185 (cancellation result storage)."""

import asyncio

import pytest

from src.agent.executor import AgentExecutor


class TestAgentExecutor:
    def setup_method(self):
        self.executor = AgentExecutor(max_concurrent=2)

    @pytest.mark.asyncio
    async def test_execute_stores_result(self):
        async def handler(agent_id, task):
            return f"done-{task['id']}"

        exec_id = await self.executor.execute(
            "agent-1", {"id": "task-1"}, handler
        )
        result = self.executor.get_result(exec_id)
        assert result is not None
        assert result["status"] == "completed"

    @pytest.mark.asyncio
    async def test_execute_stores_error_result(self):
        async def handler(agent_id, task):
            raise ValueError("boom")

        exec_id = await self.executor.execute(
            "agent-1", {"id": "task-1"}, handler
        )
        result = self.executor.get_result(exec_id)
        assert result is not None
        assert "error" in result

    @pytest.mark.asyncio
    async def test_cancellation_stores_result(self):
        """#185: Cancelled execution MUST store a terminal result.

        execute() blocks until the task finishes, so we run it concurrently
        and cancel from the outside. The CancelledError must leave a stored
        result so polling clients never wait forever.
        """
        started = asyncio.Event()

        async def handler(agent_id, task):
            started.set()
            await asyncio.sleep(30)  # long sleep, will be cancelled
            return "never"

        # Run execute() as a background task so we can cancel it
        execute_task = asyncio.create_task(
            self.executor.execute("agent-1", {"id": "task-1"}, handler)
        )

        # Wait for the handler to start
        await started.wait()
        await asyncio.sleep(0.02)

        # Cancel via the executor's internal tracking
        exec_ids = list(self.executor._active_tasks.keys())
        assert len(exec_ids) == 1, "Should have one active task"
        exec_id = exec_ids[0]

        self.executor.cancel(exec_id)

        # Wait for execute() to finish (should happen quickly after cancel)
        returned_id = await execute_task
        assert returned_id == exec_id

        # ── Key assertion: result MUST be stored even after cancel ──
        result = self.executor.get_result(exec_id)
        assert result is not None, (
            "Cancelled execution MUST store a result"
        )
        assert result.get("status") == "cancelled", (
            f"Expected status='cancelled', got {result.get('status')}"
        )

    @pytest.mark.asyncio
    async def test_cancelled_task_removed_from_active(self):
        """After cancellation the task is removed from _active_tasks."""
        async def handler(agent_id, task):
            await asyncio.sleep(30)
            return "done"

        execute_task = asyncio.create_task(
            self.executor.execute("agent-1", {"id": "task-1"}, handler)
        )
        await asyncio.sleep(0.02)

        exec_ids = list(self.executor._active_tasks.keys())
        assert len(exec_ids) == 1
        exec_id = exec_ids[0]

        self.executor.cancel(exec_id)
        await execute_task

        assert exec_id not in self.executor._active_tasks

    @pytest.mark.asyncio
    async def test_cancel_nonexistent(self):
        assert self.executor.cancel("nonexistent") is False
