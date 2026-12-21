"""The controlled long-running route for one research job.

Workflow code has no network, file, database or wall-clock calls. Those effects
live in Activities, so Temporal can replay this class after a Worker restart.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

from investment_agent.admission import AdmissionState, PermitRequest
from investment_agent.domain.jobs import JobStatus
from investment_agent.workflows.admission import ADMISSION_WORKFLOW_ID
from investment_agent.workflows.contracts import (
    AgentAction,
    AgentDecision,
    DraftCard,
    EvidenceFragment,
    PublicationReceipt,
    ResearchWorkflowInput,
    PermitDecision,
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


class _JobCancelledWhileQueued(Exception):
    """Internal control flow: cancellation wins before an Activity starts."""


class _JobTimedOutWhileQueued(Exception):
    """Internal control flow: the durable deadline expires in admission."""


class _JobRejectedOverload(Exception):
    """Internal control flow: the durable scheduler rejects excess work."""


@workflow.defn
class ResearchWorkflow:
    """Durably controls the permitted agent and human actions for one job."""

    def __init__(self) -> None:
        self._status = JobStatus.QUEUED
        self._phase: str | None = None
        self._awaiting: str | None = None
        self._approval_id: str | None = None
        self._permit_decisions: dict[str, str] = {}
        self._permit_sequence = 0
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
            self._raise_if_cancelled_or_expired(workflow_input)

            while True:
                decision = await self._assess(workflow_input, material_was_submitted, evidence)
                self._raise_if_cancelled_or_expired(workflow_input)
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
                        return self._finish(
                            JobStatus.TIMED_OUT,
                            reason="Истёк дедлайн ожидания материала.",
                        )
                    if event.event_type is WorkflowEventType.CANCEL_REQUESTED:
                        return self._finish(JobStatus.CANCELLED, reason="Отмена владельцем.")
                    if event.event_type is not WorkflowEventType.MATERIAL_SUBMITTED:
                        self._late_event_ids.append(event.event_id)
                        continue
                    if event.material is None or any(
                        document.source_id == event.material.source_id
                        for document in workflow_input.materials
                    ):
                        self._late_event_ids.append(event.event_id)
                        continue
                    workflow_input = replace(
                        workflow_input,
                        materials=(*workflow_input.materials, event.material),
                    )
                    evidence = await self._extract_source_evidence(workflow_input)
                    self._raise_if_cancelled_or_expired(workflow_input)
                    material_was_submitted = True
                    continue
                if decision.action is AgentAction.CREATE_DRAFT:
                    break
                return self._finish(JobStatus.FAILED, reason="Недопустимое решение агента.")

            draft = await self._create_draft(
                workflow_input,
                revision_comment=None,
                evidence=evidence,
            )
            self._raise_if_cancelled_or_expired(workflow_input)
            self._draft = draft
            return await self._wait_for_human_decision(workflow_input, draft, evidence)
        except _JobCancelledWhileQueued:
            return self._finish(JobStatus.CANCELLED, reason="Отмена владельцем.")
        except _JobTimedOutWhileQueued:
            return self._finish(JobStatus.TIMED_OUT, reason="Истёк дедлайн ожидания ресурса.")
        except _JobRejectedOverload:
            return self._finish(
                JobStatus.REJECTED_OVERLOAD,
                reason="Очередь тяжёлых шагов переполнена.",
            )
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
            JobStatus.REJECTED_OVERLOAD,
            JobStatus.CANCELLED,
            JobStatus.TIMED_OUT,
        }:
            self._late_event_ids.append(event.event_id)
            return
        self._events.append(event)

    @workflow.signal
    def permit_decision(self, decision: PermitDecision) -> None:
        """Receive the durable scheduler's decision for one expensive step."""

        self._permit_decisions[decision.request_id] = decision.state

    @workflow.query
    def snapshot(self) -> WorkflowSnapshot:
        """Return state without changing the durable route."""

        return WorkflowSnapshot(
            job_id=self._job_id or "",
            status=self._status,
            phase=self._phase,
            awaiting=self._awaiting,
            approval_id=self._approval_id,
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
        self._approval_id = None
        permit = await self._acquire_permit(workflow_input, "ASSESS_EVIDENCE")
        try:
            return await workflow.execute_activity(
                assess_evidence,
                args=[workflow_input, material_was_submitted, evidence],
                start_to_close_timeout=ACTIVITY_TIMEOUT,
                retry_policy=ACTIVITY_RETRY_POLICY,
            )
        finally:
            await self._release_permit(permit)

    async def _extract_source_evidence(
        self,
        workflow_input: ResearchWorkflowInput,
    ) -> tuple[EvidenceFragment, ...]:
        self._status = JobStatus.RUNNING
        self._phase = "EXTRACT_EVIDENCE"
        self._awaiting = None
        self._approval_id = None
        permit = await self._acquire_permit(workflow_input, "EXTRACT_EVIDENCE")
        try:
            return await workflow.execute_activity(
                extract_source_evidence,
                args=[workflow_input],
                start_to_close_timeout=ACTIVITY_TIMEOUT,
                retry_policy=ACTIVITY_RETRY_POLICY,
            )
        finally:
            await self._release_permit(permit)

    async def _create_draft(
        self,
        workflow_input: ResearchWorkflowInput,
        revision_comment: str | None,
        evidence: tuple[EvidenceFragment, ...],
    ) -> DraftCard:
        self._status = JobStatus.RUNNING
        self._phase = "REVISE_DRAFT" if revision_comment else "GENERATE_DRAFT"
        self._awaiting = None
        self._approval_id = None
        self._draft_version += 1
        permit = await self._acquire_permit(workflow_input, self._phase)
        try:
            return await workflow.execute_activity(
                generate_draft,
                args=[workflow_input, self._draft_version, revision_comment, evidence],
                start_to_close_timeout=ACTIVITY_TIMEOUT,
                retry_policy=ACTIVITY_RETRY_POLICY,
            )
        finally:
            await self._release_permit(permit)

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
                self._raise_if_cancelled_or_expired(workflow_input)
                self._draft = current_draft
                continue
            if event.event_type is WorkflowEventType.APPROVED:
                if event.approval_id != self._approval_id:
                    self._late_event_ids.append(event.event_id)
                    continue
                return await self._publish(workflow_input, current_draft)

            self._late_event_ids.append(event.event_id)

    async def _wait_for_event(
        self,
        workflow_input: ResearchWorkflowInput,
        awaiting: str,
    ) -> WorkflowEvent | None:
        self._status = JobStatus.WAITING_EVENT
        self._phase = None
        self._awaiting = awaiting
        self._approval_id = (
            f"approval:{self._job_id}:{self._draft_version}" if awaiting == "approval" else None
        )
        deadline_at = datetime.fromisoformat(workflow_input.deadline_at)
        remaining = deadline_at - workflow.now()
        if remaining <= timedelta(0):
            return None
        try:
            await workflow.wait_condition(lambda: bool(self._events), timeout=remaining)
        except asyncio.TimeoutError:
            return None
        return self._events.pop(0)

    async def _publish(
        self,
        workflow_input: ResearchWorkflowInput,
        draft: DraftCard,
    ) -> WorkflowResult:
        self._status = JobStatus.RUNNING
        self._phase = "PUBLISH"
        self._awaiting = None
        self._approval_id = None
        permit = await self._acquire_permit(workflow_input, "PUBLISH")
        try:
            receipt: PublicationReceipt = await workflow.execute_activity(
                register_publication,
                args=[self._job_id, draft.version],
                start_to_close_timeout=ACTIVITY_TIMEOUT,
                retry_policy=ACTIVITY_RETRY_POLICY,
            )
        finally:
            await self._release_permit(permit)
        return self._finish(JobStatus.SUCCEEDED, publication=receipt)

    async def _acquire_permit(
        self,
        workflow_input: ResearchWorkflowInput,
        step: str,
    ) -> PermitRequest:
        """Wait durably for a fair scheduler permit before an expensive Activity."""

        self._permit_sequence += 1
        request = PermitRequest(
            request_id=f"{self._job_id}:{step}:{self._permit_sequence}",
            job_id=self._job_id or "",
            tenant_id=workflow_input.tenant_id,
            step=step,
        )
        scheduler = workflow.get_external_workflow_handle(ADMISSION_WORKFLOW_ID)
        await scheduler.signal("request_permit", request)
        self._status = JobStatus.QUEUED
        self._phase = f"WAITING_PERMIT:{step}"
        self._awaiting = "admission"
        deadline_at = datetime.fromisoformat(workflow_input.deadline_at)
        remaining = deadline_at - workflow.now()
        if remaining <= timedelta(0):
            await scheduler.signal("cancel_permit", request)
            raise _JobTimedOutWhileQueued
        try:
            await workflow.wait_condition(
                lambda: request.request_id in self._permit_decisions or self._has_cancel_event(),
                timeout=remaining,
            )
        except asyncio.TimeoutError:
            await scheduler.signal("cancel_permit", request)
            raise _JobTimedOutWhileQueued
        if self._has_cancel_event():
            self._take_cancel_event()
            await scheduler.signal("cancel_permit", request)
            raise _JobCancelledWhileQueued
        state = self._permit_decisions.pop(request.request_id)
        if state == AdmissionState.GRANTED.value:
            self._status = JobStatus.RUNNING
            self._phase = step
            self._awaiting = None
            return request
        if state == AdmissionState.REJECTED_OVERLOAD.value:
            raise _JobRejectedOverload
        raise RuntimeError(f"Unexpected admission state: {state}")

    async def _release_permit(self, request: PermitRequest) -> None:
        scheduler = workflow.get_external_workflow_handle(ADMISSION_WORKFLOW_ID)
        await scheduler.signal("release_permit", request)

    def _has_cancel_event(self) -> bool:
        return any(event.event_type is WorkflowEventType.CANCEL_REQUESTED for event in self._events)

    def _take_cancel_event(self) -> None:
        for index, event in enumerate(self._events):
            if event.event_type is WorkflowEventType.CANCEL_REQUESTED:
                self._events.pop(index)
                return

    def _raise_if_cancelled_or_expired(self, workflow_input: ResearchWorkflowInput) -> None:
        if self._has_cancel_event():
            self._take_cancel_event()
            raise _JobCancelledWhileQueued
        if workflow.now() >= datetime.fromisoformat(workflow_input.deadline_at):
            raise _JobTimedOutWhileQueued

    def _finish(
        self,
        status: JobStatus,
        publication: PublicationReceipt | None = None,
        reason: str | None = None,
    ) -> WorkflowResult:
        self._status = status
        self._phase = None
        self._awaiting = None
        self._approval_id = None
        return WorkflowResult(
            job_id=self._job_id or "",
            status=status,
            draft_version=self._draft_version,
            publication=publication,
            reason=reason,
        )
