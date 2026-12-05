"""切分：偏移必须能还原原文（证据链的地基）。"""

from __future__ import annotations

import pytest

from app.ingest.chunker import chunk_document


def test_offsets_reconstruct_original_text() -> None:
    text = "".join(chr(65 + (i % 26)) for i in range(1200))
    chunks = chunk_document("cand-test", text, max_chars=500, overlap_chars=50)

    assert len(chunks) == 3
    for chunk in chunks:
        assert text[chunk.start_offset : chunk.end_offset] == chunk.text
        assert chunk.length == chunk.end_offset - chunk.start_offset
        assert chunk.chunk_id == f"cand-test-c{chunk.index}"


def test_chunks_have_overlap() -> None:
    text = "".join(chr(65 + (i % 26)) for i in range(1200))
    chunks = chunk_document("cand-test", text, max_chars=500, overlap_chars=50)
    tail = chunks[0].text[-50:]
    head = chunks[1].text[:50]
    assert tail == head


def test_covers_entire_document() -> None:
    text = "".join(chr(97 + (i % 26)) for i in range(950))
    chunks = chunk_document("cand-test", text, max_chars=400, overlap_chars=40)
    assert chunks[0].start_offset == 0
    assert chunks[-1].end_offset == len(text)


def test_empty_text_returns_no_chunks() -> None:
    assert chunk_document("cand-test", "   \n  ") == []


def test_invalid_overlap_raises() -> None:
    with pytest.raises(ValueError):
        chunk_document("cand-test", "abc", max_chars=100, overlap_chars=100)


def test_chunk_id_matches_evidence_pattern() -> None:
    import re

    chunks = chunk_document("cand-abc123", "hello world " * 100, max_chars=200, overlap_chars=20)
    pattern = re.compile(r"^(cand|job)-[A-Za-z0-9_-]{1,80}$")
    assert chunks
    for chunk in chunks:
        assert pattern.match(chunk.chunk_id), chunk.chunk_id
