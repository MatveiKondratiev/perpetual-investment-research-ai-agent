"""Idempotent persistence boundary for job creation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from investment_agent.domain.jobs import Job


class JobRepository(Protocol):
    async def create_or_get(self, candidate: Job) -> tuple[Job, bool]:
        """Atomically create a candidate or return its existing logical job."""

    async def get(self, job_id: str) -> Job | None:
        """Return the current API projection of a job."""


@dataclass
class InMemoryJobRepository:
    """Concurrency-safe test adapter; it is not the production database."""

    def __post_init__(self) -> None:
        self._jobs_by_id: dict[str, Job] = {}
        self._job_ids_by_key: dict[tuple[str, str], str] = {}
        self._lock = asyncio.Lock()

    async def create_or_get(self, candidate: Job) -> tuple[Job, bool]:
        async with self._lock:
            key = (candidate.tenant_id, candidate.idempotency_key)
            existing_id = self._job_ids_by_key.get(key)
            if existing_id is not None:
                return self._jobs_by_id[existing_id], False
            self._jobs_by_id[candidate.job_id] = candidate
            self._job_ids_by_key[key] = candidate.job_id
            return candidate, True

    async def get(self, job_id: str) -> Job | None:
        async with self._lock:
            return self._jobs_by_id.get(job_id)

