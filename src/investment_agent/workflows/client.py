"""The API-facing boundary for starting one durable Temporal route.

The HTTP API persists a job first.  It then calls ``ensure_started`` on every
safe retry of that job.  Temporal's workflow id is the second idempotency
guard: if the first call reached Temporal but its response was lost, a repeat
call reports "already started" and is still treated as success.
"""

from __future__ import annotations

from typing import Protocol

from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from investment_agent.config import Settings
from investment_agent.domain.jobs import Job
from investment_agent.observability import log_event
from investment_agent.workflows.contracts import (
    AgentAction,
    DraftCard,
    ResearchWorkflowInput,
    WorkflowEvent,
    WorkflowSnapshot,
)
from investment_agent.workflows.research import ResearchWorkflow


class WorkflowStartError(RuntimeError):
    """Temporal could not confirm that a durable route exists yet."""


class WorkflowLauncher(Protocol):
    async def ensure_started(self, job: Job) -> None:
        """Ensure that exactly one workflow with ``job.workflow_id`` exists."""

    async def submit_event(self, workflow_id: str, event: WorkflowEvent) -> None:
        """Deliver an externally identified event to its durable route."""

    async def snapshot(self, workflow_id: str) -> WorkflowSnapshot | None:
        """Read a live workflow projection, if Temporal can currently provide it."""

    async def draft(self, workflow_id: str) -> DraftCard | None:
        """Read the draft that is waiting for the owner's decision."""


class TemporalWorkflowLauncher:
    """Temporal adapter kept outside the HTTP and domain layers."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def ensure_started(self, job: Job) -> None:
        try:
            client = await Client.connect(
                self._settings.temporal_address,
                namespace=self._settings.temporal_namespace,
            )
            await client.start_workflow(
                ResearchWorkflow.run,
                ResearchWorkflowInput(
                    job_id=job.job_id,
                    tenant_id=job.tenant_id,
                    company_name=job.company_name,
                    research_question=job.research_question,
                    deadline_at=job.deadline_at.isoformat(),
                    # This only affects deterministic offline demonstrations.
                    # In ordinary mode the Activity asks Qwen whenever it has
                    # extracted evidence.
                    initial_action=AgentAction(self._settings.simulated_initial_action),
                    materials=job.materials,
                ),
                id=job.workflow_id,
                task_queue=self._settings.temporal_task_queue,
            )
        except WorkflowAlreadyStartedError:
            # A previous request may have started the workflow and lost its
            # acknowledgement.  The durable id says the desired effect exists.
            return
        except Exception as error:
            log_event(
                "workflow.start_failed",
                job_id=job.job_id,
                tenant_id=job.tenant_id,
                error_type=type(error).__name__,
                error_message=str(error),
            )
            raise WorkflowStartError(
                f"Temporal workflow start failed: {type(error).__name__}: {error}"
            ) from error

    async def submit_event(self, workflow_id: str, event: WorkflowEvent) -> None:
        try:
            client = await Client.connect(
                self._settings.temporal_address,
                namespace=self._settings.temporal_namespace,
            )
            handle = client.get_workflow_handle(workflow_id)
            await handle.signal(ResearchWorkflow.submit_event, event)
        except Exception as error:
            raise WorkflowStartError("Workflow event was not confirmed as delivered") from error

    async def snapshot(self, workflow_id: str) -> WorkflowSnapshot | None:
        try:
            client = await Client.connect(
                self._settings.temporal_address,
                namespace=self._settings.temporal_namespace,
            )
            handle = client.get_workflow_handle(workflow_id)
            return await handle.query(ResearchWorkflow.snapshot)
        except Exception:
            # The durable DB record is still a truthful fallback when Temporal
            # is restarting or the workflow has not processed its first task.
            return None

    async def draft(self, workflow_id: str) -> DraftCard | None:
        try:
            client = await Client.connect(
                self._settings.temporal_address,
                namespace=self._settings.temporal_namespace,
            )
            return await client.get_workflow_handle(workflow_id).query(ResearchWorkflow.draft)
        except Exception:
            return None
