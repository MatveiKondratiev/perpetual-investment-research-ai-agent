"""Turn a source collection into bounded page-level evidence for an agent."""

from __future__ import annotations

from investment_agent.domain.documents import SourceDocument
from investment_agent.sources.collection import SourceCollection
from investment_agent.sources.pdf_extraction import ExtractedPage, PdfTextExtractor
from investment_agent.workflows.contracts import EvidenceFragment

MAX_EVIDENCE_PAGES = 60
MAX_CHARACTERS_PER_PAGE = 6_000
MAX_TOTAL_EVIDENCE_CHARACTERS = 30_000


class SourceEvidenceExtractor:
    """Extract only readable, page-addressable fragments within fixed bounds."""

    def __init__(self, collection: SourceCollection, pdf_extractor: PdfTextExtractor) -> None:
        self._collection = collection
        self._pdf_extractor = pdf_extractor

    def extract(self, documents: tuple[SourceDocument, ...]) -> tuple[EvidenceFragment, ...]:
        fragments: list[EvidenceFragment] = []
        total_characters = 0
        per_document_budget = max(1, MAX_TOTAL_EVIDENCE_CHARACTERS // len(documents))
        for document in documents:
            extracted = self._pdf_extractor.extract(self._collection.resolve(document))
            document_characters = 0
            pages = sorted(
                (page for page in extracted.pages if page.is_usable),
                key=lambda page: (-_relevance_score(document, page), page.page_number),
            )
            for page in pages:
                remaining = min(
                    MAX_TOTAL_EVIDENCE_CHARACTERS - total_characters,
                    per_document_budget - document_characters,
                )
                if remaining <= 0:
                    break
                text = page.text[: min(MAX_CHARACTERS_PER_PAGE, remaining)]
                fragments.append(
                    EvidenceFragment(
                        evidence_id=f"{document.source_id}:p{page.page_number}",
                        source_id=document.source_id,
                        kind=document.kind,
                        page_number=page.page_number,
                        text=text,
                    )
                )
                total_characters += len(text)
                document_characters += len(text)
                if len(fragments) >= MAX_EVIDENCE_PAGES:
                    return tuple(fragments)
        return tuple(fragments)


def _relevance_score(document: SourceDocument, page: ExtractedPage) -> int:
    """Prefer business/financial pages over covers, contents, and boilerplate."""

    text = page.text.lower()
    finance_terms = (
        "выручк",
        "прибыл",
        "ebitda",
        "денежн",
        "актив",
        "обязательств",
        "сегмент",
        "капитал",
        "дивиденд",
    )
    annual_terms = (
        "бизнес-модель",
        "стратег",
        "конкуренц",
        "рынок",
        "риски",
        "клиент",
        "ваканси",
    )
    score = sum(term in text for term in finance_terms) * 3
    if document.kind.value == "ANNUAL_REPORT":
        score += sum(term in text for term in annual_terms) * 2
    return score
