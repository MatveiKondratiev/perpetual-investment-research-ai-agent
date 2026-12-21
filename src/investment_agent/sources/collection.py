"""Safe resolution of PDF references from the local source collection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from investment_agent.domain.documents import SourceDocument


class SourceCollectionError(ValueError):
    """A job references a source outside the permitted local collection."""


@dataclass(frozen=True, slots=True)
class SourceCollection:
    root: Path

    def resolve(self, document: SourceDocument) -> Path:
        root = self.root.resolve()
        candidate = (root / document.relative_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as error:
            raise SourceCollectionError("Document path escapes the source collection") from error
        if not candidate.is_file():
            raise SourceCollectionError(f"Document was not found: {document.relative_path}")
        if candidate.suffix.lower() != ".pdf":
            raise SourceCollectionError("Only PDF documents are accepted in the MVP")
        return candidate
