"""Application service for a safely repeatable job intake."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from investment_agent.domain.documents import SourceDocument
from investment_agent.domain.jobs import Job, JobStatus
from investment_agent.repositories.jobs import JobRepository


class IdempotencyConflictError(ValueError):
    """The client reused a key for a different logical request."""


@dataclass(frozen=True, slots=True)
class CreateJobCommand:
    tenant_id: str
    idempotency_key: str
    company_name: str
    research_question: str
    deadline_at: datetime
    priority: int
    materials: tuple[SourceDocument, ...] = ()

    def fingerprint(self) -> str:
        """Hash the logical payload, excluding delivery-specific request details."""

        canonical_payload = {
            "company_name": self.company_name,
            "deadline_at": self.deadline_at.isoformat(),
            "priority": self.priority,
            "research_question": self.research_question,
            "tenant_id": self.tenant_id,
            "materials": [
                {
                    "source_id": material.source_id,
                    "kind": material.kind.value,
                    "relative_path": material.relative_path,
                }
                for material in self.materials
            ],
        }
        encoded = json.dumps(
            canonical_payload,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class CreateJobResult:
    job: Job
    created: bool


class JobService:
    def __init__(self, repository: JobRepository) -> None:
        self._repository = repository

    async def create(self, command: CreateJobCommand) -> CreateJobResult:
        request_fingerprint = command.fingerprint()
        job_id = str(uuid4())
        candidate = Job(
            job_id=job_id,
            tenant_id=command.tenant_id,
            idempotency_key=command.idempotency_key,
            request_fingerprint=request_fingerprint,
            company_name=command.company_name,
            research_question=command.research_question,
            deadline_at=command.deadline_at,
            priority=command.priority,
            status=JobStatus.QUEUED,
            workflow_id=job_id,
            created_at=datetime.now(timezone.utc),
            materials=command.materials,
        )
        job, created = await self._repository.create_or_get(candidate)
        if not created and job.request_fingerprint != request_fingerprint:
            raise IdempotencyConflictError(
                "Idempotency-Key was already used with a different request payload"
            )
        return CreateJobResult(job=job, created=created)

    async def get(self, job_id: str) -> Job | None:
        return await self._repository.get(job_id)

