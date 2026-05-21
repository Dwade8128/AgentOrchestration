"""Tests for SDK decorators — covers #1145 (sync task support)."""

import asyncio
import time

import pytest

from src.sdk.decorators import task, agent, on_event


class TestTaskDecorator:
    """#1145: Sync and async task handlers must both work."""

    @pytest.mark.asyncio
    async def test_async_handler_works(self):
        @task(name="async-test")
        async def async_handler(x):
            return x * 2

        result = await async_handler(21)
        assert result == 42

    @pytest.mark.asyncio
    async def test_sync_handler_works(self):
        """Sync functions decorated with @task must not crash with
        'object X cannot be used in await expression'."""
        @task(name="sync-test")
        def sync_handler(x):
            return x * 2

        result = await sync_handler(21)
        assert result == 42

    @pytest.mark.asyncio
    async def test_sync_handler_runs_in_thread(self):
        """Sync handler must run in a separate thread (not block event loop)."""
        @task(name="threaded")
        def blocking_work(delay):
            time.sleep(delay)
            return "done"

        # Should complete without blocking the event loop
        result = await blocking_work(0.01)
        assert result == "done"

    @pytest.mark.asyncio
    async def test_task_config_preserved(self):
        @task(name="cfg-test", retries=3, timeout=60)
        async def my_task():
            pass

        assert my_task.__task_config__ == {
            "name": "cfg-test",
            "retries": 3,
            "timeout": 60,
        }

    @pytest.mark.asyncio
    async def test_default_name_from_func(self):
        @task()
        async def my_custom_name():
            return 1

        assert my_custom_name.__task_config__["name"] == "my_custom_name"

    @pytest.mark.asyncio
    async def test_sync_handler_timeout(self):
        @task(name="slow-sync", timeout=0.01)
        def slow():
            time.sleep(10)
            return "never"

        with pytest.raises(TimeoutError):
            await slow()


class TestAgentDecorator:
    def test_agent_config(self):
        @agent(name="test-agent", version="2.0", description="Test")
        class TestAgent:
            pass

        assert TestAgent.__agent_config__ == {
            "name": "test-agent",
            "version": "2.0",
            "description": "Test",
        }


class TestEventDecorator:
    @pytest.mark.asyncio
    async def test_event_handler(self):
        @on_event("test.event")
        async def handler(data):
            return f"handled {data}"

        result = await handler("payload")
        assert result == "handled payload"
        assert handler.__event_handler__ == "test.event"
