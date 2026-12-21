"""Idempotent publication service used behind a separate HTTP boundary."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from investment_agent.domain.publications import Publication
from investment_agent.repositories.publications import PublicationRepository


@dataclass(frozen=True, slots=True)
class PublishCardCommand:
    publication_key: str
    job_id: str
    card_version: int


@dataclass(frozen=True, slots=True)
class PublishCardResult:
    publication: Publication
    created: bool


class PublicationService:
    def __init__(self, repository: PublicationRepository) -> None:
        self._repository = repository

    async def publish(self, command: PublishCardCommand) -> PublishCardResult:
        candidate = Publication(
            publication_key=command.publication_key,
            registry_id=str(uuid4()),
            job_id=command.job_id,
            card_version=command.card_version,
            created_at=datetime.now(timezone.utc),
        )
        publication, created = await self._repository.create_or_get(candidate)
        if not created and (
            publication.job_id != command.job_id or publication.card_version != command.card_version
        ):
            raise ValueError("Publication key was already used for a different card")
        return PublishCardResult(publication=publication, created=created)
