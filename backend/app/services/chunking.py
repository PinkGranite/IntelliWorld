from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .parsers import ParsedDocument, ParsedSection


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    ordinal: int
    section_ordinal: int
    text: str
    start_offset: int
    end_offset: int
    page_number: int | None
    heading_path: tuple[str, ...]


def chunk_document(
    document: ParsedDocument,
    *,
    target_chars: int = 6_000,
    max_chars: int = 9_000,
    overlap_paragraphs: int = 1,
) -> tuple[DocumentChunk, ...]:
    if target_chars <= 0 or max_chars < target_chars:
        raise ValueError("chunk sizes must be positive and max_chars >= target_chars")
    if overlap_paragraphs < 0:
        raise ValueError("overlap_paragraphs cannot be negative")
    result: list[DocumentChunk] = []
    for section in document.sections:
        for text, start, end in _chunk_section(
            section,
            target_chars=target_chars,
            max_chars=max_chars,
            overlap_paragraphs=overlap_paragraphs,
        ):
            result.append(
                DocumentChunk(
                    ordinal=len(result),
                    section_ordinal=section.ordinal,
                    text=text,
                    start_offset=start,
                    end_offset=end,
                    page_number=section.page_number,
                    heading_path=section.heading_path,
                )
            )
    return tuple(result)


def _chunk_section(
    section: ParsedSection,
    *,
    target_chars: int,
    max_chars: int,
    overlap_paragraphs: int,
) -> Iterable[tuple[str, int, int]]:
    paragraphs = _paragraphs_with_offsets(section.text)
    if not paragraphs:
        return
    start_index = 0
    while start_index < len(paragraphs):
        paragraph_text, paragraph_start, _paragraph_end = paragraphs[start_index]
        if len(paragraph_text) > max_chars:
            yield from _split_oversized_text(
                paragraph_text,
                source_start=paragraph_start,
                target_chars=target_chars,
                max_chars=max_chars,
            )
            start_index += 1
            continue
        chosen_end = start_index
        chunk_start = paragraphs[start_index][1]
        chunk_end = chunk_start
        while chosen_end < len(paragraphs):
            candidate_end = paragraphs[chosen_end][2]
            candidate_size = candidate_end - chunk_start
            if chosen_end > start_index and candidate_size > max_chars:
                break
            chunk_end = candidate_end
            chosen_end += 1
            if candidate_size >= target_chars:
                break
        text = section.text[chunk_start:chunk_end].strip()
        leading = len(section.text[chunk_start:chunk_end]) - len(
            section.text[chunk_start:chunk_end].lstrip()
        )
        trailing = len(section.text[chunk_start:chunk_end]) - len(
            section.text[chunk_start:chunk_end].rstrip()
        )
        yield text, chunk_start + leading, chunk_end - trailing
        if chosen_end >= len(paragraphs):
            break
        next_start = max(start_index + 1, chosen_end - overlap_paragraphs)
        start_index = next_start


def _split_oversized_text(
    text: str,
    *,
    source_start: int,
    target_chars: int,
    max_chars: int,
) -> Iterable[tuple[str, int, int]]:
    cursor = 0
    semantic_boundary = re.compile(r"\n+|(?<=[.!?。！？])\s+")
    while len(text) - cursor > max_chars:
        target = cursor + target_chars
        limit = min(cursor + max_chars, len(text))
        match = semantic_boundary.search(text, target, limit)
        if match is not None:
            boundary = match.end()
        else:
            earlier = list(semantic_boundary.finditer(text, cursor + 1, target))
            if earlier:
                boundary = earlier[-1].end()
            else:
                whitespace = max(
                    text.rfind(" ", target, limit),
                    text.rfind("\t", target, limit),
                )
                boundary = whitespace + 1 if whitespace >= target else limit
        yield _trimmed_slice(text, cursor, boundary, source_start)
        cursor = boundary
    if cursor < len(text):
        yield _trimmed_slice(text, cursor, len(text), source_start)


def _trimmed_slice(
    text: str, start: int, end: int, source_start: int
) -> tuple[str, int, int]:
    raw = text[start:end]
    leading = len(raw) - len(raw.lstrip())
    trailing = len(raw) - len(raw.rstrip())
    trimmed_start = start + leading
    trimmed_end = end - trailing
    return (
        text[trimmed_start:trimmed_end],
        source_start + trimmed_start,
        source_start + trimmed_end,
    )


def _paragraphs_with_offsets(text: str) -> list[tuple[str, int, int]]:
    result: list[tuple[str, int, int]] = []
    boundary = re.compile(r"\n[ \t]*\n+")
    start = 0
    for match in boundary.finditer(text):
        _append_trimmed_paragraph(result, text, start, match.start())
        start = match.end()
    _append_trimmed_paragraph(result, text, start, len(text))
    return result


def _append_trimmed_paragraph(
    result: list[tuple[str, int, int]], text: str, start: int, end: int
) -> None:
    raw = text[start:end]
    if not raw.strip():
        return
    leading = len(raw) - len(raw.lstrip())
    trailing = len(raw) - len(raw.rstrip())
    paragraph_start = start + leading
    paragraph_end = end - trailing
    result.append((text[paragraph_start:paragraph_end], paragraph_start, paragraph_end))
