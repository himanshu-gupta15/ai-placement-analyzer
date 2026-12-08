"""Text extraction, normalization, sectioning and evidence location on real files."""

from __future__ import annotations

import io

import docx
import pymupdf
import pytest

from app.core.errors import ErrorCode
from app.documents.errors import DocumentExtractionError
from app.documents.evidence import EvidenceIndex
from app.documents.extract import extract_document, probe_document
from app.documents.normalize import normalize_pages, normalize_text
from app.documents.ocr import NoOcr
from app.documents.pdf import order_blocks
from app.documents.sections import split_sections
from app.documents.types import PageText
from app.documents.validation import FileType
from app.models.enums import SectionType
from tests.conftest import make_settings
from tests.document_fixtures import fixture_bytes

SETTINGS = make_settings()


def _extract(name: str, **overrides: object):
    file_type = FileType.PDF if name.endswith(".pdf") else FileType.DOCX
    settings = make_settings(**overrides) if overrides else SETTINGS
    return extract_document(fixture_bytes(name), file_type, settings, NoOcr())


def _failure(name: str, **overrides: object) -> ErrorCode:
    with pytest.raises(DocumentExtractionError) as exc_info:
        _extract(name, **overrides)
    return exc_info.value.code


def _section_types(name: str) -> list[SectionType]:
    extracted = _extract(name)
    text = normalize_pages(extracted.pages).text
    return [s.section_type for s in split_sections(text, extracted.heading_hints)]


def _pdf(pages: list[str]) -> bytes:
    library = pymupdf
    document = library.open()
    for text in pages:
        page = document.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), text, fontsize=9)
    data: bytes = document.tobytes()
    document.close()
    return data


# --- PDF -------------------------------------------------------------------------


def test_standard_pdf_extracts_every_line_in_reading_order() -> None:
    extracted = _extract("resume_standard.pdf")
    assert extracted.page_count == 1
    assert extracted.pages[0].number == 1
    text = normalize_pages(extracted.pages).text
    assert text.startswith("Priya Raman\npriya.raman@example.com")
    for line in [
        "B.Tech in Computer Science, Northfield Institute of Technology, 2021 - 2025, CGPA: 8.7/10",
        "• Built a FastAPI service that cut report generation time by 40%",
        "AWS Certified Cloud Practitioner (2024)",
    ]:
        assert line in text
    assert text.index("Education") < text.index("Experience") < text.index("Projects")
    assert extracted.warnings == []


def test_two_column_pdf_reads_header_then_left_then_right_column() -> None:
    text = normalize_pages(_extract("resume_two_column.pdf").pages).text
    name, skills, education, work = (
        text.index("Priya Raman"),
        text.index("Skills"),
        text.index("Education"),
        text.index("Work Experience"),
    )
    assert name < skills < education < work
    # Lines of the right column are not interleaved with the left column.
    assert text.index("Certified Kubernetes Administrator") < education


def test_order_blocks_handles_columns_and_full_width_blocks() -> None:
    blocks = [
        (300.0, 120.0, 580.0, 140.0, "right top"),
        (20.0, 20.0, 580.0, 60.0, "header"),
        (20.0, 120.0, 280.0, 140.0, "left top"),
        (20.0, 160.0, 280.0, 180.0, "left bottom"),
        (300.0, 160.0, 580.0, 180.0, "right bottom"),
    ]
    ordered = [b[4] for b in order_blocks(blocks, page_width=600.0)]
    assert ordered == ["header", "left top", "left bottom", "right top", "right bottom"]


def test_multipage_pdf_keeps_page_numbers_and_reports_blank_page() -> None:
    extracted = _extract("resume_multipage.pdf")
    assert extracted.page_count == 3
    assert [p.number for p in extracted.pages] == [1, 2, 3]
    assert extracted.pages[1].is_empty
    assert extracted.metadata["empty_pages"] == [2]
    assert "empty_pages" in extracted.warnings
    normalized = normalize_pages(extracted.pages)
    assert [s.number for s in normalized.page_spans] == [1, 3]
    index = EvidenceIndex(normalized)
    first = index.locate("Led weekly lab sessions on data structures for 60 students")
    third = index.locate("AWS Certified Cloud Practitioner (2024)")
    assert first is not None and first.page == 1
    assert third is not None and third.page == 3


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("resume_scanned.pdf", ErrorCode.OCR_REQUIRED),
        ("resume_encrypted.pdf", ErrorCode.DOCUMENT_ENCRYPTED),
        ("resume_corrupted.pdf", ErrorCode.DOCUMENT_CORRUPTED),
        ("blank.pdf", ErrorCode.NO_TEXT_FOUND),
        ("empty.docx", ErrorCode.NO_TEXT_FOUND),
    ],
)
def test_unusable_documents_fail_with_clear_codes(name: str, code: ErrorCode) -> None:
    assert _failure(name) is code


def test_scanned_page_uses_ocr_when_an_engine_is_configured() -> None:
    class FakeOcr:
        name = "fake-ocr"
        enabled = True

        def __init__(self) -> None:
            self.pages: list[int] = []

        def recognize(self, png: bytes, *, page_number: int) -> str:
            assert png.startswith(b"\x89PNG")
            self.pages.append(page_number)
            return "Priya Raman\nPython developer with five years of experience in data systems"

    ocr = FakeOcr()
    extracted = extract_document(fixture_bytes("resume_scanned.pdf"), FileType.PDF, SETTINGS, ocr)
    assert ocr.pages == [1]
    assert extracted.pages[0].ocr_applied
    assert extracted.metadata["ocr_pages"] == [1]


@pytest.mark.parametrize(
    "data",
    [b"%PDF-1.7\n", b"%PDF-1.4\n" + b"\x00\xff" * 500, b"%PDF-" + b"garbage " * 100],
)
def test_garbage_after_pdf_magic_is_corrupted(data: bytes) -> None:
    with pytest.raises(DocumentExtractionError) as exc_info:
        extract_document(data, FileType.PDF, SETTINGS, NoOcr())
    assert exc_info.value.code in {ErrorCode.DOCUMENT_CORRUPTED, ErrorCode.NO_TEXT_FOUND}


def test_too_many_pages_is_rejected_at_probe_and_extraction() -> None:
    data = _pdf(["Experience with Python and PostgreSQL in production systems."] * 6)
    settings = make_settings(document_max_pages=5)
    for call in (
        lambda: probe_document(data, FileType.PDF, settings),
        lambda: extract_document(data, FileType.PDF, settings, NoOcr()),
    ):
        with pytest.raises(DocumentExtractionError) as exc_info:
            call()
        assert exc_info.value.code is ErrorCode.DOCUMENT_TOO_LONG


def test_too_much_text_is_rejected() -> None:
    page = "Distributed systems engineer building data platforms. " * 60
    data = _pdf([page] * 4)
    with pytest.raises(DocumentExtractionError) as exc_info:
        extract_document(data, FileType.PDF, make_settings(document_max_text_chars=5000), NoOcr())
    assert exc_info.value.code is ErrorCode.DOCUMENT_TOO_LONG


def test_probe_returns_page_count() -> None:
    assert probe_document(fixture_bytes("resume_multipage.pdf"), FileType.PDF, SETTINGS) == 3
    assert probe_document(fixture_bytes("resume_template.docx"), FileType.DOCX, SETTINGS) is None


# --- DOCX ------------------------------------------------------------------------


def test_docx_template_reads_header_content_controls_text_boxes_and_tables() -> None:
    extracted = _extract("resume_template.docx")
    text = extracted.raw_text
    assert text.startswith("Arjun Mehta | arjun.mehta@example.com")  # page header
    assert "Aspiring data engineer who enjoys building reliable pipelines." in text  # sdt
    assert text.count("Open to relocation") == 1  # text box, fallback copy skipped
    assert "Languages | Python, SQL, R" in text  # table row
    assert "Data | Airflow, dbt, Snowflake, Pandas" in text  # merged cell not duplicated
    assert "• Built Airflow DAGs loading 2M rows per day into Snowflake" in text  # list style
    assert "Education" in extracted.heading_hints
    assert "Arjun Mehta" not in extracted.heading_hints  # Title style is not a section


def test_docx_with_letter_spaced_headings_is_sectioned() -> None:
    assert _section_types("resume_unusual.docx") == [
        SectionType.CONTACT,
        SectionType.EXPERIENCE,
        SectionType.SKILLS,
    ]


@pytest.mark.parametrize(
    "data",
    [
        b"PK\x03\x04" + b"\x00" * 100,
        fixture_bytes("resume_template.docx")[:2000],  # truncated archive
    ],
)
def test_malformed_docx_is_corrupted(data: bytes) -> None:
    with pytest.raises(DocumentExtractionError) as exc_info:
        extract_document(data, FileType.DOCX, SETTINGS, NoOcr())
    assert exc_info.value.code is ErrorCode.DOCUMENT_CORRUPTED


def test_long_docx_is_rejected() -> None:
    document = docx.Document()
    for _ in range(400):
        document.add_paragraph("Built and operated data pipelines for analytics teams. " * 3)
    buffer = io.BytesIO()
    document.save(buffer)
    with pytest.raises(DocumentExtractionError) as exc_info:
        extract_document(
            buffer.getvalue(), FileType.DOCX, make_settings(document_max_text_chars=10_000), NoOcr()
        )
    assert exc_info.value.code is ErrorCode.DOCUMENT_TOO_LONG


# --- sections --------------------------------------------------------------------


def test_sections_of_standard_resume() -> None:
    assert _section_types("resume_standard.pdf") == [
        SectionType.CONTACT,
        SectionType.SUMMARY,
        SectionType.EDUCATION,
        SectionType.EXPERIENCE,
        SectionType.PROJECTS,
        SectionType.SKILLS,
        SectionType.CERTIFICATIONS,
        SectionType.ACHIEVEMENTS,
    ]


def test_section_offsets_point_into_the_text() -> None:
    text = normalize_pages(_extract("resume_standard.pdf").pages).text
    for section in split_sections(text):
        assert text[section.char_start : section.char_end] == section.content


def test_heading_variants_and_inline_labels() -> None:
    text = (
        "Jane Doe\njane@example.com\n"
        "ACADEMIC QUALIFICATIONS\nB.Sc. Physics, 2020\n"
        "Internships:\nData Intern at Acme\n"
        "Skills: Python, Rust\n"
        "Languages: English, Hindi\n"
    )
    types = [s.section_type for s in split_sections(text)]
    assert types == [
        SectionType.CONTACT,
        SectionType.EDUCATION,
        SectionType.EXPERIENCE,
        SectionType.SKILLS,
    ]


def test_sentence_that_mentions_a_heading_word_is_not_a_heading() -> None:
    text = "Summary\nI have experience in building education platforms for schools."
    assert [s.section_type for s in split_sections(text)] == [SectionType.SUMMARY]


def test_document_without_headings_is_one_section() -> None:
    sections = split_sections("Just a short paragraph about me and my interests in software.")
    assert len(sections) == 1


# --- normalization ---------------------------------------------------------------


def test_normalize_text_repairs_pdf_artefacts_without_dropping_words() -> None:
    raw = (
        "e\ufb03cient\u00a0design\r\n\u25aa built  APIs\n\uf0b7 tested\n"
        "micro-\nservices\u200b\n\n\n\nEnd"
    )
    assert normalize_text(raw) == "efficient design\n• built APIs\n• tested\nmicroservices\n\nEnd"


def test_normalize_pages_tracks_page_spans() -> None:
    document = normalize_pages(
        [PageText(1, "First page"), PageText(2, "   "), PageText(3, "Third page")]
    )
    assert document.text == "First page\n\nThird page"
    assert document.page_at(0) == 1
    assert document.page_at(document.text.index("Third")) == 3


# --- evidence --------------------------------------------------------------------


def _index(text: str) -> EvidenceIndex:
    return EvidenceIndex(normalize_pages([PageText(1, text)]))


def test_evidence_exact_folded_and_elided_quotes() -> None:
    index = _index(
        "Built a FastAPI service\nthat cut report time by 40%\n• Wrote tests with pytest"
    )
    assert index.locate("Built a FastAPI service") is not None
    assert index.locate("built a fastapi SERVICE that cut report time") is not None
    assert index.locate("• wrote tests with pytest") is not None
    assert index.locate("Built a FastAPI ... by 40%") is not None
    located = index.locate("Wrote tests with pytest")
    assert located is not None
    assert index.text_at(located) == "Wrote tests with pytest"
    assert located.page == 1


@pytest.mark.parametrize(
    "quote",
    [None, "", "  ", "x", "Led a team of 50 engineers", "by 40% ... Built a FastAPI service"],
)
def test_invented_or_unusable_quotes_are_not_located(quote: str | None) -> None:
    index = _index("Built a FastAPI service\nthat cut report time by 40%")
    assert index.locate(quote) is None


def test_contains_is_case_and_whitespace_insensitive() -> None:
    index = _index("Tools: Docker,  Kubernetes\nPostgreSQL")
    assert index.contains("kubernetes")
    assert index.contains("DOCKER, kubernetes")
    assert not index.contains("Terraform")
