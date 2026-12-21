"""The controlled long-running route for one research job.

Workflow code has no network, file, database or wall-clock calls. Those effects
live in Activities, so Temporal can replay this class after a Worker restart.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

from investment_agent.domain.jobs import JobStatus
from investment_agent.workflows.contracts import (
    AgentAction,
    AgentDecision,
    DraftCard,
    EvidenceFragment,
    PublicationReceipt,
    ResearchWorkflowInput,
    WorkflowEvent,
    WorkflowEventType,
    WorkflowResult,
    WorkflowSnapshot,
)

with workflow.unsafe.imports_passed_through():
    from investment_agent.workflows.activities import (
        assess_evidence,
        extract_source_evidence,
        generate_draft,
        register_publication,
    )


ACTIVITY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=3,
)
ACTIVITY_TIMEOUT = timedelta(seconds=30)
MAX_REVISIONS = 2
MAX_MATERIAL_REQUESTS = 1


@workflow.defn
class ResearchWorkflow:
    """Durably controls the permitted agent and human actions for one job."""

    def __init__(self) -> None:
        self._status = JobStatus.QUEUED
        self._phase: str | None = None
        self._awaiting: str | None = None
        self._events: list[WorkflowEvent] = []
        self._seen_event_ids: set[str] = set()
        self._late_event_ids: list[str] = []
        self._draft_version = 0
        self._material_requests = 0
        self._revision_count = 0
        self._job_id: str | None = None
        self._draft: DraftCard | None = None

    @workflow.run
    async def run(self, workflow_input: ResearchWorkflowInput) -> WorkflowResult:
        self._job_id = workflow_input.job_id
        try:
            material_was_submitted = False
            evidence = await self._extract_source_evidence(workflow_input)

            while True:
                decision = await self._assess(workflow_input, material_was_submitted, evidence)
                if decision.action is AgentAction.STOP:
                    return self._finish(JobStatus.FAILED, reason=decision.reason)
                if decision.action is AgentAction.REQUEST_MATERIAL:
                    if self._material_requests >= MAX_MATERIAL_REQUESTS:
                        return self._finish(
                            JobStatus.FAILED,
                            reason="Запрошенный обязательный материал не был предоставлен.",
                        )
                    self._material_requests += 1
                    event = await self._wait_for_event(workflow_input, awaiting="material")
                    if event is None:
                        return self._finish(JobStatus.TIMED_OUT, reason="Истёк дедлайн ожидания материала.")
                    if event.event_type is WorkflowEventType.CANCEL_REQUESTED:
                        return self._finish(JobStatus.CANCELLED, reason="Отмена владельцем.")
                    if event.event_type is not WorkflowEventType.MATERIAL_SUBMITTED:
                        self._late_event_ids.append(event.event_id)
                        continue
                    material_was_submitted = True
                    continue
                if decision.action is AgentAction.CREATE_DRAFT:
                    break
                return self._finish(JobStatus.FAILED, reason="Недопустимое решение агента.")

            draft = await self._create_draft(workflow_input, revision_comment=None, evidence=evidence)
            self._draft = draft
            return await self._wait_for_human_decision(workflow_input, draft, evidence)
        except Exception as error:
            # Activity retry policy has already consumed its bounded budget.
            # Convert that technical exhaustion into a visible business state
            # instead of leaving the API projection at the last RUNNING phase.
            return self._finish(
                JobStatus.FAILED,
                reason=f"Технический шаг не завершился после повторов: {type(error).__name__}",
            )

    @workflow.signal
    def submit_event(self, event: WorkflowEvent) -> None:
        """Accept each external event once; late events remain visible in the result."""

        if event.event_id in self._seen_event_ids:
            return
        self._seen_event_ids.add(event.event_id)
        if self._status in {
            JobStatus.SUCCEEDED,
            JobStatus.REJECTED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.TIMED_OUT,
        }:
            self._late_event_ids.append(event.event_id)
            return
        self._events.append(event)

    @workflow.query
    def snapshot(self) -> WorkflowSnapshot:
        """Return state without changing the durable route."""

        return WorkflowSnapshot(
            job_id=self._job_id or "",
            status=self._status,
            phase=self._phase,
            awaiting=self._awaiting,
            draft_version=self._draft_version,
            late_event_ids=tuple(self._late_event_ids),
        )

    @workflow.query
    def draft(self) -> DraftCard | None:
        """Expose the current draft for human review without mutating workflow state."""

        return self._draft

    async def _assess(
        self,
        workflow_input: ResearchWorkflowInput,
        material_was_submitted: bool,
        evidence: tuple[EvidenceFragment, ...],
    ) -> AgentDecision:
        self._status = JobStatus.RUNNING
        self._phase = "ASSESS_EVIDENCE"
        self._awaiting = None
        return await workflow.execute_activity(
            assess_evidence,
            args=[workflow_input, material_was_submitted, evidence],
            start_to_close_timeout=ACTIVITY_TIMEOUT,
            retry_policy=ACTIVITY_RETRY_POLICY,
        )

    async def _extract_source_evidence(
        self,
        workflow_input: ResearchWorkflowInput,
    ) -> tuple[EvidenceFragment, ...]:
        self._status = JobStatus.RUNNING
        self._phase = "EXTRACT_EVIDENCE"
        self._awaiting = None
        return await workflow.execute_activity(
            extract_source_evidence,
            args=[workflow_input],
            start_to_close_timeout=ACTIVITY_TIMEOUT,
            retry_policy=ACTIVITY_RETRY_POLICY,
        )

    async def _create_draft(
        self,
        workflow_input: ResearchWorkflowInput,
        revision_comment: str | None,
        evidence: tuple[EvidenceFragment, ...],
    ) -> DraftCard:
        self._status = JobStatus.RUNNING
        self._phase = "REVISE_DRAFT" if revision_comment else "GENERATE_DRAFT"
        self._awaiting = None
        self._draft_version += 1
        return await workflow.execute_activity(
            generate_draft,
            args=[workflow_input, self._draft_version, revision_comment, evidence],
            start_to_close_timeout=ACTIVITY_TIMEOUT,
            retry_policy=ACTIVITY_RETRY_POLICY,
        )

    async def _wait_for_human_decision(
        self,
        workflow_input: ResearchWorkflowInput,
        draft: DraftCard,
        evidence: tuple[EvidenceFragment, ...],
    ) -> WorkflowResult:
        current_draft = draft
        while True:
            event = await self._wait_for_event(workflow_input, awaiting="approval")
            if event is None:
                return self._finish(JobStatus.TIMED_OUT, reason="Истёк дедлайн ожидания решения.")
            if event.event_type is WorkflowEventType.CANCEL_REQUESTED:
                return self._finish(JobStatus.CANCELLED, reason="Отмена владельцем.")
            if event.event_type is WorkflowEventType.REJECTED:
                return self._finish(JobStatus.REJECTED, reason="Черновик отклонён владельцем.")
            if event.event_type is WorkflowEventType.REVISION_REQUESTED:
                if self._revision_count >= MAX_REVISIONS:
                    self._late_event_ids.append(event.event_id)
                    continue
                self._revision_count += 1
                current_draft = await self._create_draft(workflow_input, event.comment, evidence)
                self._draft = current_draft
                continue
            if event.event_type is WorkflowEventType.APPROVED:
                return await self._publish(current_draft)

            self._late_event_ids.append(event.event_id)

    async def _wait_for_event(
        self,
        workflow_input: ResearchWorkflowInput,
        awaiting: str,
    ) -> WorkflowEvent | None:
        self._status = JobStatus.WAITING_EVENT
        self._phase = None
        self._awaiting = awaiting
        deadline_at = datetime.fromisoformat(workflow_input.deadline_at)
        remaining = deadline_at - workflow.now()
        if remaining <= timedelta(0):
            return None
        try:
            await workflow.wait_condition(lambda: bool(self._events), timeout=remaining)
        except asyncio.TimeoutError:
            return None
        return self._events.pop(0)

    async def _publish(self, draft: DraftCard) -> WorkflowResult:
        self._status = JobStatus.RUNNING
        self._phase = "PUBLISH"
        self._awaiting = None
        receipt: PublicationReceipt = await workflow.execute_activity(
            register_publication,
            args=[self._job_id, draft.version],
            start_to_close_timeout=ACTIVITY_TIMEOUT,
            retry_policy=ACTIVITY_RETRY_POLICY,
        )
        return self._finish(JobStatus.SUCCEEDED, publication=receipt)

    def _finish(
        self,
        status: JobStatus,
        publication: PublicationReceipt | None = None,
        reason: str | None = None,
    ) -> WorkflowResult:
        self._status = status
        self._phase = None
        self._awaiting = None
        return WorkflowResult(
            job_id=self._job_id or "",
            status=status,
            draft_version=self._draft_version,
            publication=publication,
            reason=reason,
        )
