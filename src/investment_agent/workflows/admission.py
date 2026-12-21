"""A durable FIFO/round-robin scheduler shared by research workflows.

The scheduler owns the same pure AdmissionController that is used by the load
experiment.  Its state is therefore reconstructed from Temporal history after
a worker restart instead of living in one Python process.
"""

from __future__ import annotations

from dataclasses import dataclass

from temporalio import workflow

from investment_agent.admission import (
    AdmissionController,
    AdmissionPolicy,
    AdmissionResult,
    AdmissionState,
    PermitRequest,
)
from investment_agent.workflows.contracts import AdmissionWorkflowInput, PermitDecision


ADMISSION_WORKFLOW_ID = "investment-research-admission"


@dataclass(frozen=True, slots=True)
class _Command:
    kind: str
    request: PermitRequest


@workflow.defn
class AdmissionWorkflow:
    """Issue durable permits for expensive PDF/LLM/publish Activities."""

    def __init__(self) -> None:
        self._controller: AdmissionController | None = None
        self._commands: list[_Command] = []
        self._requests: dict[str, PermitRequest] = {}

    @workflow.run
    async def run(self, workflow_input: AdmissionWorkflowInput) -> None:
        self._controller = AdmissionController(
            policy=AdmissionPolicy(workflow_input.policy),
            global_limit=workflow_input.global_limit,
            tenant_limit=workflow_input.tenant_limit,
            queue_limit=workflow_input.queue_limit,
        )
        while True:
            await workflow.wait_condition(lambda: bool(self._commands))
            command = self._commands.pop(0)
            if command.kind == "request":
                self._requests[command.request.request_id] = command.request
                result = self._controller.request(command.request)
                if result.state is not AdmissionState.QUEUED:
                    await self._notify(result)
            elif command.kind == "release":
                for result in self._controller.release(command.request.request_id):
                    await self._notify(result)
                self._requests.pop(command.request.request_id, None)
            elif command.kind == "cancel":
                try:
                    result = self._controller.cancel_waiting(command.request.request_id)
                except ValueError:
                    # The request can be granted in the tiny interval before a
                    # cancellation signal is processed. Release that permit so
                    # a completed/cancelled research workflow cannot leak it.
                    try:
                        granted = self._controller.release(command.request.request_id)
                    except ValueError:
                        granted = ()
                    for next_result in granted:
                        await self._notify(next_result)
                else:
                    await self._notify(result)
                self._requests.pop(command.request.request_id, None)

    @workflow.signal
    def request_permit(self, request: PermitRequest) -> None:
        self._commands.append(_Command("request", request))

    @workflow.signal
    def release_permit(self, request: PermitRequest) -> None:
        self._commands.append(_Command("release", request))

    @workflow.signal
    def cancel_permit(self, request: PermitRequest) -> None:
        self._commands.append(_Command("cancel", request))

    @workflow.query
    def queue_snapshot(self) -> dict[str, int]:
        controller = self._require_controller()
        return {"active": controller.active_count, "waiting": controller.waiting_count}

    async def _notify(self, result: AdmissionResult) -> None:
        request = self._requests.get(result.request_id)
        if request is None:
            return
        handle = workflow.get_external_workflow_handle(request.job_id)
        await handle.signal(
            "permit_decision",
            PermitDecision(request_id=result.request_id, state=result.state.value),
        )

    def _require_controller(self) -> AdmissionController:
        if self._controller is None:
            raise RuntimeError("Admission workflow has not started")
        return self._controller
