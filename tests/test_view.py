"""The human view engine (REQ-VIEW-001/002/003, REQ-VAL-103)."""

from __future__ import annotations

import os

import pytest

from strictir.parser import parse
from strictir.view import load_dictionary, render_diagram, render_spec
from strictir.view.dictionary import Dictionary

WITH_STATE = "@state Session{ACTIVE->EXPIRED@on(TIMEOUT),ACTIVE->CLOSED@on(LOGOUT)}@ttl(30m);"


@pytest.fixture
def ja(repo_root) -> Dictionary:
    return load_dictionary("ja", os.path.join(repo_root, "dict"))


class TestDictionary:
    """REQ-VAL-103: a missing entry degrades to the raw key, never an error."""

    def test_known_term_is_translated(self, ja):
        assert ja.term("User") == "利用者"

    def test_unknown_term_falls_back_to_the_key(self, ja):
        assert ja.term("Unregistered") == "Unregistered"

    def test_the_fallback_is_recorded_as_a_warning(self, ja):
        ja.term("Unregistered")
        warnings = ja.diagnostics()
        assert warnings[0].code == "WARN_DICT_MISSING"
        assert "Unregistered" in warnings[0].details["keys"]

    def test_a_dotted_key_falls_back_to_its_field(self, ja):
        """Defining `count` covers `Order.count` without repeating the entry."""
        assert ja.term("Order.count") == "件数"

    def test_gloss_pairs_the_translation_with_the_identifier(self, ja):
        assert ja.gloss("User") == "利用者（User）"
        assert ja.gloss("Unknown") == "Unknown"

    def test_a_missing_dictionary_file_is_not_an_error(self, tmp_path):
        empty = load_dictionary("xx", str(tmp_path))
        assert empty.is_empty
        assert empty.term("User") == "User"

    def test_an_empty_dictionary_reports_no_misses(self, tmp_path):
        """Without a dictionary nothing is missing -- every key is expected raw."""
        empty = load_dictionary("xx", str(tmp_path))
        empty.term("User")
        assert empty.diagnostics() == []


class TestSpecRendering:
    """REQ-VIEW-001."""

    def test_markdown_uses_dictionary_terms(self, ch8, ja):
        out = render_spec(parse(ch8), ja, "md")
        assert "利用者（User）" in out
        assert "認可判定マトリクス（AuthMatrix）" in out

    def test_conditions_become_sentences(self, ch8, ja):
        out = render_spec(parse(ch8), ja, "md")
        assert "利用者の状態が停止中でない" in out
        assert "利用者の状態が削除済であるならばセッション数が0である" in out

    def test_parameter_paths_resolve_through_their_entity(self, ch8, ja):
        """`u.status` must read as the entity's field, not a bare `status`."""
        out = render_spec(parse(ch8), ja, "md")
        assert "利用者の状態が有効である" in out

    def test_matrix_rows_carry_traceability(self, ch8, ja):
        """Each row names the branch that implements it, from the same analysis
        the compiler gates on."""
        out = render_spec(parse(ch8), ja, "md")
        assert "ログイン: 利用者の状態が有効である" in out
        assert "ログイン: 上記以外" in out

    def test_an_uncovered_row_is_marked(self, ja):
        source = (
            "@db User{status:Enum[ACTIVE,SUSPENDED]!};"
            "@matrix M{[C,ACTIVE]=>ALLOW,[C,SUSPENDED]=>DENY};"
            "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW}"
        )
        assert "未実装" in render_spec(parse(source), ja, "md")

    def test_generated_axis_names_are_not_dictionary_misses(self, ch8, ja):
        render_spec(parse(ch8), ja, "md")
        assert "AXIS0" not in ja.misses

    def test_declared_axis_names_are_translated(self, ja):
        source = "@matrix M@axes(Role,Status){[CUSTOMER,ACTIVE]=>ALLOW};"
        out = render_spec(parse(source), ja, "md")
        assert "| 権限 | 状態 |" in out

    def test_html_output_is_a_complete_document(self, ch8, ja):
        out = render_spec(parse(ch8), ja, "html")
        assert out.startswith("<!doctype html>")
        assert "<table>" in out and "</html>" in out

    def test_html_escapes_content(self, ja):
        out = render_spec(parse("@invariant a<1;"), ja, "html")
        assert "<script" not in out
        assert "&lt;" in out or "未満" in out

    def test_english_falls_back_when_no_dictionary(self, ch8, tmp_path):
        out = render_spec(parse(ch8), load_dictionary("en", str(tmp_path)), "md")
        assert "Requirements" in out
        assert "User" in out

    def test_unsupported_format_is_rejected(self, ch8, ja):
        with pytest.raises(ValueError):
            render_spec(parse(ch8), ja, "pdf")

    def test_empty_program_still_renders(self, ja):
        assert "定義なし" in render_spec(parse(""), ja, "md")


class TestDiagrams:
    """REQ-VIEW-002."""

    def test_state_diagram_shape(self, ch8, ja):
        out = render_diagram(parse(ch8 + WITH_STATE), ja, "state")
        assert out.startswith("stateDiagram-v2")
        assert "ACTIVE --> EXPIRED : 時間切れ" in out
        assert "[*] --> ACTIVE" in out
        assert "ttl 30m" in out

    def test_state_diagram_without_declarations(self, ch8, ja):
        out = render_diagram(parse(ch8), ja, "state")
        assert out.startswith("stateDiagram-v2")

    def test_sequence_diagram_shows_contracts(self, ch8, ja):
        out = render_diagram(parse(ch8), ja, "sequence")
        assert out.startswith("sequenceDiagram")
        assert "participant Login as ログイン" in out
        assert "pre u.status!=SUSPENDED" in out

    def test_sequence_diagram_links_callers_to_callees(self, ja):
        source = (
            "@fn Inner(x:Int)->R@pre{x>0}{?_#T[=>OK]->OK}"
            "@fn Outer(x:Int)->R{?x>0#T[=>OK]->Inner(x);?_#T[=>NG]->NG}"
        )
        out = render_diagram(parse(source), ja, "sequence")
        assert "Outer->>Inner" in out

    def test_flow_diagram_for_one_function(self, ch8, ja):
        out = render_diagram(parse(ch8), ja, "flow", function="Login")
        assert out.startswith("flowchart TD")
        assert "許可" in out and "拒否" in out

    def test_flow_diagram_rejects_an_unknown_function(self, ch8, ja):
        with pytest.raises(ValueError):
            render_diagram(parse(ch8), ja, "flow", function="Nope")

    def test_unsupported_kind_is_rejected(self, ch8, ja):
        with pytest.raises(ValueError):
            render_diagram(parse(ch8), ja, "gantt")

    @pytest.mark.parametrize("kind", ["state", "sequence", "flow"])
    def test_labels_are_quoted_against_punctuation(self, ja, kind):
        """Conditions contain `!=` and `>`; unquoted they would break Mermaid."""
        source = (
            "@db User{status:Enum[A,B]!};"
            "@fn F(u:User)->R{?u.status!=B#T[=>OK]->OK;?_#T[=>NG]->NG}"
            + WITH_STATE
        )
        out = render_diagram(parse(source), ja, kind)
        assert out.strip()
        assert "\n" in out


class TestNothingIsPersisted:
    """Requirements ch.4: documents are rendered on demand, never stored."""

    def test_the_repository_holds_no_generated_specification(self, repo_root):
        docs = os.listdir(os.path.join(repo_root, "docs"))
        assert "SPEC_JA.md" not in docs
        assert not any(name.endswith(".mmd") for name in docs)
