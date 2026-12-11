from common.chunking import (
    _chunk_with_offsets,
    chunk_pages,
    chunk_text,
    clean_text,
    count_tokens,
    is_heading,
)


def test_clean_text_removes_page_numbers_and_control_characters():
    raw = "Policy\nPage 3 of 10\n12\nCoverage\x00 applies.\n\n\n\nDetails"
    cleaned = clean_text(raw)
    assert "Page 3 of 10" not in cleaned
    assert "\x00" not in cleaned
    assert "Coverage applies." in cleaned


def test_count_tokens_is_positive_and_monotonic():
    short = count_tokens("motor insurance")
    longer = count_tokens("motor insurance covers flood and theft")
    assert short > 0
    assert longer > short


def test_chunk_text_respects_chunk_size():
    text = " ".join(f"token{i}" for i in range(4000))
    chunks = chunk_text(text, chunk_size=128, overlap=16)
    assert len(chunks) > 1
    assert all(count_tokens(chunk) <= 140 for chunk in chunks)
    assert all(chunk.strip() for chunk in chunks)


def test_overlap_is_applied():
    text = " ".join(f"w{i}" for i in range(1000))
    chunks = chunk_text(text, chunk_size=100, overlap=50)
    assert len(chunks) >= 2
    first = set(chunks[0].split())
    second = set(chunks[1].split())
    assert first & second, "consecutive chunks should share overlap tokens"


def test_chunk_with_offsets_returns_offsets_within_text():
    text = "header\n" + ("alpha beta gamma delta " * 200)
    pieces = _chunk_with_offsets(text, chunk_size=64, overlap=8)
    assert pieces
    for piece, offset in pieces:
        assert 0 <= offset < len(text)
        assert piece.strip()


def test_chunk_pages_carries_page_and_section():
    pages = [
        (1, "MOTOR INSURANCE POLICY\n\nSection 1: Eligibility\nPrivate cars are eligible. " + "word " * 200),
        (2, "Section 2: Exclusions\nThe policy does not cover war. " + "more " * 200),
    ]
    chunks = chunk_pages(pages, chunk_size=96, overlap=16)
    assert chunks
    assert chunks[0].page == 1
    assert any("Section 1" in chunk.section for chunk in chunks if chunk.page == 1)
    assert any(chunk.page == 2 for chunk in chunks)
    assert all(chunk.text for chunk in chunks)


def test_heading_detection():
    assert is_heading("Section 1: Eligibility")
    assert is_heading("MOTOR INSURANCE POLICY")
    assert is_heading("1.2 Exclusions")
    assert not is_heading("This is a normal sentence that ends with a period.")


def test_empty_document_produces_no_chunks():
    assert chunk_pages([(1, "   \n  ")]) == []
    assert chunk_text("") == []
