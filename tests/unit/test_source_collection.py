from pathlib import Path

import pytest

from investment_agent.domain.documents import DocumentKind, SourceDocument
from investment_agent.sources.collection import SourceCollection, SourceCollectionError


def document(relative_path: str) -> SourceDocument:
    return SourceDocument("annual-2025", DocumentKind.ANNUAL_REPORT, relative_path)


def test_collection_resolves_a_pdf_below_its_root(tmp_path: Path) -> None:
    source = tmp_path / "HeadHunter" / "annual.pdf"
    source.parent.mkdir()
    source.write_bytes(b"pdf")

    resolved = SourceCollection(tmp_path).resolve(document("HeadHunter/annual.pdf"))

    assert resolved == source


def test_collection_refuses_a_missing_or_non_pdf_document(tmp_path: Path) -> None:
    with pytest.raises(SourceCollectionError, match="not found"):
        SourceCollection(tmp_path).resolve(document("HeadHunter/missing.pdf"))

    text_file = tmp_path / "note.txt"
    text_file.write_text("not a PDF")
    with pytest.raises(SourceCollectionError, match="Only PDF"):
        SourceCollection(tmp_path).resolve(document("note.txt"))
