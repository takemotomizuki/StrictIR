"""Tokenizer for StrictIR, enforcing the physical syntax constraints (ch.2.1).

Three of the language's hardest rules live here rather than in the parser,
because they are properties of the byte stream rather than of the grammar:
no newlines (REQ-SYN-001), no comments (REQ-SYN-002), ASCII only (REQ-SYN-004).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from . import diagnostics as diag
from .encode.dialect import SIGIL_TO_KEYWORD


class TokenKind(str, Enum):
    IDENT = "IDENT"
    NUMBER = "NUMBER"
    DURATION = "DURATION"
    STRING = "STRING"
    DIRECTIVE = "DIRECTIVE"  # @db, @fn, @pre, ...
    TEST = "TEST"  # the #T assertion marker
    PUNCT = "PUNCT"
    EOF = "EOF"


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    value: str
    offset: int

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Token({self.kind.value}, {self.value!r}, @{self.offset})"

    def is_punct(self, *values: str) -> bool:
        return self.kind is TokenKind.PUNCT and self.value in values

    def is_directive(self, *values: str) -> bool:
        return self.kind is TokenKind.DIRECTIVE and self.value in values


# Longest match first, so `->` never lexes as `-` then `>`.
PUNCTUATION = (
    "->", "=>", "==", "!=", "<=", ">=", "&&", "||", "+=", "-=",
    "{", "}", "[", "]", "(", ")", ";", ",", ":", "?", "!", "=", "<", ">",
    ".", "+", "-", "*", "@",
)

# Sequences that would open a comment in the languages StrictIR borrows from.
# REQ-SYN-002 defines no comment syntax, so encountering one is an error rather
# than something to skip -- silently discarding text would hide meaning that the
# author believed was recorded.
COMMENT_OPENERS = ("//", "/*", "*/", "--")

LINE_BREAKS = "\n\r\v\f"
DURATION_SUFFIXES = "smhd"


def _ident_start(ch: str) -> bool:
    return ch.isascii() and (ch.isalpha() or ch == "_")


def _ident_part(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch == "_")


def check_physical_constraints(source: str, *, allow_trailing_newline: bool = False) -> str:
    """Reject newlines before any other processing, per REQ-SYN-001.

    The requirement is explicit that the compiler does not run at all when a
    newline is present, so this is a pre-pass rather than a lexer rule. Returns
    the source to tokenize, which differs from the input only when a single
    trailing newline is explicitly tolerated.
    """
    text = source
    if allow_trailing_newline:
        # A concession to POSIX tooling, never on by default: exactly one
        # trailing LF (optionally preceded by CR) may be dropped.
        if text.endswith("\r\n"):
            text = text[:-2]
        elif text.endswith("\n"):
            text = text[:-1]

    index = next((i for i, ch in enumerate(text) if ch in LINE_BREAKS), -1)
    if index >= 0:
        found = {"\n": "\\n", "\r": "\\r", "\v": "\\v", "\f": "\\f"}[text[index]]
        diag.raise_error(
            "NEWLINE_NOT_ALLOWED",
            f"Newline ({found}) at column {index + 1}. "
            "StrictIR source is a single-line stream with no line breaks.",
            offset=index,
            found=found,
        )
    return text


def tokenize(source: str, *, allow_trailing_newline: bool = False) -> list[Token]:
    """Turn StrictIR source into tokens, or raise CompileError."""
    text = check_physical_constraints(
        source, allow_trailing_newline=allow_trailing_newline
    )
    tokens: list[Token] = []
    i = 0
    length = len(text)

    while i < length:
        ch = text[i]

        if ch in " \t":
            i += 1
            continue

        if not ch.isascii():
            diag.raise_error(
                "NON_ASCII_CHARACTER",
                f"Non-ASCII character {ch!r} (U+{ord(ch):04X}) at column {i + 1}. "
                "Identifiers, enum values and entity names must be ASCII "
                "(human-readable names belong in the dictionary layer).",
                offset=i,
                character=ch,
                codepoint=f"U+{ord(ch):04X}",
            )

        opener = next((o for o in COMMENT_OPENERS if text.startswith(o, i)), None)
        if opener is not None:
            diag.raise_error(
                "COMMENT_NOT_ALLOWED",
                f"Comment opener {opener!r} at column {i + 1}. "
                "StrictIR defines no comment syntax; explanatory text belongs in "
                "the dictionary layer.",
                offset=i,
                opener=opener,
            )

        # Compact-encoding sigils. They are accepted whichever encoding the
        # source is written in, and lex to the very same tokens as their word
        # spellings -- so the parser has one grammar and the round trip between
        # encodings cannot drift.
        if ch in SIGIL_TO_KEYWORD:
            keyword = SIGIL_TO_KEYWORD[ch]
            kind = TokenKind.TEST if keyword == "#T" else TokenKind.DIRECTIVE
            tokens.append(Token(kind, keyword, i))
            i += 1
            continue

        # The #T assertion marker. `#` is otherwise a comment character, so it is
        # only legal in this exact combination.
        if ch == "#":
            if text.startswith("#T", i):
                tokens.append(Token(TokenKind.TEST, "#T", i))
                i += 2
                continue
            diag.raise_error(
                "COMMENT_NOT_ALLOWED",
                f"'#' at column {i + 1} is only valid as the '#T' test assertion "
                "marker; StrictIR defines no comment syntax.",
                offset=i,
                opener="#",
            )

        if ch == "@":
            start = i
            i += 1
            if i < length and _ident_start(text[i]):
                while i < length and _ident_part(text[i]):
                    i += 1
                tokens.append(Token(TokenKind.DIRECTIVE, text[start:i], start))
            else:
                tokens.append(Token(TokenKind.PUNCT, "@", start))
            continue

        if _ident_start(ch):
            start = i
            while i < length and _ident_part(text[i]):
                i += 1
            tokens.append(Token(TokenKind.IDENT, text[start:i], start))
            continue

        if ch.isdigit():
            start = i
            while i < length and text[i].isdigit():
                i += 1
            # A duration is digits plus a unit suffix that is not the start of a
            # longer identifier, so `30m` is a duration but `30men` is invalid.
            if (
                i < length
                and text[i] in DURATION_SUFFIXES
                and not (i + 1 < length and _ident_part(text[i + 1]))
            ):
                i += 1
                tokens.append(Token(TokenKind.DURATION, text[start:i], start))
            else:
                tokens.append(Token(TokenKind.NUMBER, text[start:i], start))
            continue

        if ch == "'":
            start = i
            i += 1
            while i < length and text[i] != "'":
                if not text[i].isascii():
                    diag.raise_error(
                        "NON_ASCII_CHARACTER",
                        f"Non-ASCII character in string literal at column {i + 1}.",
                        offset=i,
                        character=text[i],
                    )
                i += 1
            if i >= length:
                diag.raise_error(
                    "UNEXPECTED_EOF",
                    f"Unterminated string literal opened at column {start + 1}.",
                    offset=start,
                )
            i += 1
            tokens.append(Token(TokenKind.STRING, text[start + 1 : i - 1], start))
            continue

        punct = next((p for p in PUNCTUATION if text.startswith(p, i)), None)
        if punct is not None:
            tokens.append(Token(TokenKind.PUNCT, punct, i))
            i += len(punct)
            continue

        diag.raise_error(
            "INVALID_CHARACTER",
            f"Character {ch!r} at column {i + 1} is not part of the StrictIR alphabet.",
            offset=i,
            character=ch,
        )

    tokens.append(Token(TokenKind.EOF, "", length))
    return tokens
