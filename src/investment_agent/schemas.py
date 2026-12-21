"""HTTP payloads. They deliberately contain no document upload yet (BUILD-05)."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from investment_agent.domain.documents import DocumentKind, SourceDocument
from investment_agent.domain.jobs import Job, JobStatus
from investment_agent.workflows.contracts import WorkflowEventType


class SourceDocumentRequest(BaseModel):
    """A PDF already placed under the local source collection root."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    kind: DocumentKind
    relative_path: str = Field(min_length=5, max_length=500)

    @field_validator("relative_path")
    @classmethod
    def document_must_be_a_safe_relative_pdf_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        parts = normalized.split("/")
        if normalized.startswith("/") or ".." in parts or not normalized.lower().endswith(".pdf"):
            raise ValueError("relative_path must be a relative PDF path without '..'")
        return normalized

    def to_domain(self) -> SourceDocument:
        return SourceDocument(
            source_id=self.source_id,
            kind=self.kind,
            relative_path=self.relative_path,
        )


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    company_name: str = Field(min_length=1, max_length=200)
    research_question: str = Field(min_length=10, max_length=2_000)
    deadline_at: datetime
    priority: int = Field(default=0, ge=0, le=100)
    materials: list[SourceDocumentRequest] = Field(default_factory=list, max_length=10)

    @field_validator("materials")
    @classmethod
    def material_ids_must_be_unique(
        cls,
        value: list[SourceDocumentRequest],
    ) -> list[SourceDocumentRequest]:
        if len({material.source_id for material in value}) != len(value):
            raise ValueError("Each material must have a unique source_id")
        return value

    @field_validator("deadline_at")
    @classmethod
    def deadline_must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("deadline_at must include a timezone")
        if value <= datetime.now(timezone.utc):
            raise ValueError("deadline_at must be in the future")
        return value


class JobResponse(BaseModel):
    job_id: str
    tenant_id: str
    company_name: str
    deadline_at: datetime
    priority: int
    status: JobStatus
    phase: str | None
    awaiting: str | None
    approval_id: str | None
    workflow_id: str
    created_at: datetime
    materials: list[SourceDocumentRequest]

    @classmethod
    def from_domain(cls, job: Job) -> "JobResponse":
        return cls(
            job_id=job.job_id,
            tenant_id=job.tenant_id,
            company_name=job.company_name,
            deadline_at=job.deadline_at,
            priority=job.priority,
            status=job.status,
            phase=job.phase,
            awaiting=job.awaiting,
            approval_id=job.approval_id,
            workflow_id=job.workflow_id,
            created_at=job.created_at,
            materials=[
                SourceDocumentRequest(
                    source_id=material.source_id,
                    kind=material.kind,
                    relative_path=material.relative_path,
                )
                for material in job.materials
            ],
        )


class SubmitJobEventRequest(BaseModel):
    """One durable, externally identified user event for a research job."""

    model_config = ConfigDict(extra="forbid")

    event_type: WorkflowEventType
    comment: str | None = Field(default=None, max_length=2_000)
    approval_id: str | None = Field(default=None, max_length=200)
    material: SourceDocumentRequest | None = None


class DraftCardResponse(BaseModel):
    version: int
    title: str
    body: str
