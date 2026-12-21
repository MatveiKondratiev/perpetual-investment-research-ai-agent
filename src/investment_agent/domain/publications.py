"""Domain object for the observable final side effect."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Publication:
    publication_key: str
    registry_id: str
    job_id: str
    card_version: int
    created_at: datetime
