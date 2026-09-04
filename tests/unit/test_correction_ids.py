"""Correction IDs: deterministic, anonymous, collision-resistant enough."""

from grammar_checker.correction_ids import correction_id, full_text_fingerprint

SECRET = b"unit-test-secret"


def test_id_is_24_hex() -> None:
    cid = correction_id(SECRET, "fp", "seg-0001", 0, "teh", "the")
    assert len(cid) == 24
    assert all(c in "0123456789abcdef" for c in cid)


def test_deterministic_for_same_inputs() -> None:
    args = (SECRET, "fp", "seg-0002", 1, "recieve", "receive")
    assert correction_id(*args) == correction_id(*args)


def test_different_occurrence_or_segment_differ() -> None:
    base = correction_id(SECRET, "fp", "seg-0001", 0, "teh", "the")
    assert correction_id(SECRET, "fp", "seg-0001", 1, "teh", "the") != base
    assert correction_id(SECRET, "fp", "seg-0002", 0, "teh", "the") != base


def test_different_secret_differ() -> None:
    assert correction_id(SECRET, "fp", "seg-0001", 0, "teh", "the") != correction_id(
        b"other", "fp", "seg-0001", 0, "teh", "the"
    )


def test_fingerprint_is_sha256_hex() -> None:
    fp = full_text_fingerprint("hello")
    assert len(fp) == 64
    assert fp == full_text_fingerprint("hello")
    assert fp != full_text_fingerprint("hellO")
