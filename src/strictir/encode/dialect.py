"""Keyword tables for the two surface encodings.

Only six ASCII punctuation characters are free: everything else is already an
operator, a delimiter, the `_` wildcard, or `/` and `#`, which the lexer reserves
for comment detection. So the sigils are allocated by measured payoff --
occurrences times tokens saved -- rather than to whatever reads nicest:

    ~   #T          once per branch, the most frequent keyword in real code
    `   @fn         once per function
    %   @invariant  the most expensive word keyword, 3 tokens
    $   @db
    ^   @matrix
    "   @pre

`@state`, `@post`, `@fallback`, `@ext`, `@timeout`, `@ttl`, `@on`, `@axes` and
`@guard` stay verbose: there are no sigils left, and they are rare enough that
the loss is small.

Sigils are always *accepted* by the lexer, in both encodings. A dialect only
decides what gets *emitted*, which is what makes the round trip trivially safe:
the parser has one grammar and never needs to know which encoding it is reading.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Sigil -> the canonical directive it stands for. `#T` is the odd one out: it
# lexes to a TEST token rather than a DIRECTIVE, and the lexer handles that.
SIGIL_TO_KEYWORD: dict[str, str] = {
    "$": "@db",
    "%": "@invariant",
    "^": "@matrix",
    "`": "@fn",
    '"': "@pre",
    "~": "#T",
}

KEYWORD_TO_SIGIL: dict[str, str] = {v: k for k, v in SIGIL_TO_KEYWORD.items()}


@dataclass(frozen=True)
class Dialect:
    """How to spell keywords when emitting source."""

    name: str
    use_sigils: bool = False
    # Keywords that have no sigil are spelled the same way in both dialects.
    overrides: dict[str, str] = field(default_factory=dict)

    def keyword(self, canonical: str) -> str:
        """The spelling of a canonical keyword in this dialect."""
        if canonical in self.overrides:
            return self.overrides[canonical]
        if self.use_sigils:
            return KEYWORD_TO_SIGIL.get(canonical, canonical)
        return canonical

    def lead(self, canonical: str) -> str:
        """Keyword plus the separator needed before a following identifier.

        `@db User` needs the space or it lexes as one identifier; `$User` does
        not, and the saved character is the point of the sigil.
        """
        spelling = self.keyword(canonical)
        return spelling + (" " if spelling[:1].isalpha() or spelling.startswith("@") else "")


STRICT = Dialect(name="strict", use_sigils=False)
COMPACT = Dialect(name="compact", use_sigils=True)

DIALECTS: dict[str, Dialect] = {d.name: d for d in (STRICT, COMPACT)}
