from pathlib import Path

from investment_agent.domain.documents import DocumentKind, SourceDocument
from investment_agent.sources.collection import SourceCollection
from investment_agent.sources.evidence import (
    MAX_CHARACTERS_PER_PAGE,
    MAX_TOTAL_EVIDENCE_CHARACTERS,
    EvidenceFragment,
    SourceEvidenceExtractor,
)
from investment_agent.sources.pdf_extraction import ExtractedDocument, ExtractedPage


class FakePdfExtractor:
    def extract(self, _: Path) -> ExtractedDocument:
        return ExtractedDocument(
            sha256="a" * 64,
            page_count=3,
            usable_page_count=2,
            pages=(
                ExtractedPage(1, "first page", True),
                ExtractedPage(2, "unusable", False),
                ExtractedPage(3, "x" * (MAX_CHARACTERS_PER_PAGE + 10), True),
            ),
        )


class LargeFakePdfExtractor:
    def extract(self, _: Path) -> ExtractedDocument:
        return ExtractedDocument(
            sha256="b" * 64,
            page_count=1,
            usable_page_count=1,
            pages=(ExtractedPage(1, "x" * MAX_TOTAL_EVIDENCE_CHARACTERS, True),),
        )


class RankedFakePdfExtractor:
    def extract(self, _: Path) -> ExtractedDocument:
        return ExtractedDocument(
            sha256="c" * 64,
            page_count=2,
            usable_page_count=2,
            pages=(
                ExtractedPage(1, "Титульная страница и оглавление" * 3, True),
                ExtractedPage(2, "Выручка и чистая прибыль, денежные средства" * 3, True),
            ),
        )


def test_evidence_extractor_keeps_source_and_page_references(tmp_path: Path) -> None:
    source = tmp_path / "HeadHunter" / "annual.pdf"
    source.parent.mkdir()
    source.write_bytes(b"pdf")
    document = SourceDocument("annual-2025", DocumentKind.ANNUAL_REPORT, "HeadHunter/annual.pdf")

    evidence = SourceEvidenceExtractor(SourceCollection(tmp_path), FakePdfExtractor()).extract((document,))

    assert evidence[0] == EvidenceFragment(
        evidence_id="annual-2025:p1",
        source_id="annual-2025",
        kind=DocumentKind.ANNUAL_REPORT,
        page_number=1,
        text="first page",
    )
    assert len(evidence) == 2
    assert len(evidence[1].text) == MAX_CHARACTERS_PER_PAGE


def test_evidence_extractor_enforces_a_total_prompt_budget(tmp_path: Path) -> None:
    source = tmp_path / "annual.pdf"
    source.write_bytes(b"pdf")
    document = SourceDocument("annual-2025", DocumentKind.ANNUAL_REPORT, "annual.pdf")

    evidence = SourceEvidenceExtractor(SourceCollection(tmp_path), FakePdfExtractor()).extract((document,))

    assert sum(len(fragment.text) for fragment in evidence) <= MAX_TOTAL_EVIDENCE_CHARACTERS


def test_evidence_budget_reserves_space_for_each_submitted_document(tmp_path: Path) -> None:
    for name in ("annual.pdf", "ifrs.pdf"):
        (tmp_path / name).write_bytes(b"pdf")
    documents = (
        SourceDocument("annual", DocumentKind.ANNUAL_REPORT, "annual.pdf"),
        SourceDocument("ifrs", DocumentKind.IFRS_STATEMENTS, "ifrs.pdf"),
    )

    evidence = SourceEvidenceExtractor(SourceCollection(tmp_path), LargeFakePdfExtractor()).extract(documents)

    assert {fragment.source_id for fragment in evidence} == {"annual", "ifrs"}
    assert sum(len(fragment.text) for fragment in evidence) == 2 * MAX_CHARACTERS_PER_PAGE


def test_evidence_extractor_prefers_a_financial_page_over_front_matter(tmp_path: Path) -> None:
    source = tmp_path / "ifrs.pdf"
    source.write_bytes(b"pdf")
    document = SourceDocument("ifrs", DocumentKind.IFRS_STATEMENTS, "ifrs.pdf")

    evidence = SourceEvidenceExtractor(SourceCollection(tmp_path), RankedFakePdfExtractor()).extract((document,))

    assert evidence[0].evidence_id == "ifrs:p2"
