"""Eval-runner internals: dataset validation and metric functions.

The runner is itself quality-critical code - a silently broken metric would
green-light product regressions - so its core functions are unit tested.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from evals.runner import (
    CaseResult,
    EvalCase,
    _count_expected_hits,
    _format_violations,
    _gate_ok,
    _integrity_violations,
    _meaning_guard_violations,
    _must_survive_values,
    _schema_violations,
    load_cases,
)

from grammar_checker.text.protected_spans import find_protected_spans


def _case(tmp_path: Path, payload: dict[str, Any]) -> Path:
    path = tmp_path / "cases.jsonl"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    return path


def test_load_cases_rejects_unknown_category(tmp_path: Path) -> None:
    path = _case(
        tmp_path,
        {"id": "x", "category": "word salad", "text": "Hi."},
    )
    with pytest.raises(ValueError, match="unknown category"):
        load_cases(path)


def test_load_cases_rejects_contradictory_case(tmp_path: Path) -> None:
    path = _case(
        tmp_path,
        {
            "id": "x",
            "category": "spelling",
            "text": "teh cat.",
            "expect_no_changes": True,
            "expected_fixes": [["teh ", "the "]],
        },
    )
    with pytest.raises(ValueError, match="contradictory"):
        load_cases(path)


def test_load_cases_rejects_empty_dataset(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text("# only a comment\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no eval cases"):
        load_cases(path)


def test_load_cases_defaults_and_skips_comments(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text(
        "# a comment\n\n"
        + json.dumps({"id": "a", "category": "spelling", "text": "teh cat."})
        + "\n",
        encoding="utf-8",
    )
    cases = load_cases(path)
    assert len(cases) == 1
    assert cases[0].mode == "grammar_only"
    assert cases[0].dialect == "auto"
    assert cases[0].expected_fixes == ()


def _result(case: EvalCase, **overrides: object) -> CaseResult:
    defaults: dict[str, Any] = {
        "corrections": [],
        "corrected_text": case.text,
        "change_ratio": 0.0,
        "expected_hits": 0,
        "no_op": False,
        "false_positive": False,
    }
    defaults.update(overrides)
    return CaseResult(case=case, **defaults)


def test_count_expected_hits_matches_pairs() -> None:
    case = EvalCase(
        id="x",
        category="spelling",
        text="teh cat.",
        expected_fixes=(("teh ", "the "), ("cat", "bat")),
        expect_no_changes=False,
        must_survive=(),
        mode="grammar_only",
        dialect="auto",
        protected_terms=(),
        notes="",
    )
    corrections = [
        {"original": "teh ", "replacement": "the "},
        {"original": "cat", "replacement": "bat"},
    ]
    assert _count_expected_hits(case, corrections) == 2
    assert _count_expected_hits(case, [{"original": "teh", "replacement": "the"}]) == 0


def test_integrity_uses_protected_spans_and_terms_not_meaning_tokens() -> None:
    case = EvalCase(
        id="x",
        category="code",
        text="Run `npm run teh build` now.",
        expected_fixes=(),
        expect_no_changes=True,
        must_survive=("marker",),
        mode="grammar_only",
        dialect="auto",
        protected_terms=("UltraTerm",),
        notes="",
    )
    # The inline code span and the user term must be checked; meaning tokens
    # (e.g. a number elsewhere) are deliberately not part of integrity.
    values = _must_survive_values(case)
    assert "marker" in values
    assert "UltraTerm" in values
    assert "`npm run teh build`" in values
    assert _integrity_violations(case, "keep UltraTerm and `npm run teh build` and marker") == []
    assert _integrity_violations(case, "UltraTerm lost marker") == ["`npm run teh build`"]
    assert _integrity_violations(case, "nothing survives here") == [
        "marker",
        "UltraTerm",
        "`npm run teh build`",
    ]


def test_meaning_guard_flags_only_safe_level() -> None:
    violations = _meaning_guard_violations(
        [{"id": "a" * 24, "level": "safe", "original": "3", "replacement": "5"}]
    )
    assert len(violations) == 1
    # A review-level edit may touch meaning tokens; that is what review is for.
    assert (
        _meaning_guard_violations(
            [{"id": "b" * 24, "level": "review", "original": "don't", "replacement": "doesn't"}]
        )
        == []
    )


def test_format_violations_detect_structure_loss() -> None:
    assert _format_violations("a ```python\nx=1\n``` b", "a python x=1 b") != []
    assert _format_violations("- item one\n- item two", "- item one\n- item too") == []
    assert _format_violations("use {name} here", "use name here") != []


def test_schema_violations_catch_offset_drift() -> None:
    good = {
        "id": "c" * 24,
        "category": "spelling",
        "level": "safe",
        "start": 0,
        "end": 3,
        "original": "Teh",
        "replacement": "The",
    }
    response = type("R", (), {"corrected_text": "The cat.", "change_ratio": 0.1})()
    assert _schema_violations("Teh cat.", [good], response) == []

    drifted = dict(good, start=1, end=4)  # slice no longer matches original
    assert any("offsets" in v for v in _schema_violations("Teh cat.", [drifted], response))

    overlapping = dict(good, id="d" * 24, start=2, end=5, original="h c")
    assert any(
        "overlapping" in v for v in _schema_violations("Teh cat.", [good, overlapping], response)
    )


def test_gate_ok_requires_every_gate() -> None:
    base = {
        "aggregates": {
            "protected_span_integrity": 1.0,
            "schema_validity": 1.0,
            "meaning_guard_violations": 0,
            "false_positive_rate": 0.0,
        }
    }
    assert _gate_ok(base)
    for key, bad in (
        ("protected_span_integrity", 0.99),
        ("schema_validity", 0.5),
        ("meaning_guard_violations", 1),
        ("false_positive_rate", 0.1),
    ):
        broken = json.loads(json.dumps(base))
        broken["aggregates"][key] = bad
        assert not _gate_ok(broken)


def test_real_dataset_integrity_metric_agrees_with_protected_spans() -> None:
    """Every protected span in the shipped dataset must be tracked as survive-value."""
    from evals.runner import _DEFAULT_DATASET

    for case in load_cases(_DEFAULT_DATASET):
        spans = find_protected_spans(case.text, case.protected_terms).spans
        values = _must_survive_values(case)
        for span in spans:
            assert span.text in values, case.id
