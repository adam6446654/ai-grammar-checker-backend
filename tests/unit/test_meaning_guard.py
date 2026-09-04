"""Meaning Guard: numbers, negation, dates, currency can never change silently."""

from grammar_checker.guard.meaning_guard import evaluate_edit, find_meaning_tokens


def test_number_preserved_is_clean() -> None:
    verdict = evaluate_edit("I have 3 apples", "I have 3 apples")
    assert not verdict.violated


def test_number_altered_violates() -> None:
    verdict = evaluate_edit("I have 3 apples", "I have 30 apples")
    assert verdict.violated
    assert any("number" in reason for reason in verdict.reasons)


def test_number_dropped_violates() -> None:
    verdict = evaluate_edit("I have 3 apples", "I have apples")
    assert verdict.violated


def test_number_introduced_violates() -> None:
    verdict = evaluate_edit("I have apples", "I have 3 apples")
    assert verdict.violated


def test_negation_dropped_violates() -> None:
    verdict = evaluate_edit("I do not agree", "I do agree")
    assert verdict.violated
    assert any("negation" in reason for reason in verdict.reasons)


def test_negation_added_violates() -> None:
    verdict = evaluate_edit("I do agree", "I do not agree")
    assert verdict.violated


def test_contraction_negation_preserved_clean() -> None:
    verdict = evaluate_edit("I don't agree", "I don't agree")
    assert not verdict.violated


def test_currency_amount_must_survive() -> None:
    verdict = evaluate_edit("It costs $50", "It costs $5")
    assert verdict.violated


def test_percent_must_survive() -> None:
    verdict = evaluate_edit("Growth was 12%", "Growth was 21%")
    assert verdict.violated


def test_date_must_survive() -> None:
    verdict = evaluate_edit("Due 2024-05-01", "Due 2024-06-01")
    assert verdict.violated


def test_modal_dropped_violates() -> None:
    verdict = evaluate_edit("You must sign here", "You sign here")
    assert verdict.violated


def test_modals_swapped_flag_review() -> None:
    verdict = evaluate_edit("You must sign here", "You should sign here")
    assert verdict.violated


def test_comparison_word_change_violates() -> None:
    verdict = evaluate_edit("More than 5 items", "Fewer than 5 items")
    assert verdict.violated


def test_plain_grammar_fix_is_clean() -> None:
    verdict = evaluate_edit("They was happy", "They were happy")
    assert not verdict.violated


def test_segment_start_offsets_findings() -> None:
    # Meaning token detection with a nonzero document offset still works.
    verdict = evaluate_edit("I have 3 apples", "I have 4 apples", segment_start=120)
    assert verdict.violated


def test_find_meaning_tokens_kinds() -> None:
    tokens = find_meaning_tokens("It costs $5 and 12% by 2024-01-01, never.")
    kinds = {token.kind.value for token in tokens}
    assert {"currency", "percent", "date", "negation"} <= kinds


def test_proper_noun_heuristic() -> None:
    tokens = find_meaning_tokens("Then Alice spoke to Bob.")
    proper = {token.value for token in tokens if token.kind.value == "proper_noun"}
    assert "Alice" in proper and "Bob" in proper
