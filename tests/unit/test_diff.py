"""Local diff: offsets are computed here, never trusted from a model."""

import pytest

from grammar_checker.text.diff import RawEdit, apply_edits, change_ratio, diff_segment


def test_simple_word_replacement() -> None:
    edits = diff_segment("Teh cat sat.", "The cat sat.")
    assert len(edits) == 1
    edit = edits[0]
    assert edit.start == 0
    assert edit.end == 3
    assert edit.original == "Teh"
    assert edit.replacement == "The"


def test_edits_reconstruct_corrected_text() -> None:
    original = "They was going to teh store, but they recieve nothing."
    corrected = "They were going to the store, but they receive nothing."
    edits = diff_segment(original, corrected)
    assert apply_edits(original, edits) == corrected


def test_identical_text_yields_no_edits() -> None:
    assert diff_segment("All good here.", "All good here.") == []


def test_boundary_whitespace_excluded() -> None:
    edits = diff_segment("Hello  world", "Hello world")
    for edit in edits:
        assert not edit.original.startswith(" ")
        assert not edit.replacement.startswith(" ")


def test_protected_range_is_atomic() -> None:
    original = "See https://example.com/a?q=1 today."
    # Model "corrected" the URL - the protected range must surface as one
    # single edit, never fragments inside it.
    corrected = "See https://example.com/a?q=2 today."
    # URL occupies [4, 29); the whole span must surface as exactly one edit.
    edits = diff_segment(original, corrected, [(4, 29)])
    assert len(edits) == 1
    edit = edits[0]
    assert edit.start == 4 and edit.end == 29


def test_apply_edits_rejects_overlap() -> None:
    with pytest.raises(ValueError):
        apply_edits("abcdef", [RawEdit(0, 4, "abcd", "x"), RawEdit(2, 6, "cdef", "y")])


def test_apply_edits_adjacent_not_overlapping() -> None:
    assert apply_edits("abcdef", [RawEdit(0, 3, "abc", "x"), RawEdit(3, 6, "def", "y")]) == "xy"


def test_change_ratio_basics() -> None:
    assert change_ratio(10, []) == 0.0
    assert change_ratio(10, [RawEdit(0, 5, "aaaaa", "b")]) == 0.5
    assert change_ratio(0, [RawEdit(0, 0, "", "x")]) == 0.0
    assert change_ratio(10, [RawEdit(0, 10, "a" * 10, "b" * 30)]) == 1.0


def test_insertion_anchored_inside_text() -> None:
    original = "He go to school."
    corrected = "He goes to school."
    edits = diff_segment(original, corrected)
    assert apply_edits(original, edits) == corrected
    assert all(0 <= edit.start <= edit.end <= len(original) for edit in edits)
