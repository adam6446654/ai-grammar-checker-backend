"""Protected-span detection: what must survive untouched."""

import itertools

from grammar_checker.text.protected_spans import (
    ProtectedSpan,
    ProtectedSpanKind,
    find_protected_spans,
)


def _spans(text: str, terms: tuple[str, ...] = ()) -> tuple[ProtectedSpan, ...]:
    return find_protected_spans(text, terms).spans


def _texts(text: str, kind: ProtectedSpanKind, terms: tuple[str, ...] = ()) -> list[str]:
    return [span.text for span in _spans(text, terms) if span.kind is kind]


def test_url_detected() -> None:
    text = "See https://example.com/docs?a=1&page=2 for details."
    assert "https://example.com/docs?a=1&page=2" in _texts(text, ProtectedSpanKind.URL)


def test_email_detected() -> None:
    text = "Mail me at ada@example.org tomorrow."
    assert "ada@example.org" in _texts(text, ProtectedSpanKind.EMAIL)


def test_inline_code_detected() -> None:
    text = "Call `utils.parse()` before use."
    assert "`utils.parse()`" in _texts(text, ProtectedSpanKind.CODE_INLINE)


def test_fenced_code_detected() -> None:
    text = "Intro line.\n```python\nprint('hi')\n```\nOutro."
    fence = [s for s in _spans(text) if s.kind is ProtectedSpanKind.CODE_FENCE]
    assert len(fence) == 1
    assert "print('hi')" in fence[0].text


def test_env_var_styles_detected() -> None:
    text = "Set ${API_URL} or $UPPER_LIMIT or %TEMP% before running."
    found = set(_texts(text, ProtectedSpanKind.ENV_VAR))
    assert found == {"${API_URL}", "$UPPER_LIMIT", "%TEMP%"}


def test_template_placeholders_detected() -> None:
    text = "Hello {{user_name}}, your code is {code}."
    found = set(_texts(text, ProtectedSpanKind.PLACEHOLDER))
    assert found == {"{{user_name}}", "{code}"}


def test_printf_placeholders_detected() -> None:
    text = "Retry %s times with %d seconds delay."
    found = set(_texts(text, ProtectedSpanKind.PLACEHOLDER))
    assert found == {"%s", "%d"}


def test_user_terms_are_protected() -> None:
    text = "The Klarno API returns a Klarno session."
    found = _texts(text, ProtectedSpanKind.USER_TERM, terms=("Klarno",))
    assert found.count("Klarno") == 2


def test_hashes_detected() -> None:
    text = "Commit a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0 fixed it."
    assert len(_texts(text, ProtectedSpanKind.HASH)) == 1


def test_spans_merge_non_overlapping() -> None:
    text = "Visit https://example.com/x now."
    ordered = sorted(_spans(text), key=lambda s: s.start)
    for first, second in itertools.pairwise(ordered):
        assert first.end <= second.start


def test_span_text_matches_offsets() -> None:
    text = "Write to /etc/nginx/nginx.conf please."
    for span in _spans(text):
        assert text[span.start : span.end] == span.text


def test_prose_is_not_protected() -> None:
    assert _spans("This is a normal sentence with words.") == ()
