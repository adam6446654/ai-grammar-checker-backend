"""Segmentation: tiling, stable IDs, protected-span awareness."""

from grammar_checker.text.segmentation import SegmentKind, build_segments


def test_segments_tile_original_exactly() -> None:
    text = "First sentence. Second one! Third??\n\nNew paragraph here."
    result = build_segments(text)
    assert result.verify_tiling()
    assert "".join(s.text for s in result.segments) == text


def test_segment_ids_are_stable_and_ordered() -> None:
    text = "Alpha sentence. Beta sentence."
    result = build_segments(text)
    ids = [s.id for s in result.segments]
    assert ids == sorted(ids)
    assert len(ids) == len(set(ids))
    again = build_segments(text)
    assert [s.id for s in result.segments] == [s.id for s in again.segments]


def test_fenced_code_becomes_structural() -> None:
    text = "Look at this:\n```\nx = 1\n```\nDone here."
    result = build_segments(text)
    kinds = {s.kind for s in result.segments}
    assert kinds == {SegmentKind.CHECKABLE, SegmentKind.STRUCTURAL}
    fenced = [s for s in result.segments if "x = 1" in s.text]
    assert all(s.kind is SegmentKind.STRUCTURAL for s in fenced)


def test_checkable_segments_exclude_whitespace_runs() -> None:
    text = "One two.   \n\n  Three four."
    result = build_segments(text)
    checkable = result.checkable
    assert all(s.text.strip() for s in checkable)


def test_sentence_cut_avoids_protected_interior() -> None:
    # "St." is an abbreviation-like case; more importantly the URL must not
    # be split across segments at any boundary.
    text = "Go to https://example.com/a.b. Then continue."
    result = build_segments(text)
    url_spans = [s for s in result.protection.spans if s.text.startswith("https://")]
    assert url_spans, "URL should be detected"
    for url in url_spans:
        owners = [seg for seg in result.segments if seg.start <= url.start < seg.end]
        assert len(owners) == 1
        assert owners[0].end >= url.end, "URL split across segments"


def test_long_run_is_split_on_whitespace() -> None:
    text = ("word " * 300).strip()  # ~1500 chars, no sentence terminator
    result = build_segments(text)
    checkable = result.checkable
    assert len(checkable) >= 2
    assert all(len(s.text) <= 800 for s in result.segments)


def test_get_returns_matching_segment() -> None:
    text = "Hello there. General greeting."
    result = build_segments(text)
    first = result.segments[0]
    assert result.get(first.id) is first
    assert result.get("seg-9999") is None


def test_protection_result_present() -> None:
    text = "Email bob@example.com now."
    result = build_segments(text, ("bob",))
    assert result.protection.spans, "protection should be computed on full text"
