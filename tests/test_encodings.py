"""Round-trip guarantees for the surface encodings.

`decode(encode(ast)) == ast` in both encodings is what makes it safe to have more
than one surface form. If it ever breaks, the two forms have silently become two
languages.
"""

from __future__ import annotations

import re

import pytest

from strictir.diagnostics import CompileError
from strictir.encode import (
    COMPACT,
    SIGIL_TO_KEYWORD,
    STRICT,
    render_compact,
    render_pretty,
    render_strict,
)
from strictir.parser import parse

# Programs chosen to reach every emitter branch: enums, implications, payloads,
# nested control flow, every @fn modifier, state machines, precedence.
PROGRAMS = [
    "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};",
    "@db Empty{};",
    "@invariant User.status==DELETED=>Session.count==0;",
    "@invariant a==1&&b==2||c==3;",
    "@invariant (a||b)&&c;",
    "@invariant a==1=>b==2=>c==3;",
    "@invariant !(a==1);",
    "@invariant Session.count>=0;",
    "@matrix M{[A,B]=>OK,[A,C]=>NG(ERR_X)};",
    "@matrix M@axes(Role,Status){[A,B]=>OK};",
    "@state S{A->B@on(E),B->C}@ttl(30m);",
    "@fn F()->R{?_->OK}",
    "@fn F(a:Int,b:Str)->Res@pre{a>0}@post{b!='' }{?a==1->OK;?_->NG}",
    "@fn F()->R@ext@timeout(5s)@fallback{ERR}{?_->OK}",
    "@fn F(u:User)->R{?u.a==1->{?u.b==2->OK;?_->NG};?_->NG}",
    "@fn F(u:User)->R{?_->u.status=DELETED,Session.count=0,OK}",
    "@fn F(u:User)->R{@guard{u.a!=X};OK}",
    "@fn F(u:User)->R{?_->Session.count+=1,OK}",
    "@fn G(x:Int)->R{?_->OK}@fn F(x:Int)->R{?_->G(x)}",
    "@fn F()->R{?a==1#T[A,B=>OK]->OK}",
    "@fn F()->R{?a==1#T[=>]->OK}",
]

CH8 = (
    "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};"
    "@invariant User.status==DELETED=>Session.count==0;"
    "@matrix AuthMatrix{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY(ERR_SUSPENDED)};"
    "@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}"
    "{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}"
)

ALL_PROGRAMS = [*PROGRAMS, CH8]


def fold(pretty: str) -> str:
    """Undo prettification: drop each line break and the indentation after it."""
    return re.sub(r"\n\s*", "", pretty)


@pytest.mark.parametrize("source", ALL_PROGRAMS)
class TestRoundTrip:
    def test_strict_round_trips(self, source):
        tree = parse(source)
        assert parse(render_strict(tree)) == tree

    def test_compact_round_trips(self, source):
        tree = parse(source)
        assert parse(render_compact(tree)) == tree

    def test_both_encodings_denote_the_same_tree(self, source):
        tree = parse(source)
        assert parse(render_compact(tree)) == parse(render_strict(tree))

    def test_rendering_is_idempotent(self, source):
        """A canonical form must be a fixed point, or `build` output is unstable."""
        once = render_strict(parse(source))
        assert render_strict(parse(once)) == once

    def test_pretty_folds_back_to_the_same_tree(self, source):
        """Prettified output is a view, not a file format.

        It contains newlines, so it is deliberately *not* valid StrictIR -- feeding
        it back in must fail REQ-SYN-001. What has to hold is that folding the
        indentation out recovers the very same program, which is what makes the
        debugging view an honest picture of the source.
        """
        tree = parse(source)
        pretty = render_pretty(tree)
        assert parse(fold(pretty)) == tree

    def test_pretty_output_is_not_itself_valid_strictir(self, source):
        pretty = render_pretty(parse(source))
        if "\n" not in pretty:
            pytest.skip("single declaration renders without a line break")
        with pytest.raises(CompileError) as excinfo:
            parse(pretty)
        assert excinfo.value.diagnostic.code == "NEWLINE_NOT_ALLOWED"

    def test_the_stream_stays_single_line(self, source):
        tree = parse(source)
        assert "\n" not in render_strict(tree)
        assert "\n" not in render_compact(tree)


class TestChapter8IsCanonical:
    def test_strict_reproduces_the_sample_byte_for_byte(self):
        """The requirements sample is already in canonical strict form."""
        assert render_strict(parse(CH8)) == CH8

    def test_compact_uses_the_sigils(self):
        compact = render_compact(parse(CH8))
        assert compact.startswith("$User{")
        assert "%User.status" in compact
        assert "^AuthMatrix{" in compact
        assert "`Login(" in compact
        assert '"{u.status!=SUSPENDED}' in compact
        assert "~[ACTIVE=>ALLOW]" in compact

    def test_compact_is_shorter(self):
        tree = parse(CH8)
        assert len(render_compact(tree)) < len(render_strict(tree))


class TestSigilTable:
    def test_every_sigil_is_a_single_character(self):
        for sigil in SIGIL_TO_KEYWORD:
            assert len(sigil) == 1

    def test_sigils_do_not_collide_with_operators(self):
        from strictir.lexer import COMMENT_OPENERS, PUNCTUATION

        reserved = set("".join(PUNCTUATION)) | set("".join(COMMENT_OPENERS)) | {"_", "'"}
        assert not (set(SIGIL_TO_KEYWORD) & reserved)

    def test_the_mapping_is_injective(self):
        values = list(SIGIL_TO_KEYWORD.values())
        assert len(values) == len(set(values))

    def test_sigils_are_accepted_in_either_encoding(self):
        """The lexer takes both spellings, which is why the round trip is safe."""
        assert parse("$User{id:ID!};") == parse("@db User{id:ID!};")
        assert parse("%a==1;") == parse("@invariant a==1;")

    def test_dialect_spelling(self):
        assert STRICT.keyword("@invariant") == "@invariant"
        assert COMPACT.keyword("@invariant") == "%"
        assert STRICT.lead("@db") == "@db "
        assert COMPACT.lead("@db") == "$"

    def test_keywords_without_a_sigil_stay_verbose(self):
        assert COMPACT.keyword("@state") == "@state"
        assert COMPACT.keyword("@fallback") == "@fallback"


class TestPrettify:
    """REQ-VIEW-003: a debugging view, never written back to a file."""

    def test_it_breaks_at_statement_boundaries(self):
        pretty = render_pretty(parse(CH8))
        assert "\n" in pretty
        assert "  ?u.status==ACTIVE" in pretty

    def test_indentation_is_configurable(self):
        pretty = render_pretty(parse(CH8), indent="    ")
        assert "    ?u.status==ACTIVE" in pretty

    def test_it_can_render_the_compact_dialect_too(self):
        pretty = render_pretty(parse(CH8), dialect=COMPACT)
        assert pretty.startswith("$User{")
        assert "\n" in pretty


class TestMinimalParentheses:
    """Emitting more parentheses than needed costs tokens; emitting fewer breaks."""

    @pytest.mark.parametrize(
        "source,expected",
        [
            ("@invariant a==1&&b==2;", "@invariant a==1&&b==2;"),
            ("@invariant (a==1)&&(b==2);", "@invariant a==1&&b==2;"),
            ("@invariant (a||b)&&c;", "@invariant (a||b)&&c;"),
            ("@invariant a||b&&c;", "@invariant a||b&&c;"),
            ("@invariant (a||b)||c;", "@invariant a||b||c;"),
        ],
    )
    def test_only_necessary_parentheses_survive(self, source, expected):
        assert render_strict(parse(source)) == expected
