"""PostgreSQL implementation of idempotent job intake."""

from __future__ import annotations

from dataclasses import dataclass
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from investment_agent.domain.jobs import Job, JobStatus
from investment_agent.domain.documents import DocumentKind, SourceDocument
from investment_agent.storage.models import JobRecord


def _to_domain(record: JobRecord) -> Job:
    return Job(
        job_id=record.job_id,
        tenant_id=record.tenant_id,
        idempotency_key=record.idempotency_key,
        request_fingerprint=record.request_fingerprint,
        company_name=record.company_name,
        research_question=record.research_question,
        deadline_at=record.deadline_at,
        priority=record.priority,
        status=JobStatus(record.status),
        workflow_id=record.workflow_id,
        created_at=record.created_at,
        materials=tuple(
            SourceDocument(
                source_id=item["source_id"],
                kind=DocumentKind(item["kind"]),
                relative_path=item["relative_path"],
            )
            for item in json.loads(record.materials_json)
        ),
        phase=record.phase,
        awaiting=record.awaiting,
    )


def _to_record(job: Job) -> JobRecord:
    return JobRecord(
        job_id=job.job_id,
        tenant_id=job.tenant_id,
        idempotency_key=job.idempotency_key,
        request_fingerprint=job.request_fingerprint,
        company_name=job.company_name,
        research_question=job.research_question,
        deadline_at=job.deadline_at,
        priority=job.priority,
        status=job.status.value,
        workflow_id=job.workflow_id,
        created_at=job.created_at,
        materials_json=json.dumps(
            [
                {
                    "source_id": material.source_id,
                    "kind": material.kind.value,
                    "relative_path": material.relative_path,
                }
                for material in job.materials
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        phase=job.phase,
        awaiting=job.awaiting,
    )


@dataclass
class SqlAlchemyJobRepository:
    """Repository with a database unique constraint as the final race guard."""

    session_factory: async_sessionmaker[AsyncSession]

    async def create_or_get(self, candidate: Job) -> tuple[Job, bool]:
        async with self.session_factory() as session:
            existing = await self._find_by_key(
                session,
                candidate.tenant_id,
                candidate.idempotency_key,
            )
            if existing is not None:
                return _to_domain(existing), False

            session.add(_to_record(candidate))
            try:
                await session.commit()
            except IntegrityError:
                # Another API instance committed the same key between select and
                # insert. The unique constraint prevents a second logical job.
                await session.rollback()
                existing = await self._find_by_key(
                    session,
                    candidate.tenant_id,
                    candidate.idempotency_key,
                )
                if existing is None:  # pragma: no cover - protects against an unexpected DB failure
                    raise
                return _to_domain(existing), False
            return candidate, True

    async def get(self, job_id: str) -> Job | None:
        async with self.session_factory() as session:
            record = await session.get(JobRecord, job_id)
            return _to_domain(record) if record is not None else None

    @staticmethod
    async def _find_by_key(
        session: AsyncSession,
        tenant_id: str,
        idempotency_key: str,
    ) -> JobRecord | None:
        result = await session.execute(
            select(JobRecord).where(
                JobRecord.tenant_id == tenant_id,
                JobRecord.idempotency_key == idempotency_key,
            )
        )
        return result.scalar_one_or_none()
