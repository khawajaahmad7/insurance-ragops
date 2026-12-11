import pytest
from common.schemas import (
    Chunk,
    GenerateRequest,
    QueryRequest,
    RetrieveRequest,
    Usage,
)
from pydantic import ValidationError


def test_query_request_defaults():
    request = QueryRequest(question="What is covered?")
    assert request.use_cache is True
    assert request.top_k is None


def test_query_request_rejects_empty_question_and_bad_top_k():
    with pytest.raises(ValidationError):
        QueryRequest(question="")
    with pytest.raises(ValidationError):
        QueryRequest(question="ok", top_k=0)
    with pytest.raises(ValidationError):
        QueryRequest(question="ok", top_k=51)


def test_generate_request_defaults():
    request = GenerateRequest(query="q")
    assert request.contexts == []
    assert request.use_cache is True


def test_chunk_defaults_and_usage():
    chunk = Chunk(id="1", text="hello")
    assert chunk.score == 0.0
    assert chunk.metadata == {}
    assert Usage().total_tokens == 0


def test_retrieve_request_requires_query():
    with pytest.raises(ValidationError):
        RetrieveRequest(query="")
