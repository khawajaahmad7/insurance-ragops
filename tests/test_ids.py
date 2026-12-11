import uuid

from common.ids import (
    chunk_point_id,
    doc_id_for,
    job_id,
    normalize_source,
    sha256_text,
)


def test_normalize_source_handles_separators_and_case():
    assert normalize_source("Data\\Sample\\Motor.PDF") == "data/sample/motor.pdf"
    assert normalize_source("./data//sample/a.txt") == "data/sample/a.txt"


def test_doc_id_is_deterministic_and_path_aware():
    first = doc_id_for("data/sample/motor.pdf")
    second = doc_id_for("data\\sample\\motor.pdf")
    other = doc_id_for("data/sample/home.pdf")
    assert first == second
    assert first != other
    uuid.UUID(first)  # must be a valid UUID for Qdrant


def test_chunk_point_id_changes_with_index_and_text():
    doc = doc_id_for("a.txt")
    base = chunk_point_id(doc, 0, "text")
    assert base == chunk_point_id(doc, 0, "text")
    assert base != chunk_point_id(doc, 1, "text")
    assert base != chunk_point_id(doc, 0, "different")
    assert sha256_text("abc") == sha256_text("abc")


def test_job_ids_are_unique():
    assert len({job_id() for _ in range(50)}) == 50
