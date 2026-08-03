from app.services.chunking import chunk_document
from app.services.parsers import ParsedDocument, ParsedSection


def test_chunk_document_overlaps_previous_paragraph_when_configured() -> None:
    document = ParsedDocument(
        title="Doc",
        media_type="text/plain",
        sections=(
            ParsedSection(
                ordinal=0,
                text="alpha\n\nbeta\n\ngamma",
                heading="Section",
                heading_path=("Section",),
                page_number=3,
            ),
        ),
    )

    chunks = chunk_document(
        document,
        target_chars=10,
        max_chars=12,
        overlap_paragraphs=1,
    )

    assert [chunk.text for chunk in chunks] == ["alpha\n\nbeta", "beta\n\ngamma"]
    assert chunks[0].page_number == 3
    assert chunks[1].heading_path == ("Section",)
    assert chunks[0].start_offset == 0
    assert chunks[0].end_offset == 11
    assert chunks[1].start_offset == 7
    assert chunks[1].end_offset == 18


def test_chunk_document_preserves_section_ordinals_across_sections() -> None:
    document = ParsedDocument(
        title="Doc",
        media_type="text/plain",
        sections=(
            ParsedSection(
                ordinal=0,
                text="alpha",
            ),
            ParsedSection(
                ordinal=1,
                text="beta",
                heading_path=("Methods",),
                page_number=5,
            ),
        ),
    )

    chunks = chunk_document(document, target_chars=20, max_chars=25)

    assert [chunk.text for chunk in chunks] == ["alpha", "beta"]
    assert [chunk.ordinal for chunk in chunks] == [0, 1]
    assert [chunk.section_ordinal for chunk in chunks] == [0, 1]
    assert chunks[1].heading_path == ("Methods",)
    assert chunks[1].page_number == 5


def test_chunk_document_splits_one_oversized_pdf_page_at_semantic_boundaries() -> None:
    text = (
        "First sentence has evidence.\n"
        "Second sentence also has evidence.\n"
        "Third sentence finishes the page."
    )
    document = ParsedDocument(
        title="PDF page",
        media_type="application/pdf",
        sections=(
            ParsedSection(
                ordinal=0,
                text=text,
                page_number=1,
                heading_path=("Page 1",),
            ),
        ),
    )

    chunks = chunk_document(
        document,
        target_chars=30,
        max_chars=45,
        overlap_paragraphs=0,
    )

    assert len(chunks) == 3
    assert all(len(chunk.text) <= 45 for chunk in chunks)
    assert "".join(chunk.text for chunk in chunks) == text.replace("\n", "")
    assert text[chunks[1].start_offset : chunks[1].end_offset] == chunks[1].text


def test_chunk_document_hard_splits_oversized_text_without_boundaries() -> None:
    text = "x" * 61
    document = ParsedDocument(
        title="Dense page",
        media_type="application/pdf",
        sections=(ParsedSection(ordinal=0, text=text),),
    )

    chunks = chunk_document(
        document,
        target_chars=20,
        max_chars=25,
        overlap_paragraphs=0,
    )

    assert [len(chunk.text) for chunk in chunks] == [25, 25, 11]
    assert "".join(chunk.text for chunk in chunks) == text
