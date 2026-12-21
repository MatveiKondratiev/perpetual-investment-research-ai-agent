"""Abstraction for the service that observes final card publications."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from investment_agent.domain.publications import Publication


class PublicationRepository:
    """Small interface shared by the HTTP registry and its tests."""

    async def create_or_get(self, candidate: Publication) -> tuple[Publication, bool]:
        raise NotImplementedError


@dataclass
class InMemoryPublicationRepository(PublicationRepository):
    def __post_init__(self) -> None:
        self._publications: dict[str, Publication] = {}
        self._lock = asyncio.Lock()

    async def create_or_get(self, candidate: Publication) -> tuple[Publication, bool]:
        async with self._lock:
            existing = self._publications.get(candidate.publication_key)
            if existing is not None:
                return existing, False
            self._publications[candidate.publication_key] = candidate
            return candidate, True
