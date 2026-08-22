"""Token measurement for StrictIR surface encodings.

The whole point of separating the surface encoding from the AST is that we can
*measure* which encoding is actually cheaper instead of arguing about it. This
module is the measuring instrument.

Design rule: never fabricate a token count. Token counts come from a real BPE
encoder or not at all. When no encoder is available we report bytes and
characters and mark the token count as unavailable, because an approximation
would bake the conclusion into the instrument -- byte-per-token heuristics are
exactly wrong for the non-ASCII cases we most need to evaluate.

Getting a real encoder in a restricted network
----------------------------------------------
`tiktoken` downloads its vocabularies on first use. If that host is blocked,
pre-seed its cache and point `TIKTOKEN_CACHE_DIR` at it; the cache key is the
SHA-1 of the official blob URL::

    key = hashlib.sha1(url.encode()).hexdigest()

See `tools/measure_tokens.py --seed-cache` for a helper that does this.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable

# Encoders we try, most modern first. o200k_base backs the GPT-4o generation and
# has far better CJK coverage than cl100k_base; measuring both shows how much a
# given encoding choice depends on the tokenizer, which is itself a result.
PREFERRED_ENCODINGS = ("o200k_base", "cl100k_base")

DEFAULT_ENCODING = "o200k_base"


@dataclass(frozen=True)
class Measurement:
    """One encoding of one program, measured under one tokenizer."""

    label: str
    encoding: str
    tokens: int | None
    chars: int
    utf8_bytes: int
    non_ascii_chars: int

    @property
    def exact(self) -> bool:
        return self.tokens is not None

    @property
    def bytes_per_token(self) -> float | None:
        if not self.tokens:
            return None
        return self.utf8_bytes / self.tokens

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "encoding": self.encoding,
            "tokens": self.tokens,
            "chars": self.chars,
            "utf8_bytes": self.utf8_bytes,
            "non_ascii_chars": self.non_ascii_chars,
            "exact": self.exact,
        }


class TokenizerUnavailable(RuntimeError):
    """Raised when an exact token count was required but no encoder loaded."""


_ENCODER_CACHE: dict[str, object] = {}


def load_encoder(name: str):
    """Return a tiktoken encoder, or None when it cannot be loaded.

    Both failure modes are expected and non-fatal: tiktoken may not be
    installed, or it may be installed but unable to fetch its vocabulary.
    """
    if name in _ENCODER_CACHE:
        return _ENCODER_CACHE[name]
    try:
        import tiktoken
    except ImportError:
        _ENCODER_CACHE[name] = None
        return None
    try:
        encoder = tiktoken.get_encoding(name)
    except Exception:
        # Network blocked, unknown encoding name, corrupt cache -- all the same
        # to us: no exact numbers from this encoder.
        encoder = None
    _ENCODER_CACHE[name] = encoder
    return encoder


def available_encodings(candidates: Iterable[str] = PREFERRED_ENCODINGS) -> list[str]:
    """Names of encoders that actually loaded, in preference order."""
    return [name for name in candidates if load_encoder(name) is not None]


def count_tokens(text: str, encoding: str = DEFAULT_ENCODING) -> int | None:
    """Exact token count, or None when the encoder is unavailable."""
    encoder = load_encoder(encoding)
    if encoder is None:
        return None
    return len(encoder.encode(text))


def measure(text: str, label: str, encoding: str = DEFAULT_ENCODING) -> Measurement:
    return Measurement(
        label=label,
        encoding=encoding,
        tokens=count_tokens(text, encoding),
        chars=len(text),
        utf8_bytes=len(text.encode("utf-8")),
        non_ascii_chars=sum(1 for ch in text if ord(ch) > 0x7F),
    )


def measure_all(
    variants: dict[str, str], encodings: Iterable[str] | None = None
) -> list[Measurement]:
    """Measure every variant under every available encoding."""
    names = list(encodings) if encodings is not None else available_encodings()
    if not names:
        # Still report size facts so the caller can explain what is missing.
        names = [DEFAULT_ENCODING]
    return [
        measure(text, label, encoding)
        for encoding in names
        for label, text in variants.items()
    ]


def explain_pieces(text: str, encoding: str = DEFAULT_ENCODING) -> list[str] | None:
    """Split `text` into the exact token strings the encoder produces.

    This is the diagnostic that makes token cost legible: it shows *where* a
    name is being shattered, which is what actually drives naming decisions.
    """
    encoder = load_encoder(encoding)
    if encoder is None:
        return None
    return [
        encoder.decode_single_token_bytes(tok).decode("utf-8", errors="replace")
        for tok in encoder.encode(text)
    ]


def describe_char_classes(text: str) -> dict[str, int]:
    """Count characters by Unicode category, for reporting on non-ASCII designs."""
    counts: dict[str, int] = {}
    for ch in text:
        key = "ascii" if ord(ch) <= 0x7F else unicodedata.category(ch)
        counts[key] = counts.get(key, 0) + 1
    return counts
