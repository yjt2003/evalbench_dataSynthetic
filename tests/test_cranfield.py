import pytest

from retrieval import cranfield


def test_cranfield_text_and_query_numbering():
    docs = ".I 42\n.T\nSome title\n.A\nnot indexed\n.B\ncitation\n.W\nAn abstract\n"
    assert dict(cranfield.records(docs)) == {"42": "Some title An abstract"}
    questions = ".I 001\r\n.W\r\nQuery one\r\n.I 003\r\n.W\r\nQuery two"
    assert dict(cranfield.records(questions, queries=True)) == {"1": "Query one", "2": "Query two"}


def test_archive_must_match_before_reading(tmp_path):
    archive = tmp_path / "input.tar.gz"
    archive.write_bytes(b"not the collection")
    with pytest.raises(ValueError, match="digest"):
        cranfield.convert(archive, tmp_path / "output")
    assert not (tmp_path / "output").exists()
    with pytest.raises(FileExistsError):
        cranfield.convert(archive, tmp_path)
