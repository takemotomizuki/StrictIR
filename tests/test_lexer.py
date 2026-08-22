"""Physical syntax constraints (REQ-SYN-001 / 002 / 004)."""

from __future__ import annotations

import pytest

from strictir.diagnostics import CompileError
from strictir.lexer import TokenKind, tokenize


def code_of(excinfo) -> str:
    return excinfo.value.diagnostic.code


class TestNewlines:
    """REQ-SYN-001: a newline stops the compiler before anything else runs."""

    @pytest.mark.parametrize(
        "source",
        [
            "@db User{id:ID!};\n",
            "@db User{\nid:ID!};",
            "@db User{id:ID!};\r\n",
            "@db User{id:ID!};\r",
            "@db User{id:ID!};\x0b",
            "@db User{id:ID!};\x0c",
        ],
    )
    def test_any_line_break_is_rejected(self, source):
        with pytest.raises(CompileError) as excinfo:
            tokenize(source)
        assert code_of(excinfo) == "NEWLINE_NOT_ALLOWED"

    def test_reports_the_first_newline_position(self):
        with pytest.raises(CompileError) as excinfo:
            tokenize("@db A{x:ID!};\n@db B{y:ID!};")
        assert excinfo.value.diagnostic.offset == 13

    def test_newline_is_checked_before_other_errors(self):
        """A source with both a newline and a comment reports the newline.

        REQ-SYN-001 says the compiler does not run at all, so the newline check
        is a pre-pass rather than one lexer rule among many.
        """
        with pytest.raises(CompileError) as excinfo:
            tokenize("// comment\n@db A{x:ID!};")
        assert code_of(excinfo) == "NEWLINE_NOT_ALLOWED"

    def test_trailing_newline_may_be_tolerated_explicitly(self):
        tokens = tokenize("@db A{x:ID!};\n", allow_trailing_newline=True)
        assert tokens[-1].kind is TokenKind.EOF

    def test_tolerance_covers_only_a_single_trailing_break(self):
        with pytest.raises(CompileError) as excinfo:
            tokenize("@db A{x:ID!};\n\n", allow_trailing_newline=True)
        assert code_of(excinfo) == "NEWLINE_NOT_ALLOWED"


class TestComments:
    """REQ-SYN-002: comment syntax does not exist, so it is an error."""

    @pytest.mark.parametrize("source", [
        "@db A{x:ID!};// note",
        "@db A{x:ID!};/* note */",
        "@db A{x:ID!};-- note",
        "@db A{x:ID!};# note",
    ])
    def test_comment_openers_are_rejected(self, source):
        with pytest.raises(CompileError) as excinfo:
            tokenize(source)
        assert code_of(excinfo) == "COMMENT_NOT_ALLOWED"

    def test_hash_t_is_the_test_marker_not_a_comment(self):
        tokens = tokenize("#T[ACTIVE=>ALLOW]")
        assert tokens[0].kind is TokenKind.TEST
        assert tokens[0].value == "#T"

    def test_bare_hash_is_still_rejected(self):
        with pytest.raises(CompileError) as excinfo:
            tokenize("#X[a]")
        assert code_of(excinfo) == "COMMENT_NOT_ALLOWED"


class TestAscii:
    """REQ-SYN-004: identifiers and values are ASCII; names live in the dictionary."""

    @pytest.mark.parametrize("source", [
        "@db 利用者{id:ID!};",
        "@db User{id:ID!};@invariant User.status≠DELETED;",
        "@fn f()->R{?x==A->A→B}",
    ])
    def test_multibyte_characters_are_rejected(self, source):
        with pytest.raises(CompileError) as excinfo:
            tokenize(source)
        assert code_of(excinfo) == "NON_ASCII_CHARACTER"

    def test_reports_the_offending_codepoint(self):
        with pytest.raises(CompileError) as excinfo:
            tokenize("@db 利用者{id:ID!};")
        details = excinfo.value.diagnostic.details
        assert details["character"] == "利"
        assert details["codepoint"] == "U+5229"


class TestTokens:
    def test_directives_and_punctuation(self):
        tokens = tokenize("@db User{id:ID!}")
        kinds = [t.kind for t in tokens]
        assert kinds[0] is TokenKind.DIRECTIVE
        assert tokens[0].value == "@db"
        assert kinds[-1] is TokenKind.EOF

    def test_longest_match_punctuation(self):
        tokens = tokenize("a->b=>c==d!=e")
        values = [t.value for t in tokens if t.kind is TokenKind.PUNCT]
        assert values == ["->", "=>", "==", "!="]

    def test_durations_versus_numbers(self):
        tokens = tokenize("30m 30 5s 7d")
        assert [(t.kind, t.value) for t in tokens[:4]] == [
            (TokenKind.DURATION, "30m"),
            (TokenKind.NUMBER, "30"),
            (TokenKind.DURATION, "5s"),
            (TokenKind.DURATION, "7d"),
        ]

    def test_duration_suffix_does_not_swallow_an_identifier(self):
        tokens = tokenize("30men")
        assert tokens[0].kind is TokenKind.NUMBER
        assert tokens[1].value == "men"

    def test_offsets_are_column_positions(self):
        tokens = tokenize("@db User")
        assert tokens[0].offset == 0
        assert tokens[1].offset == 4
