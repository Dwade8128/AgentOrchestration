"""Workflow Manager — Defines and executes multi-step agent workflows."""

import logging
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

logger = logging.getLogger(__name__)


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class WorkflowStep:
    def __init__(self, name: str, handler: Callable, retries: int = 0, timeout: int = 300):
        self.id = str(uuid4())
        self.name = name
        self.handler = handler
        self.retries = retries
        self.timeout = timeout
        self.status = StepStatus.PENDING
        self.result: Any = None
        self.error: Optional[str] = None


class Workflow:
    def __init__(self, name: str, description: str = ""):
        self.id = str(uuid4())
        self.name = name
        self.description = description
        self.steps: List[WorkflowStep] = []
        self._step_map: Dict[str, WorkflowStep] = {}
        self.status = StepStatus.PENDING

    def add_step(self, step: WorkflowStep) -> "Workflow":
        self.steps.append(step)
        self._step_map[step.id] = step
        return self

    def get_step(self, step_id: str) -> Optional[WorkflowStep]:
        return self._step_map.get(step_id)

    @property
    def is_terminal(self) -> bool:
        """A workflow is terminal if its parent has already failed or
        been cancelled — new subworkflows should not be spawned."""
        return self.status in (StepStatus.FAILED, StepStatus.CANCELLED)


class WorkflowManager:
    def __init__(self):
        self._workflows: Dict[str, Workflow] = {}
        self._parents: Dict[str, str] = {}  # child_workflow_id → parent_workflow_id

    def create_workflow(
        self, name: str, description: str = "", parent_id: Optional[str] = None
    ) -> Optional[Workflow]:
        """Create a new workflow, optionally as a child of *parent_id*.

        #1040: If the parent has already failed or been cancelled, the
        child workflow is NOT created — preventing orphaned subworkflows.
        Returns None when the parent is in a terminal state.
        """
        if parent_id:
            parent = self._workflows.get(parent_id)
            if parent is None or parent.is_terminal:
                logger.warning(
                    "workflow.orphan_prevented child=%s parent=%s parent_status=%s",
                    name,
                    parent_id,
                    parent.status.value if parent else "missing",
                )
                return None

        workflow = Workflow(name, description)
        self._workflows[workflow.id] = workflow
        if parent_id:
            self._parents[workflow.id] = parent_id
        return workflow

    def get_workflow(self, workflow_id: str) -> Optional[Workflow]:
        return self._workflows.get(workflow_id)

    def get_parent(self, workflow_id: str) -> Optional[Workflow]:
        parent_id = self._parents.get(workflow_id)
        if parent_id:
            return self._workflows.get(parent_id)
        return None

    def list_workflows(self) -> List[Workflow]:
        return list(self._workflows.values())

    def delete_workflow(self, workflow_id: str) -> bool:
        self._parents.pop(workflow_id, None)
        return self._workflows.pop(workflow_id, None) is not None

    def execute_workflow(self, workflow_id: str) -> bool:
        workflow = self._workflows.get(workflow_id)
        if not workflow:
            return False

        # ── #1040: Guard — refuse to execute terminal workflows ──
        if workflow.is_terminal:
            logger.warning(
                "workflow.execute_refused workflow=%s status=%s",
                workflow.name,
                workflow.status.value,
            )
            return False

        workflow.status = StepStatus.RUNNING
        for step in workflow.steps:
            step.status = StepStatus.RUNNING
            try:
                result = step.handler()
                step.result = result
                step.status = StepStatus.COMPLETED
            except Exception as e:
                step.error = str(e)
                step.status = StepStatus.FAILED
                workflow.status = StepStatus.FAILED
                logger.error(
                    "workflow.step_failed workflow=%s step=%s error=%s",
                    workflow.name,
                    step.name,
                    e,
                )
                return False

        workflow.status = StepStatus.COMPLETED
        return True

    def cancel_workflow(self, workflow_id: str) -> bool:
        """Mark a workflow as cancelled — prevents future subworkflow spawns."""
        workflow = self._workflows.get(workflow_id)
        if not workflow:
            return False
        workflow.status = StepStatus.CANCELLED
        logger.info("workflow.cancelled workflow=%s", workflow.name)
        return True
