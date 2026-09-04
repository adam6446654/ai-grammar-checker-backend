"""VoiceLock: author voice traits survive; polish mode is the only opt-out."""

from grammar_checker.guard.voicelock import (
    CASUAL_MARKERS,
    SLANG,
    VoiceTraitKind,
    evaluate_edit_voicelock,
    find_voice_traits,
    segment_change_ratio_ratio_threshold,
)
from grammar_checker.schemas.enums import CheckMode


def test_contraction_loss_drops_in_grammar_only() -> None:
    verdict = evaluate_edit_voicelock("I don't know", "I do not know", CheckMode.GRAMMAR_ONLY)
    assert verdict.violated and verdict.drop
    assert any("contraction" in r for r in verdict.reasons)


def test_contraction_loss_flags_in_balanced() -> None:
    verdict = evaluate_edit_voicelock("I don't know", "I do not know", CheckMode.BALANCED)
    assert verdict.violated
    assert not verdict.drop


def test_profanity_loss_drops_in_every_guarded_mode() -> None:
    for mode in (CheckMode.GRAMMAR_ONLY, CheckMode.BALANCED, CheckMode.LEARNING):
        verdict = evaluate_edit_voicelock("That was shit", "That was bad", mode)
        assert verdict.violated and verdict.drop, mode


def test_slang_survival_is_clean() -> None:
    verdict = evaluate_edit_voicelock("I'm gonna go", "I'm gonna go now", CheckMode.GRAMMAR_ONLY)
    assert not verdict.violated


def test_emoji_loss_flags_but_never_drops() -> None:
    verdict = evaluate_edit_voicelock("Great job 🎉", "Great job", CheckMode.BALANCED)
    assert verdict.violated
    assert not verdict.drop
    assert any("emoji" in r for r in verdict.reasons)


def test_repeated_punctuation_loss_flags() -> None:
    verdict = evaluate_edit_voicelock("Really?!", "Really?", CheckMode.BALANCED)
    assert verdict.violated
    assert any("repeated_punct" in r for r in verdict.reasons)


def test_ellipsis_loss_flags() -> None:
    verdict = evaluate_edit_voicelock("Wait...", "Wait.", CheckMode.BALANCED)
    assert verdict.violated
    assert any("ellipsis" in r for r in verdict.reasons)


def test_polish_mode_skips_voicelock() -> None:
    verdict = evaluate_edit_voicelock("I don't know lol 😅", "I do not know", CheckMode.POLISH)
    assert not verdict.violated


def test_plain_grammar_fix_is_clean() -> None:
    verdict = evaluate_edit_voicelock("They was late", "They were late", CheckMode.GRAMMAR_ONLY)
    assert not verdict.violated


def test_contraction_style_survives_token_change() -> None:
    # "he don't" -> "he doesn't" keeps the contracted style, so grammar_only
    # must not drop it; only an expansion loses voice.
    verdict = evaluate_edit_voicelock("he don't", "he doesn't", CheckMode.GRAMMAR_ONLY)
    assert not verdict.drop
    assert not verdict.violated


def test_contraction_expansion_still_dropped_in_grammar_only() -> None:
    verdict = evaluate_edit_voicelock("don't", "do not", CheckMode.GRAMMAR_ONLY)
    assert verdict.drop


def test_trait_detection_kinds() -> None:
    hits = find_voice_traits("I ain't gonna lie, WTF?! ... 🙃 damn")
    kinds = {hit.kind for hit in hits}
    assert {
        VoiceTraitKind.CONTRACTION,
        VoiceTraitKind.SLANG,
        VoiceTraitKind.ALL_CAPS,
        VoiceTraitKind.REPEATED_PUNCT,
        VoiceTraitKind.ELLIPSIS,
        VoiceTraitKind.EMOJI,
        VoiceTraitKind.PROFANITY,
    } <= kinds


def test_wordlists_contain_expected_members() -> None:
    assert "gonna" in SLANG
    assert "lol" in CASUAL_MARKERS


def test_ratio_thresholds_are_conservative() -> None:
    assert segment_change_ratio_ratio_threshold(CheckMode.GRAMMAR_ONLY) < (
        segment_change_ratio_ratio_threshold(CheckMode.BALANCED)
    )
    assert segment_change_ratio_ratio_threshold(CheckMode.POLISH) == 0.85
