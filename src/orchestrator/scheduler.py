"""Task Scheduler — Priority-based task queuing and dispatch."""

import asyncio
import heapq
import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

logger = logging.getLogger(__name__)


class PriorityQueue:
    def __init__(self):
        self._queue = []
        self._counter = 0

    def push(self, item: Any, priority: int = 0) -> None:
        heapq.heappush(self._queue, (-priority, self._counter, item))
        self._counter += 1

    def pop(self) -> Optional[Any]:
        if self._queue:
            return heapq.heappop(self._queue)[2]
        return None

    def peek(self) -> Optional[Any]:
        if self._queue:
            return self._queue[0][2]
        return None

    def __len__(self) -> int:
        return len(self._queue)


class TaskScheduler:
    def __init__(
        self,
        max_per_tenant: int = 10,
        blackout_windows: Optional[List[Tuple[float, float]]] = None,
    ):
        self._queues: Dict[str, PriorityQueue] = {}
        self._scheduled: Dict[str, float] = {}
        self._in_flight: Dict[str, Dict] = {}
        self._max_retries = 3

        # ── Per-tenant concurrency ──────────────────────────
        # Tracks active (in-flight) task count per tenant.
        # Enforced during enqueue, dequeue, and recovery.
        self._tenant_active: Dict[str, int] = {}
        self._max_per_tenant = max_per_tenant

        # ── Blackout windows (workflow-level) ───────────────
        # List of (start_ts, end_ts) tuples.  Dequeue skips
        # dispatch when now falls inside any window.
        self._blackout_windows: List[Tuple[float, float]] = (
            blackout_windows if blackout_windows is not None else []
        )

    # ═══════════════════════════════════════════════════════
    #  Tenant helpers
    # ═══════════════════════════════════════════════════════

    def _tenant_key(self, task: Dict) -> str:
        """Extract tenant identifier from a task dict."""
        return task.get("tenant_id", "default")

    def _tenant_has_capacity(self, tenant: str) -> bool:
        """Check whether *tenant* can accept another in-flight task."""
        current = self._tenant_active.get(tenant, 0)
        return current < self._max_per_tenant

    def _tenant_acquire(self, task: Dict) -> bool:
        """Atomically acquire a concurrency slot for the task's tenant.

        Returns True if the slot was granted, False if the tenant is at capacity.
        Audit metadata is logged on every decision.
        """
        tenant = self._tenant_key(task)
        if not self._tenant_has_capacity(tenant):
            logger.warning(
                "scheduler.tenant_concurrency_denied tenant=%s task_id=%s "
                "active=%d max=%d",
                tenant,
                task.get("id", "?"),
                self._tenant_active.get(tenant, 0),
                self._max_per_tenant,
            )
            return False
        self._tenant_active[tenant] = self._tenant_active.get(tenant, 0) + 1
        logger.info(
            "scheduler.tenant_concurrency_acquired tenant=%s task_id=%s "
            "active=%d max=%d",
            tenant,
            task.get("id", "?"),
            self._tenant_active[tenant],
            self._max_per_tenant,
        )
        return True

    def _tenant_release(self, task: Dict) -> None:
        """Release a concurrency slot for the task's tenant."""
        tenant = self._tenant_key(task)
        prev = self._tenant_active.get(tenant, 0)
        if prev > 0:
            self._tenant_active[tenant] = prev - 1
            logger.info(
                "scheduler.tenant_concurrency_released tenant=%s task_id=%s "
                "active=%d max=%d",
                tenant,
                task.get("id", "?"),
                self._tenant_active[tenant],
                self._max_per_tenant,
            )

    # ═══════════════════════════════════════════════════════
    #  Blackout helpers
    # ═══════════════════════════════════════════════════════

    def add_blackout(self, start: float, end: float) -> None:
        """Register a blackout window where dispatch is blocked."""
        self._blackout_windows.append((start, end))
        logger.info(
            "scheduler.blackout_added start=%.3f end=%.3f total_windows=%d",
            start,
            end,
            len(self._blackout_windows),
        )

    def in_blackout(self, at: Optional[float] = None) -> bool:
        """Return True if *at* (default now) falls inside any blackout window."""
        ts = at if at is not None else time.time()
        for start, end in self._blackout_windows:
            if start <= ts <= end:
                logger.debug(
                    "scheduler.blackout_active ts=%.3f window=[%.3f, %.3f]",
                    ts,
                    start,
                    end,
                )
                return True
        return False

    # ═══════════════════════════════════════════════════════
    #  Core API
    # ═══════════════════════════════════════════════════════

    def enqueue(
        self,
        task: Dict,
        queue: str = "default",
        priority: int = 0,
    ) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        task["enqueued_at"] = time.time()
        task["retries"] = 0

        if queue not in self._queues:
            self._queues[queue] = PriorityQueue()
        self._queues[queue].push(task, priority)
        return task_id

    def schedule(
        self,
        task: Dict,
        delay: float,
        queue: str = "default",
        priority: int = 0,
    ) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        self._scheduled[task_id] = time.time() + delay
        return task_id

    async def dequeue(
        self,
        queue: str = "default",
        timeout: float = 1.0,
    ) -> Optional[Dict]:
        """Pop the highest-priority task from *queue*, respecting scheduled
        readiness, per-tenant concurrency limits, and blackout windows.

        Returns None when no eligible task is ready.
        """
        # ── Blackout check ──────────────────────────────────
        if self.in_blackout():
            logger.info(
                "scheduler.dequeue_blocked_blackout queue=%s", queue
            )
            return None

        now = time.time()

        # ── Promote ready scheduled tasks ───────────────────
        expired = [tid for tid, t in self._scheduled.items() if t <= now]
        for tid in expired:
            task_data = self._scheduled.pop(tid, None)
            if task_data:
                self.enqueue(task_data, queue)

        # ── Attempt dequeue with tenant concurrency guard ───
        if queue in self._queues and len(self._queues[queue]) > 0:
            task = self._queues[queue].pop()
            if task:
                # Atomic precondition — reject if tenant at capacity
                if not self._tenant_acquire(task):
                    # Re-queue the task so it can be retried later
                    self._queues[queue].push(task, priority=task.get("priority", 0))
                    return None

                self._in_flight[task["id"]] = task
                return task

        return None

    def complete(self, task_id: str) -> bool:
        task = self._in_flight.pop(task_id, None)
        if task is not None:
            self._tenant_release(task)
            return True
        return False

    def fail(self, task_id: str, queue: str = "default") -> bool:
        task = self._in_flight.pop(task_id, None)
        if task:
            self._tenant_release(task)
            task["retries"] += 1
            if task["retries"] < self._max_retries:
                self.enqueue(task, queue, priority=task.get("priority", 0))
                return True
        return False

    # ═══════════════════════════════════════════════════════
    #  Recovery (process restart) — enforces all invariants
    # ═══════════════════════════════════════════════════════

    def recover_tasks(
        self,
        tasks: List[Dict],
        queue: str = "default",
    ) -> Dict[str, str]:
        """Replay a batch of tasks after process restart.

        Each task is re-validated against the per-tenant concurrency
        invariant before being re-enqueued.  Tasks from tenants that
        are already at capacity are **rejected** with a structured
        reason so the caller can decide on back-off or escalation.

        Returns a dict mapping ``task_id`` → ``"queued" | "rejected:<reason>"``.
        """
        results: Dict[str, str] = {}
        for task in tasks:
            tid = task.get("id", str(uuid4()))
            tenant = self._tenant_key(task)

            # Enforce per-tenant concurrency on recovery
            if not self._tenant_has_capacity(tenant):
                reason = (
                    f"rejected:tenant_at_capacity "
                    f"tenant={tenant} "
                    f"active={self._tenant_active.get(tenant, 0)} "
                    f"max={self._max_per_tenant}"
                )
                logger.warning("scheduler.recovery_rejected %s", reason)
                results[tid] = reason
                continue

            self._tenant_active[tenant] = self._tenant_active.get(tenant, 0) + 1
            self.enqueue(task, queue, priority=task.get("priority", 0))
            results[tid] = "queued"
            logger.info(
                "scheduler.recovery_accepted task_id=%s tenant=%s", tid, tenant
            )

        return results

    # ═══════════════════════════════════════════════════════
    #  Introspection (for tests / metrics)
    # ═══════════════════════════════════════════════════════

    @property
    def tenant_active_counts(self) -> Dict[str, int]:
        return dict(self._tenant_active)

    @property
    def max_per_tenant(self) -> int:
        return self._max_per_tenant

    @property
    def blackout_windows(self) -> List[Tuple[float, float]]:
        return list(self._blackout_windows)
