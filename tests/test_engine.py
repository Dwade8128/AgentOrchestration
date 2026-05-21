"""Regression tests for OrchestrationEngine — covers #1128 (parent cancel,
no child retry) and #200 (capacity release on rollback/timeout)."""

import asyncio
import pytest

from src.agent.registry import AgentStatus
from src.orchestrator.engine import OrchestrationEngine


class TestEngineCancelPropagation:
    """#1128: Avoid child retry after parent cancel."""

    def setup_method(self):
        self.engine = OrchestrationEngine()

    @pytest.mark.asyncio
    async def test_cancelled_task_does_not_retry(self):
        """When the engine cancels a task (CancelledError), it MUST
        complete it (terminal) rather than fail it (retry)."""
        agent_id = self.engine.registry.register("agent-1", "worker")
        self.engine.registry.update_status(agent_id, AgentStatus.PAUSED)

        async def raise_cancelled(*args, **kwargs):
            raise asyncio.CancelledError()

        original = self.engine._run_agent_task
        self.engine._run_agent_task = raise_cancelled

        task_id = self.engine.scheduler.enqueue(
            {"target_agent": agent_id, "type": "work"}
        )
        task = await self.engine.scheduler.dequeue()
        assert task is not None

        await self.engine._execute_task(task)

        # Task should be terminal (not in-flight, not re-enqueued)
        assert task_id not in self.engine.scheduler._in_flight
        assert len(self.engine.scheduler._queues.get("default", [])) == 0

        self.engine._run_agent_task = original

    @pytest.mark.asyncio
    async def test_normal_failure_still_retries(self):
        """A non-cancellation Exception should still trigger retry."""
        agent_id = self.engine.registry.register("agent-1", "worker")
        self.engine.registry.update_status(agent_id, AgentStatus.PAUSED)

        async def raise_error(*args, **kwargs):
            raise ValueError("simulated failure")

        original = self.engine._run_agent_task
        self.engine._run_agent_task = raise_error

        task_id = self.engine.scheduler.enqueue(
            {"target_agent": agent_id, "type": "work"}
        )
        task = await self.engine.scheduler.dequeue()
        await self.engine._execute_task(task)

        assert len(self.engine.scheduler._queues.get("default", [])) == 1
        assert task_id not in self.engine.scheduler._in_flight

        self.engine._run_agent_task = original


class TestEngineTimeoutCapacity:
    """#200: Release capacity on timeout / rollback."""

    def setup_method(self):
        self.engine = OrchestrationEngine(agent_timeout=1)

    @pytest.mark.asyncio
    async def test_timeout_releases_capacity(self):
        agent_id = self.engine.registry.register("agent-1", "worker")
        self.engine.registry.update_status(agent_id, AgentStatus.PAUSED)

        async def slow_handler(agent, task):
            await asyncio.sleep(10)
            return "done"

        original = self.engine._run_agent_task
        self.engine._run_agent_task = slow_handler
        self.engine.agent_timeout = 0.01

        task_id = self.engine.scheduler.enqueue(
            {"target_agent": agent_id, "type": "work"}
        )
        task = await self.engine.scheduler.dequeue()
        await self.engine._execute_task(task)

        assert task_id not in self.engine.scheduler._in_flight
        assert len(self.engine.scheduler._queues.get("default", [])) == 0

        self.engine._run_agent_task = original


class TestEngineNormalFlow:
    """Baseline: normal execution should still work."""

    def setup_method(self):
        self.engine = OrchestrationEngine()

    @pytest.mark.asyncio
    async def test_successful_execution_completes(self):
        agent_id = self.engine.registry.register("agent-1", "worker")
        self.engine.registry.update_status(agent_id, AgentStatus.PAUSED)

        task_id = self.engine.scheduler.enqueue(
            {"target_agent": agent_id, "type": "work"}
        )
        task = await self.engine.scheduler.dequeue()
        await self.engine._execute_task(task)

        assert task_id not in self.engine.scheduler._in_flight
        assert len(self.engine.scheduler._queues.get("default", [])) == 0

    @pytest.mark.asyncio
    async def test_missing_agent_retries(self):
        task_id = self.engine.scheduler.enqueue(
            {"target_agent": "nonexistent", "type": "work"}
        )
        task = await self.engine.scheduler.dequeue()
        await self.engine._execute_task(task)

        assert len(self.engine.scheduler._queues.get("default", [])) == 1
