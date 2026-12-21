"""Job state that is visible to the API.

Temporal's event history will be the source of truth for a running route. This
model is the durable PostgreSQL projection used for API reads and idempotent
job creation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from investment_agent.domain.documents import SourceDocument


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_EVENT = "WAITING_EVENT"
    SUCCEEDED = "SUCCEEDED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    REJECTED_OVERLOAD = "REJECTED_OVERLOAD"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"


@dataclass(frozen=True, slots=True)
class Job:
    job_id: str
    tenant_id: str
    idempotency_key: str
    request_fingerprint: str
    company_name: str
    research_question: str
    deadline_at: datetime
    priority: int
    status: JobStatus
    workflow_id: str
    created_at: datetime
    materials: tuple[SourceDocument, ...] = ()
    phase: str | None = None
    awaiting: str | None = None
    approval_id: str | None = None

