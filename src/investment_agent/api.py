"""HTTP boundary for the investment-research service."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Annotated, AsyncIterator

from fastapi import FastAPI, Header, HTTPException, Response, status

from investment_agent.config import Settings
from investment_agent.domain.jobs import JobStatus
from investment_agent.schemas import (
    CreateJobRequest,
    DraftCardResponse,
    JobResponse,
    SubmitJobEventRequest,
)
from investment_agent.services.jobs import (
    CreateJobCommand,
    IdempotencyConflictError,
    JobService,
)
from investment_agent.storage.database import Database
from investment_agent.storage.job_repository import SqlAlchemyJobRepository
from investment_agent.workflows.client import (
    TemporalWorkflowLauncher,
    WorkflowLauncher,
    WorkflowStartError,
)
from investment_agent.workflows.contracts import WorkflowEvent, WorkflowEventType

settings = Settings.from_env()

TERMINAL_JOB_STATUSES = {
    JobStatus.SUCCEEDED,
    JobStatus.REJECTED,
    JobStatus.FAILED,
    JobStatus.REJECTED_OVERLOAD,
    JobStatus.CANCELLED,
    JobStatus.TIMED_OUT,
}


def create_app(
    job_service: JobService | None = None,
    workflow_launcher: WorkflowLauncher | None = None,
) -> FastAPI:
    """Build an app with replaceable dependencies for isolated tests.

    Tests pass an in-memory repository. The normal application uses PostgreSQL.
    """

    database: Database | None = None
    if job_service is None:
        database = Database(settings.database_url)
        service = JobService(SqlAlchemyJobRepository(database.session_factory))
    else:
        service = job_service
    launcher = workflow_launcher or TemporalWorkflowLauncher(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if database is not None:
            await database.create_schema()
        try:
            yield
        finally:
            if database is not None:
                await database.dispose()
    app = FastAPI(
        title="Perpetual Investment Research AI Agent",
        version="0.1.0",
        description="Durable workflow service for source-grounded research cards.",
        lifespan=lifespan,
    )

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        """Return process liveness without exposing secrets or internal endpoints."""

        return {
            "status": "ok",
            "service": "investment-research-api",
            "environment": settings.environment,
        }

    @app.post(
        "/jobs",
        response_model=JobResponse,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["jobs"],
    )
    async def create_job(
        payload: CreateJobRequest,
        response: Response,
        idempotency_key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=200),
        ],
    ) -> JobResponse:
        """Accept a logical research request exactly once for a tenant/key pair."""

        try:
            result = await service.create(
                CreateJobCommand(
                    tenant_id=payload.tenant_id,
                    idempotency_key=idempotency_key,
                    company_name=payload.company_name,
                    research_question=payload.research_question,
                    deadline_at=payload.deadline_at,
                    priority=payload.priority,
                    materials=tuple(material.to_domain() for material in payload.materials),
                )
            )
        except IdempotencyConflictError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error

        try:
            # This is intentionally performed for a repeated, compatible
            # request too.  If the initial HTTP response was lost after the DB
            # commit, a retry can still establish the durable Temporal route.
            await launcher.ensure_started(result.job)
        except WorkflowStartError as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Job is saved but its workflow has not started yet; retry the same request. "
                    f"Diagnostic: {error}"
                ),
            ) from error

        if not result.created:
            response.status_code = status.HTTP_200_OK
        return JobResponse.from_domain(result.job)

    @app.get("/jobs/{job_id}", response_model=JobResponse, tags=["jobs"])
    async def get_job(job_id: str) -> JobResponse:
        job = await service.get(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        snapshot = await launcher.snapshot(job.workflow_id)
        if snapshot is not None:
            job = replace(
                job,
                status=snapshot.status,
                phase=snapshot.phase,
                awaiting=snapshot.awaiting,
                approval_id=snapshot.approval_id,
            )
        return JobResponse.from_domain(job)

    @app.post(
        "/jobs/{job_id}/events",
        status_code=status.HTTP_202_ACCEPTED,
        tags=["jobs"],
    )
    async def submit_job_event(
        job_id: str,
        payload: SubmitJobEventRequest,
        event_id: Annotated[
            str,
            Header(alias="Event-Id", min_length=1, max_length=200),
        ],
    ) -> dict[str, str]:
        """Forward approval, rework, material, or cancellation once to Temporal.

        The workflow owns terminal-state and duplicate-event handling.  The API
        only guarantees that the caller supplied a stable event identifier.
        """

        job = await service.get(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        snapshot = await launcher.snapshot(job.workflow_id)
        if snapshot is not None and snapshot.status in TERMINAL_JOB_STATUSES:
            # A completed Temporal workflow cannot receive another signal. The
            # externally supplied id is still meaningful to the caller: this
            # event was late and cannot reopen or republish the job.
            return {"job_id": job_id, "event_id": event_id, "status": "ignored_terminal"}
        try:
            await launcher.submit_event(
                job.workflow_id,
                WorkflowEvent(
                    event_id=event_id,
                    job_id=job_id,
                    tenant_id=job.tenant_id,
                    event_type=payload.event_type,
                    comment=payload.comment,
                    approval_id=payload.approval_id,
                    material=payload.material.to_domain() if payload.material is not None else None,
                ),
            )
        except WorkflowStartError as error:
            # A terminal transition can win in the tiny interval between the
            # first snapshot and signal delivery. Re-read once so a losing
            # concurrent event becomes an observable no-op.
            terminal_snapshot = await launcher.snapshot(job.workflow_id)
            if terminal_snapshot is not None and terminal_snapshot.status in TERMINAL_JOB_STATUSES:
                return {"job_id": job_id, "event_id": event_id, "status": "ignored_terminal"}
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workflow event was not delivered; retry with the same Event-Id.",
            ) from error
        return {"job_id": job_id, "event_id": event_id, "status": "accepted"}

    @app.post(
        "/jobs/{job_id}/cancel",
        status_code=status.HTTP_202_ACCEPTED,
        tags=["jobs"],
    )
    async def cancel_job(
        job_id: str,
        event_id: Annotated[
            str,
            Header(alias="Event-Id", min_length=1, max_length=200),
        ],
    ) -> dict[str, str]:
        """Expose cancellation as a named operation using the event contract."""

        return await submit_job_event(
            job_id=job_id,
            payload=SubmitJobEventRequest(event_type=WorkflowEventType.CANCEL_REQUESTED),
            event_id=event_id,
        )

    @app.get("/jobs/{job_id}/draft", response_model=DraftCardResponse, tags=["jobs"])
    async def get_draft(job_id: str) -> DraftCardResponse:
        job = await service.get(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        draft = await launcher.draft(job.workflow_id)
        if draft is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Draft is not available yet",
            )
        return DraftCardResponse(version=draft.version, title=draft.title, body=draft.body)

    return app


app = create_app()

