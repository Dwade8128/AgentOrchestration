import asyncio
import time

import pytest

from src.orchestrator.scheduler import TaskScheduler


# ══════════════════════════════════════════════════════════
#  Existing tests — preserved & updated with tenant awareness
# ══════════════════════════════════════════════════════════

class TestTaskScheduler:
    def setup_method(self):
        self.scheduler = TaskScheduler()

    def test_enqueue_task(self):
        task_id = self.scheduler.enqueue({"type": "test", "payload": {}})
        assert task_id is not None

    def test_dequeue_task(self):
        self.scheduler.enqueue({"type": "test", "payload": {"data": 1}})
        task = asyncio.run(self.scheduler.dequeue())
        assert task is not None
        assert task["type"] == "test"

    def test_enqueue_multiple_priorities(self):
        self.scheduler.enqueue({"type": "low"}, priority=1)
        self.scheduler.enqueue({"type": "high"}, priority=10)
        task = asyncio.run(self.scheduler.dequeue())
        assert task["type"] == "high"

    def test_complete_task(self):
        self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.complete(task["id"])

    def test_fail_task_with_retry(self):
        self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.fail(task["id"])


# ══════════════════════════════════════════════════════════
#  #1079 — Per-tenant concurrency enforcement
# ══════════════════════════════════════════════════════════

class TestTenantConcurrency:
    """Deterministic regression tests for per-tenant concurrency
    enforcement during enqueue, dequeue, and recovery (process restart)."""

    def setup_method(self):
        self.scheduler = TaskScheduler(max_per_tenant=2)

    def test_enqueue_within_tenant_limit(self):
        """Tasks from different tenants should dequeue independently."""
        for i in range(2):
            self.scheduler.enqueue(
                {"type": "work", "tenant_id": "t1", "n": i}
            )
        for i in range(2):
            self.scheduler.enqueue(
                {"type": "work", "tenant_id": "t2", "n": i}
            )
        t1 = asyncio.run(self.scheduler.dequeue())
        t2 = asyncio.run(self.scheduler.dequeue())
        assert t1 is not None
        assert t2 is not None
        # Each tenant should have at least the dequeued task(s) tracked
        t1_count = self.scheduler.tenant_active_counts.get("t1", 0)
        t2_count = self.scheduler.tenant_active_counts.get("t2", 0)
        assert t1_count + t2_count == 2, (
            f"Expected 2 total active tasks across tenants, "
            f"got t1={t1_count} t2={t2_count}"
        )

    def test_dequeue_blocks_when_tenant_at_capacity(self):
        """When a tenant reaches max_per_tenant, further tasks for that
        tenant are NOT dispatched — they stay in the queue."""
        # Saturate tenant t1
        for i in range(2):
            self.scheduler.enqueue(
                {"type": "work", "tenant_id": "t1", "n": i}
            )
        # Extra task for t1 — should not be dequeued until capacity freed
        self.scheduler.enqueue(
            {"type": "work", "tenant_id": "t1", "n": 99}
        )

        t1a = asyncio.run(self.scheduler.dequeue())  # ok, t1 = 1/2
        t1b = asyncio.run(self.scheduler.dequeue())  # ok, t1 = 2/2
        blocked = asyncio.run(self.scheduler.dequeue())  # should be None

        assert t1a is not None
        assert t1b is not None
        assert blocked is None, (
            "Tenant at capacity — third dequeue MUST return None"
        )

    def test_recovery_rejects_tenant_over_capacity(self):
        """Process restart recovery MUST reject tasks for tenants
        already at capacity (stale/duplicate transition prevention)."""
        # Simulate that tenant t1 already has 2 active tasks (in-flight from
        # pre-restart state that we can't recover).  Mark them as active.
        self.scheduler._tenant_active["t1"] = 2  # saturated

        stale_tasks = [
            {"id": "r1", "type": "work", "tenant_id": "t1"},
            {"id": "r2", "type": "work", "tenant_id": "t2"},  # different tenant
        ]

        results = self.scheduler.recover_tasks(stale_tasks)

        assert results["r1"].startswith("rejected"), (
            "Recovered task for saturated tenant must be rejected"
        )
        assert results["r2"] == "queued", (
            "Recovered task for tenant with capacity must be accepted"
        )

    def test_complete_frees_tenant_capacity(self):
        """After complete(), the tenant slot is released and can be reused."""
        self.scheduler.enqueue({"type": "work", "tenant_id": "t1"})
        self.scheduler.enqueue({"type": "work", "tenant_id": "t1"})

        t1 = asyncio.run(self.scheduler.dequeue())
        t2 = asyncio.run(self.scheduler.dequeue())

        assert self.scheduler.tenant_active_counts["t1"] == 2

        # Complete one → frees a slot
        self.scheduler.complete(t1["id"])
        assert self.scheduler.tenant_active_counts["t1"] == 1

        # Now a new t1 task should be deployable
        self.scheduler.enqueue({"type": "work", "tenant_id": "t1", "n": 3})
        t3 = asyncio.run(self.scheduler.dequeue())
        assert t3 is not None
        assert t3.get("tenant_id") == "t1"

    def test_fail_frees_tenant_capacity(self):
        """After fail() with retries remaining, the tenant slot is released
        and the task is re-enqueued (can be picked up again)."""
        self.scheduler.enqueue({"type": "work", "tenant_id": "t1"})
        self.scheduler.enqueue({"type": "work", "tenant_id": "t1"})

        t1 = asyncio.run(self.scheduler.dequeue())
        t2 = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.tenant_active_counts["t1"] == 2

        self.scheduler.fail(t1["id"])
        # After fail, t1's slot is freed (t1 = 1) and t1 is re-enqueued
        assert self.scheduler.tenant_active_counts["t1"] == 1

        # The re-enqueued task should be dequeuable (back to 2)
        t1_retry = asyncio.run(self.scheduler.dequeue())
        assert t1_retry is not None
        assert t1_retry["tenant_id"] == "t1"

    def test_default_tenant_id(self):
        """Tasks without explicit tenant_id use 'default'."""
        self.scheduler.enqueue({"type": "work"})
        self.scheduler.enqueue({"type": "work"})
        t1 = asyncio.run(self.scheduler.dequeue())
        t2 = asyncio.run(self.scheduler.dequeue())
        assert t1 is not None
        assert t2 is not None
        assert "default" in self.scheduler.tenant_active_counts

    def test_recovery_idempotent_audit(self):
        """Recovery returns structured results for every task."""
        tasks = [
            {"id": "a1", "type": "w", "tenant_id": "tx"},
            {"id": "a2", "type": "w", "tenant_id": "tx"},
            {"id": "a3", "type": "w", "tenant_id": "tx"},  # exceeds max=2
        ]
        results = self.scheduler.recover_tasks(tasks)
        assert len(results) == 3
        queued = sum(1 for v in results.values() if v == "queued")
        rejected = sum(1 for v in results.values() if v.startswith("rejected"))
        assert queued == 2
        assert rejected == 1


# ══════════════════════════════════════════════════════════
#  #178 — Workflow-level blackout windows
# ══════════════════════════════════════════════════════════

class TestBlackoutWindows:
    """Deterministic regression tests for workflow-level blackout
    window enforcement during dispatch."""

    def setup_method(self):
        self.scheduler = TaskScheduler()

    def test_dequeue_blocks_during_blackout(self):
        """When now is inside a blackout window, dequeue MUST return None."""
        now = time.time()
        self.scheduler.add_blackout(start=now - 10, end=now + 3600)
        self.scheduler.enqueue({"type": "work"})
        result = asyncio.run(self.scheduler.dequeue())
        assert result is None, (
            "Dispatch must be blocked during blackout window"
        )

    def test_dequeue_allows_outside_blackout(self):
        """Tasks dispatch normally when outside any blackout window."""
        now = time.time()
        # Blackout that ended 1 hour ago
        self.scheduler.add_blackout(start=now - 7200, end=now - 3600)
        self.scheduler.enqueue({"type": "work"})
        result = asyncio.run(self.scheduler.dequeue())
        assert result is not None, (
            "Dispatch must proceed outside blackout window"
        )

    def test_dequeue_allows_before_blackout(self):
        """Tasks dispatch when blackout window is in the future."""
        now = time.time()
        self.scheduler.add_blackout(start=now + 3600, end=now + 7200)
        self.scheduler.enqueue({"type": "work"})
        result = asyncio.run(self.scheduler.dequeue())
        assert result is not None, (
            "Dispatch must proceed before blackout window starts"
        )

    def test_multiple_blackout_windows(self):
        """Multiple overlapping/adjacent windows all block dispatch."""
        now = time.time()
        self.scheduler.add_blackout(start=now - 100, end=now + 100)
        self.scheduler.add_blackout(start=now + 50, end=now + 500)
        self.scheduler.enqueue({"type": "work"})
        result = asyncio.run(self.scheduler.dequeue())
        assert result is None

    def test_in_blackout_precise_boundary(self):
        """Boundary edge cases: exact match should be inside window."""
        now = time.time()
        self.scheduler.add_blackout(start=now, end=now + 60)
        assert self.scheduler.in_blackout(at=now) is True
        assert self.scheduler.in_blackout(at=now + 60) is True
        assert self.scheduler.in_blackout(at=now - 0.001) is False
        assert self.scheduler.in_blackout(at=now + 60.001) is False

    def test_blackout_and_tenant_concurrency_compose(self):
        """Blackout + tenant limits compose correctly: blackout wins first."""
        now = time.time()
        sched = TaskScheduler(max_per_tenant=1)
        sched.add_blackout(start=now - 10, end=now + 3600)
        sched.enqueue({"type": "work", "tenant_id": "t1"})
        result = asyncio.run(sched.dequeue())
        assert result is None, "Blackout must take priority over tenant capacity"
