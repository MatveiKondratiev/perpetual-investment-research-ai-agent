from pathlib import Path

import pytest

from investment_agent.sources.pdf_extraction import (
    MIN_USABLE_PAGE_CHARACTERS,
    PdfExtractionError,
    PdfTextExtractor,
)


class FakePage:
    def __init__(self, text: str | None) -> None:
        self._text = text

    def extract_text(self) -> str | None:
        return self._text


class FakeReader:
    def __init__(
        self,
        pages: list[FakePage],
        encrypted: bool = False,
        empty_password_works: bool = False,
    ) -> None:
        self.pages = pages
        self.is_encrypted = encrypted
        self._empty_password_works = empty_password_works

    def decrypt(self, password: str) -> bool:
        return password == "" and self._empty_password_works


def source_file(tmp_path: Path) -> Path:
    path = tmp_path / "annual.pdf"
    path.write_bytes(b"not-a-real-pdf-but-hashable")
    return path


def test_extractor_keeps_page_numbers_and_marks_short_pages_unusable(tmp_path: Path) -> None:
    reader = FakeReader([FakePage("x" * MIN_USABLE_PAGE_CHARACTERS), FakePage("too short")])
    extractor = PdfTextExtractor(reader_factory=lambda _: reader)

    result = extractor.extract(source_file(tmp_path))

    assert result.page_count == 2
    assert result.usable_page_count == 1
    assert result.pages[0].page_number == 1
    assert result.pages[0].is_usable is True
    assert result.pages[1].page_number == 2
    assert result.pages[1].is_usable is False
    assert len(result.sha256) == 64


def test_extractor_refuses_a_document_with_no_usable_text(tmp_path: Path) -> None:
    extractor = PdfTextExtractor(reader_factory=lambda _: FakeReader([FakePage(None), FakePage("short")]))

    with pytest.raises(PdfExtractionError, match="no readable text"):
        extractor.extract(source_file(tmp_path))


def test_extractor_treats_broken_character_encoding_as_unusable(tmp_path: Path) -> None:
    broken_text = "\ufffd" * MIN_USABLE_PAGE_CHARACTERS
    extractor = PdfTextExtractor(reader_factory=lambda _: FakeReader([FakePage(broken_text)]))

    with pytest.raises(PdfExtractionError, match="no readable text"):
        extractor.extract(source_file(tmp_path))


def test_extractor_refuses_an_encrypted_document(tmp_path: Path) -> None:
    extractor = PdfTextExtractor(reader_factory=lambda _: FakeReader([], encrypted=True))

    with pytest.raises(PdfExtractionError, match="Encrypted"):
        extractor.extract(source_file(tmp_path))


def test_extractor_accepts_an_empty_password_protected_pdf(tmp_path: Path) -> None:
    reader = FakeReader(
        [FakePage("x" * MIN_USABLE_PAGE_CHARACTERS)],
        encrypted=True,
        empty_password_works=True,
    )
    result = PdfTextExtractor(reader_factory=lambda _: reader).extract(source_file(tmp_path))

    assert result.usable_page_count == 1
