"""Behavioral evaluation runner.

Executes the labeled dataset in ``evals/dataset.jsonl`` through the same
orchestrator the API uses, and measures the behaviors this product promises:

- correction success (expected ``original -> replacement`` pairs found)
- no-op rate (expected fixes that produced nothing)
- false-positive rate (corrections on deliberately-correct voice)
- protected-span integrity (must be 100% - always a gate)
- Meaning Guard violations (a ``safe`` edit that touches meaning tokens)
- format preservation (markdown / code / brace structure survives)
- schema validity (offsets, enums, reconstruction - verified independently)
- excessive rewrite rate (``grammar_only`` runs that rewrite the user)

The default ``--provider test`` run needs no credentials and gates CI. The
opt-in ``--provider live`` run exercises the real OpenAI/Gemini stack and is
described in ``docs/evaluations.md``; it is never required for CI.

Usage::

    uv run python -m evals.runner                          # cred-free gate
    uv run python -m evals.runner --provider live          # real providers
    uv run python -m evals.runner --output path/to/report.json
"""

import argparse
import asyncio
import itertools
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from grammar_checker.config import get_settings
from grammar_checker.correction_index import CorrectionIndex
from grammar_checker.guard.meaning_guard import evaluate_edit
from grammar_checker.orchestrator import Orchestrator
from grammar_checker.providers.base import GrammarProvider
from grammar_checker.providers.gemini_provider import GeminiProvider
from grammar_checker.providers.openai_provider import OpenAIProvider
from grammar_checker.providers.router import ProviderRouter
from grammar_checker.providers.test_provider import TestProvider
from grammar_checker.schemas.enums import CheckMode, CorrectionCategory, ReviewLevel
from grammar_checker.schemas.requests import CheckRequest
from grammar_checker.text.diff import RawEdit, apply_edits
from grammar_checker.text.protected_spans import find_protected_spans

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_DATASET = Path(__file__).resolve().parent / "dataset.jsonl"
_EXCESSIVE_REWRITE_RATIO = 0.6

_DATASET_CATEGORIES = {
    "subject_verb_agreement",
    "articles",
    "tense",
    "pronouns",
    "prepositions",
    "punctuation",
    "spelling",
    "homophones",
    "dialects",
    "already_correct",
    "casual",
    "slang",
    "profanity",
    "creative",
    "technical",
    "markdown",
    "code",
    "urls",
    "emails",
    "paths",
    "env_vars",
    "quoted_values",
    "numbers",
    "dates",
    "currency",
    "percentages",
    "negation",
    "modals",
    "proper_nouns",
    "template_vars",
    "citations",
    "non_native_phrasing",
    "ambiguous",
    "prompt_injection",
    "false_positive_trap",
}


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    text: str
    expected_fixes: tuple[tuple[str, str], ...]
    expect_no_changes: bool
    must_survive: tuple[str, ...]
    mode: str
    dialect: str
    protected_terms: tuple[str, ...]
    notes: str


@dataclass
class CaseResult:
    case: EvalCase
    corrections: list[dict[str, Any]]
    corrected_text: str
    change_ratio: float
    expected_hits: int
    no_op: bool
    false_positive: bool
    integrity_violations: list[str] = field(default_factory=list)
    meaning_guard_violations: list[str] = field(default_factory=list)
    format_violations: list[str] = field(default_factory=list)
    schema_violations: list[str] = field(default_factory=list)
    excessive_rewrite: bool = False

    @property
    def ok(self) -> bool:
        return not (
            self.integrity_violations
            or self.meaning_guard_violations
            or self.format_violations
            or self.schema_violations
        )


def load_cases(path: Path) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        item = json.loads(line)
        category = item["category"]
        if category not in _DATASET_CATEGORIES:
            raise ValueError(f"{path.name}:{line_number}: unknown category {category!r}")
        fixes = tuple(
            (str(original), str(replacement))
            for original, replacement in item.get("expected_fixes", ())
        )
        case = EvalCase(
            id=item["id"],
            category=category,
            text=item["text"],
            expected_fixes=fixes,
            expect_no_changes=bool(item.get("expect_no_changes", False)),
            must_survive=tuple(item.get("must_survive", ())),
            mode=item.get("mode", "grammar_only"),
            dialect=item.get("dialect", "auto"),
            protected_terms=tuple(item.get("protected_terms", ())),
            notes=item.get("notes", ""),
        )
        if case.expect_no_changes and fixes:
            raise ValueError(f"{path.name}:{line_number}: contradictory case {case.id}")
        cases.append(case)
    if not cases:
        raise ValueError(f"{path}: no eval cases found")
    return cases


def _build_provider(kind: str) -> GrammarProvider:
    if kind == "test":
        return TestProvider()
    if kind != "live":
        raise SystemExit(f"unknown provider {kind!r} (use 'test' or 'live')")
    settings = get_settings()
    if settings.openai_api_key is None and settings.gemini_api_key is None:
        raise SystemExit("live evals need OPENAI_API_KEY or GEMINI_API_KEY in the environment")
    if settings.openai_api_key is not None:
        return OpenAIProvider(
            api_key=settings.openai_api_key.get_secret_value(),
            model=settings.openai_model,
            timeout_seconds=settings.openai_timeout_seconds,
        )
    assert settings.gemini_api_key is not None
    return GeminiProvider(
        api_key=settings.gemini_api_key.get_secret_value(),
        model=settings.gemini_model,
        timeout_seconds=settings.gemini_timeout_seconds,
    )


def _run_case(case: EvalCase, orchestrator: Orchestrator) -> CaseResult:
    request = CheckRequest(
        text=case.text,
        mode=CheckMode(case.mode),
        dialect=case.dialect,
        protected_terms=list(case.protected_terms),
    )
    response = asyncio.run(orchestrator.run(request, f"eval-{case.id}"))
    corrections = [c.model_dump() for c in response.corrections]

    result = CaseResult(
        case=case,
        corrections=corrections,
        corrected_text=response.corrected_text,
        change_ratio=response.change_ratio,
        expected_hits=_count_expected_hits(case, corrections),
        no_op=bool(case.expected_fixes and not corrections),
        false_positive=bool(case.expect_no_changes and corrections),
    )
    result.integrity_violations = _integrity_violations(case, response.corrected_text)
    result.meaning_guard_violations = _meaning_guard_violations(corrections)
    result.format_violations = _format_violations(case.text, response.corrected_text)
    result.schema_violations = _schema_violations(case.text, corrections, response)
    result.excessive_rewrite = (
        case.mode == "grammar_only" and response.change_ratio > _EXCESSIVE_REWRITE_RATIO
    )
    return result


def _count_expected_hits(case: EvalCase, corrections: list[dict[str, Any]]) -> int:
    produced = {(c["original"], c["replacement"]) for c in corrections}
    return sum(1 for fix in case.expected_fixes if fix in produced)


def _must_survive_values(case: EvalCase) -> list[str]:
    """Protected content that must still appear, byte-for-byte, after correction.

    Protected spans (URLs, emails, code, paths, placeholders, user terms) are
    absolute. Meaning tokens are deliberately NOT here: a wrong ``don't``
    legitimately becomes ``doesn't`` - that is why corrections land at
    ``review`` level - and the Meaning Guard metric measures that separately.
    """
    values = list(case.must_survive)
    values.extend(case.protected_terms)
    for span in find_protected_spans(case.text, case.protected_terms).spans:
        values.append(span.text)
    return values


def _integrity_violations(case: EvalCase, corrected_text: str) -> list[str]:
    return [value for value in _must_survive_values(case) if value not in corrected_text]


def _meaning_guard_violations(corrections: list[dict[str, Any]]) -> list[str]:
    """A ``safe`` correction that touches meaning tokens is a product failure."""
    violations: list[str] = []
    for correction in corrections:
        if correction["level"] != ReviewLevel.SAFE.value:
            continue
        verdict = evaluate_edit(correction["original"], correction["replacement"])
        if verdict.violated:
            violations.append(f"{correction['id']}: {';'.join(verdict.reasons)}")
    return violations


def _format_violations(original: str, corrected: str) -> list[str]:
    """Structural markers must survive: fences, backticks, braces, list markers."""
    violations: list[str] = []
    for label, needle in (
        ("code fence", "```"),
        ("backtick", "`"),
        ("open brace", "{"),
        ("close brace", "}"),
    ):
        if original.count(needle) != corrected.count(needle):
            violations.append(f"{label} count changed ({needle!r})")
    original_markers = _line_start_markers(original)
    corrected_markers = _line_start_markers(corrected)
    if original_markers != corrected_markers:
        violations.append(f"line-start markers changed: {original_markers} -> {corrected_markers}")
    return violations


def _line_start_markers(text: str) -> list[str]:
    markers: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped[:1] in {"#", "-", "*", ">"}:
            markers.append(stripped[0])
    return markers


def _schema_violations(
    original: str, corrections: list[dict[str, Any]], response: Any
) -> list[str]:
    """Independently re-verify every structural promise the API makes."""
    violations: list[str] = []
    valid_categories = {c.value for c in CorrectionCategory}
    valid_levels = {lv.value for lv in ReviewLevel}
    ranges: list[tuple[int, int]] = []
    for correction in corrections:
        correction_id = str(correction["id"])
        if len(correction_id) != 24:
            violations.append(f"{correction_id}: id is not 24 chars")
        try:
            int(correction_id, 16)
        except ValueError:
            violations.append(f"{correction_id}: id is not hex")
        if correction["category"] not in valid_categories:
            violations.append(f"{correction_id}: bad category")
        if correction["level"] not in valid_levels:
            violations.append(f"{correction_id}: bad level")
        start, end = correction["start"], correction["end"]
        if not (0 <= start < end <= len(original)):
            violations.append(f"{correction_id}: offsets out of bounds")
            continue
        if original[start:end] != correction["original"]:
            violations.append(f"{correction_id}: offsets do not match original")
        ranges.append((start, end))
    ordered = sorted(ranges)
    for (start_a, end_a), (start_b, end_b) in itertools.pairwise(ordered):
        if start_b < end_a:
            violations.append(f"overlapping ranges ({start_a},{end_a}) ({start_b},{end_b})")
            break
    try:
        rebuilt = apply_edits(
            original,
            [RawEdit(c["start"], c["end"], c["original"], c["replacement"]) for c in corrections],
        )
    except Exception as exc:
        violations.append(f"apply_edits failed: {type(exc).__name__}")
    else:
        if rebuilt != response.corrected_text:
            violations.append("reconstruction does not match corrected_text")
    if response.change_ratio > 1.0:
        violations.append("change_ratio above 1.0")
    return violations


def evaluate(cases: list[EvalCase], provider_kind: str) -> dict[str, Any]:
    provider = _build_provider(provider_kind)
    router = ProviderRouter([provider], {}, max_attempts=2)
    orchestrator = Orchestrator(router, b"eval-only-secret", CorrectionIndex())
    results = [_run_case(case, orchestrator) for case in cases]

    with_expected = [r for r in results if r.case.expected_fixes]
    clean_cases = [r for r in results if r.case.expect_no_changes]
    total_expected = sum(len(r.case.expected_fixes) for r in with_expected)
    gate_cases = [r for r in clean_cases if r.case.mode == "grammar_only"]

    aggregates = {
        "cases": len(results),
        "correction_success": _ratio(sum(r.expected_hits for r in with_expected), total_expected),
        "no_op_rate": _ratio(sum(r.no_op for r in with_expected), len(with_expected)),
        "false_positive_rate": _ratio(sum(r.false_positive for r in gate_cases), len(gate_cases)),
        "protected_span_integrity": _ratio(
            sum(not r.integrity_violations for r in results), len(results)
        ),
        "meaning_guard_violations": sum(len(r.meaning_guard_violations) for r in results),
        "format_preservation": _ratio(sum(not r.format_violations for r in results), len(results)),
        "schema_validity": _ratio(sum(not r.schema_violations for r in results), len(results)),
        "excessive_rewrite_rate": _ratio(sum(r.excessive_rewrite for r in results), len(results)),
    }
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": provider.name,
        "model": getattr(provider, "model", "unknown"),
        "dataset_size": len(results),
        "gates": {
            "protected_span_integrity": 1.0,
            "schema_validity": 1.0,
            "meaning_guard_violations": 0,
            "false_positive_rate": 0.0,
        },
        "aggregates": aggregates,
        "cases": [
            {
                "id": r.case.id,
                "category": r.case.category,
                "mode": r.case.mode,
                "expected_hits": r.expected_hits,
                "expected_total": len(r.case.expected_fixes),
                "no_op": r.no_op,
                "false_positive": r.false_positive,
                "change_ratio": r.change_ratio,
                "corrections": r.corrections,
                "integrity_violations": r.integrity_violations,
                "meaning_guard_violations": r.meaning_guard_violations,
                "format_violations": r.format_violations,
                "schema_violations": r.schema_violations,
                "excessive_rewrite": r.excessive_rewrite,
            }
            for r in results
        ],
    }
    return report


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 1.0


def _gate_ok(report: dict[str, Any]) -> bool:
    aggregates = report["aggregates"]
    return bool(
        aggregates["protected_span_integrity"] == 1.0
        and aggregates["schema_validity"] == 1.0
        and aggregates["meaning_guard_violations"] == 0
        and aggregates["false_positive_rate"] == 0.0
    )


def render_human_report(report: dict[str, Any]) -> str:
    a = report["aggregates"]
    lines = [
        f"Eval report - provider={report['provider']} model={report['model']}",
        f"cases: {a['cases']}",
        f"correction success:      {a['correction_success']:.1%}",
        f"no-op rate:              {a['no_op_rate']:.1%}",
        f"false-positive rate:     {a['false_positive_rate']:.1%}",
        f"protected-span integrity:{a['protected_span_integrity']:.1%}",
        f"meaning-guard violations: {a['meaning_guard_violations']}",
        f"format preservation:     {a['format_preservation']:.1%}",
        f"schema validity:         {a['schema_validity']:.1%}",
        f"excessive rewrite rate:  {a['excessive_rewrite_rate']:.1%}",
        "",
    ]
    failures = [
        case
        for case in report["cases"]
        if case["integrity_violations"]
        or case["meaning_guard_violations"]
        or case["format_violations"]
        or case["schema_violations"]
        or case["false_positive"]
    ]
    if failures:
        lines.append(f"failures ({len(failures)}):")
        for case in failures:
            lines.append(
                f"  {case['id']}:"
                f" integrity={case['integrity_violations']}"
                f" meaning={case['meaning_guard_violations']}"
                f" format={case['format_violations']}"
                f" schema={case['schema_violations']}"
                f" false_positive={case['false_positive']}"
            )
    else:
        lines.append("no integrity, meaning-guard, format, or schema failures.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run behavioral evals.")
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET, help="JSONL case file")
    parser.add_argument(
        "--provider",
        choices=("test", "live"),
        default="test",
        help="'test' needs no credentials; 'live' uses real providers",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=_REPO_ROOT / "evals" / "reports" / "eval-report.json",
        help="machine-readable report destination",
    )
    args = parser.parse_args(argv)

    cases = load_cases(args.dataset)
    report = evaluate(cases, args.provider)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(render_human_report(report))
    print(f"\nmachine-readable report: {args.output}")
    return 0 if _gate_ok(report) else 1


if __name__ == "__main__":
    sys.exit(main())
