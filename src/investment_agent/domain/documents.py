"""Document references belonging to one durable research job."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class DocumentKind(StrEnum):
    ANNUAL_REPORT = "ANNUAL_REPORT"
    IFRS_STATEMENTS = "IFRS_STATEMENTS"
    OTHER = "OTHER"


@dataclass(frozen=True, slots=True)
class SourceDocument:
    source_id: str
    kind: DocumentKind
    relative_path: str
