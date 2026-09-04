"""Language registry and deterministic dialect detection."""

from grammar_checker.languages import (
    ALL_DIALECTS,
    LANGUAGE_REGISTRY,
    detect_english_dialect,
    resolve_dialect,
    resolve_language,
)


def test_registry_has_english_with_spec_dialects() -> None:
    profile = LANGUAGE_REGISTRY["en"]
    assert profile.default_dialect == "en-US"
    assert set(ALL_DIALECTS) == {"en-US", "en-GB", "en-CA", "en-AU", "en-IN"}


def test_resolve_language_falls_back_to_english() -> None:
    assert resolve_language("auto") is LANGUAGE_REGISTRY["en"]
    assert resolve_language("xx") is LANGUAGE_REGISTRY["en"]


def test_detect_english_dialect_british_markers_win() -> None:
    text = "My favourite colour is grey and I apologise for travelling."
    assert detect_english_dialect(text) == "en-GB"


def test_detect_english_dialect_american_default() -> None:
    assert detect_english_dialect("My favorite color is gray.") == "en-US"
    assert detect_english_dialect("Nothing marker-ish here.") == "en-US"


def test_resolve_dialect_explicit_wins() -> None:
    assert resolve_dialect("en", "en-AU", "colour") == "en-AU"


def test_resolve_dialect_auto_uses_markers() -> None:
    assert resolve_dialect("en", "auto", "I organise meetings at the centre.") == "en-GB"
    assert resolve_dialect("en", "auto", "I organize meetings at the center.") == "en-US"


def test_resolve_dialect_invalid_falls_back() -> None:
    assert resolve_dialect("en", "en-XX", "plain text") == "en-US"
