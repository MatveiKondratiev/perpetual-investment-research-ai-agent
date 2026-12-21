"""HTTP payloads for the test publication registry."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from investment_agent.domain.publications import Publication


class PublishCardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1, max_length=36)
    card_version: int = Field(ge=1)


class PublicationResponse(BaseModel):
    publication_key: str
    registry_id: str
    job_id: str
    card_version: int
    created_at: datetime

    @classmethod
    def from_domain(cls, publication: Publication) -> "PublicationResponse":
        return cls(
            publication_key=publication.publication_key,
            registry_id=publication.registry_id,
            job_id=publication.job_id,
            card_version=publication.card_version,
            created_at=publication.created_at,
        )
