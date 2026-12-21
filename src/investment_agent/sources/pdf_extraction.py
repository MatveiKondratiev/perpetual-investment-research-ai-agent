"""Page-level PDF text extraction with an explicit quality boundary.

The workflow may use a page only when its text is readable enough to cite. OCR
is intentionally a later adapter: an unreadable PDF must not silently produce
invented evidence or be treated as a successful extraction.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pypdf import PdfReader

MIN_USABLE_PAGE_CHARACTERS = 40
MAX_REPLACEMENT_CHARACTER_RATIO = 0.01


class PdfExtractionError(ValueError):
    """The source cannot safely provide page-level evidence."""


class _PdfPage(Protocol):
    def extract_text(self) -> str | None: ...


class _PdfReader(Protocol):
    pages: list[_PdfPage]
    is_encrypted: bool

    def decrypt(self, password: str) -> object: ...


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    page_number: int
    text: str
    is_usable: bool


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    sha256: str
    page_count: int
    usable_page_count: int
    pages: tuple[ExtractedPage, ...]

    @property
    def usable_ratio(self) -> float:
        return self.usable_page_count / self.page_count if self.page_count else 0.0


class PdfTextExtractor:
    def __init__(self, reader_factory: Callable[[str], _PdfReader] = PdfReader) -> None:
        self._reader_factory = reader_factory

    def extract(self, source_path: Path) -> ExtractedDocument:
        if not source_path.is_file():
            raise PdfExtractionError(f"PDF source was not found: {source_path.name}")

        reader = self._reader_factory(str(source_path))
        # Many issuer PDFs are marked encrypted while allowing an empty user
        # password. Try that non-secret path once; never guess or store a
        # password in the service.
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfExtractionError("Encrypted PDF requires a user-provided readable copy")

        pages = tuple(
            self._extract_page(page_number, page)
            for page_number, page in enumerate(reader.pages, start=1)
        )
        usable_page_count = sum(page.is_usable for page in pages)
        if usable_page_count == 0:
            raise PdfExtractionError(
                "PDF has no readable text. The workflow must request an OCR-readable copy "
                "or use the OCR fallback."
            )

        return ExtractedDocument(
            sha256=_sha256(source_path),
            page_count=len(pages),
            usable_page_count=usable_page_count,
            pages=pages,
        )

    @staticmethod
    def _extract_page(page_number: int, page: _PdfPage) -> ExtractedPage:
        # Keep a page boundary: later evidence IDs will include this page number.
        text = (page.extract_text() or "").strip()
        replacement_ratio = text.count("\ufffd") / len(text) if text else 0.0
        return ExtractedPage(
            page_number=page_number,
            text=text,
            is_usable=(
                len(text) >= MIN_USABLE_PAGE_CHARACTERS
                and replacement_ratio <= MAX_REPLACEMENT_CHARACTER_RATIO
            ),
        )


def _sha256(source_path: Path) -> str:
    digest = hashlib.sha256()
    with source_path.open("rb") as source_file:
        for chunk in iter(lambda: source_file.read(1_048_576), b""):
            digest.update(chunk)
    return digest.hexdigest()
