"""Stable anonymous correction IDs.

Correction IDs are HMAC-SHA256 digests over edit identity (full-text hash,
segment ID, occurrence index, before/after strings) using a server-side
secret. They let the feedback endpoint identify a specific correction
without this service ever storing, logging, or transmitting the source
text. IDs are deterministic: re-checking the same text yields the same IDs.
"""

import hashlib
import hmac


def full_text_fingerprint(text: str) -> str:
    """Content fingerprint of the submitted text (not reversible)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def correction_id(
    secret: bytes,
    text_fingerprint: str,
    segment_id: str,
    occurrence: int,
    original: str,
    replacement: str,
) -> str:
    """Derive a stable, text-irreversible 24-hex-char correction ID."""
    digest = hmac.new(
        secret,
        f"{text_fingerprint}|{segment_id}|{occurrence}|{original}|{replacement}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return digest[:24]
