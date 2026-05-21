"""Tests for WorkflowManager — covers #1040 (prevent orphaned subworkflows)."""

from src.orchestrator.workflow import (
    WorkflowManager,
    WorkflowStep,
    StepStatus,
)


class TestOrphanedSubworkflow:
    """#1040: Subworkflows must NOT be created when their parent
    has already failed or been cancelled."""

    def setup_method(self):
        self.mgr = WorkflowManager()

    def test_create_child_under_active_parent(self):
        parent = self.mgr.create_workflow("parent")
        assert parent is not None

        child = self.mgr.create_workflow("child", parent_id=parent.id)
        assert child is not None, "Child should be created under active parent"

    def test_create_child_under_failed_parent_returns_none(self):
        parent = self.mgr.create_workflow("parent")
        # Simulate parent failure
        parent.status = StepStatus.FAILED

        child = self.mgr.create_workflow("child", parent_id=parent.id)
        assert child is None, (
            "Child must NOT be created under a FAILED parent — orphan guard"
        )

    def test_create_child_under_cancelled_parent_returns_none(self):
        parent = self.mgr.create_workflow("parent")
        self.mgr.cancel_workflow(parent.id)

        child = self.mgr.create_workflow("child", parent_id=parent.id)
        assert child is None, (
            "Child must NOT be created under a CANCELLED parent"
        )

    def test_create_child_under_missing_parent_returns_none(self):
        child = self.mgr.create_workflow("child", parent_id="nonexistent")
        assert child is None

    def test_cancel_workflow_marks_status(self):
        wf = self.mgr.create_workflow("test-wf")
        assert self.mgr.cancel_workflow(wf.id) is True
        assert wf.status == StepStatus.CANCELLED

    def test_cancel_nonexistent_returns_false(self):
        assert self.mgr.cancel_workflow("nonexistent") is False


class TestWorkflowExecution:
    def setup_method(self):
        self.mgr = WorkflowManager()

    def test_execute_workflow_succeeds(self):
        wf = self.mgr.create_workflow("test")
        results = []

        def make_step(name, val):
            def step():
                results.append(val)
                return val
            return WorkflowStep(name, step)

        wf.add_step(make_step("s1", 1))
        wf.add_step(make_step("s2", 2))

        ok = self.mgr.execute_workflow(wf.id)
        assert ok is True
        assert wf.status == StepStatus.COMPLETED
        assert results == [1, 2]

    def test_execute_failed_workflow_returns_false(self):
        """#1040: Terminal workflows must not execute."""
        wf = self.mgr.create_workflow("test")
        self.mgr.cancel_workflow(wf.id)

        ok = self.mgr.execute_workflow(wf.id)
        assert ok is False

    def test_step_failure_stops_workflow(self):
        wf = self.mgr.create_workflow("test")
        results = []

        def fail_step():
            raise RuntimeError("boom")

        def ok_step():
            results.append(1)
            return 1

        wf.add_step(WorkflowStep("fail", fail_step))
        wf.add_step(WorkflowStep("ok", ok_step))

        ok = self.mgr.execute_workflow(wf.id)
        assert ok is False
        assert wf.status == StepStatus.FAILED
        assert results == [], "Second step should not execute after failure"

    def test_parent_child_tracking(self):
        parent = self.mgr.create_workflow("parent")
        child = self.mgr.create_workflow("child", parent_id=parent.id)
        assert child is not None
        assert self.mgr.get_parent(child.id) is parent
