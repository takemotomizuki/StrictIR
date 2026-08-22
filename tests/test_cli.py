"""The command line interface and the example corpus.

The examples double as acceptance cases: one file per diagnostic, each asserted
to produce exactly the code it is named for.
"""

from __future__ import annotations

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout

import pytest

from strictir.cli import EXIT_OK, EXIT_REJECTED, main


def run(*argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def examples(repo_root):
    return os.path.join(repo_root, "examples")


@pytest.fixture
def dict_dir(repo_root):
    return os.path.join(repo_root, "dict")


def example(examples, name) -> str:
    return os.path.join(examples, name)


# --------------------------------------------------------------------------
# The example corpus
# --------------------------------------------------------------------------

EXPECTED_ERRORS = {
    "err_newline.sir": "NEWLINE_NOT_ALLOWED",
    "err_comment.sir": "COMMENT_NOT_ALLOWED",
    "err_non_ascii.sir": "NON_ASCII_CHARACTER",
    "err_matrix_incomplete.sir": "MATRIX_INCOMPLETE",
    "err_test_missing.sir": "TEST_ASSERTION_MISMATCH",
    "err_invariant.sir": "INVARIANT_VIOLATION",
    "err_precondition.sir": "PRE_CONDITION_UNSATISFIED",
}

CLEAN = ["auth.sir", "auth.compact.sir", "full.sir", "warn_autofix.sir"]


class TestExampleCorpus:
    @pytest.mark.parametrize("name,code", sorted(EXPECTED_ERRORS.items()))
    def test_each_broken_example_reports_its_own_code(self, examples, name, code):
        status, out, _ = run("build", example(examples, name), "--json")
        assert status == EXIT_REJECTED
        assert json.loads(out)["error_code"] == code

    @pytest.mark.parametrize("name", CLEAN)
    def test_valid_examples_pass(self, examples, name):
        status, out, _ = run("check", example(examples, name), "--json")
        assert status == EXIT_OK, out
        assert json.loads(out)["status"] == "OK"

    @pytest.mark.parametrize("name", CLEAN + sorted(EXPECTED_ERRORS))
    def test_only_the_newline_example_ends_with_one(self, examples, name):
        """REQ-SYN-001 is a property of the files on disk, not just the lexer."""
        with open(example(examples, name), "rb") as handle:
            data = handle.read()
        has_newline = data.endswith(b"\n")
        assert has_newline == (name == "err_newline.sir")

    def test_the_sample_matches_the_requirements_document_verbatim(
        self, examples, ch8
    ):
        with open(example(examples, "auth.sir"), encoding="utf-8") as handle:
            assert handle.read() == ch8

    def test_both_encodings_of_the_sample_agree(self, examples):
        _, strict, _ = run("build", example(examples, "auth.sir"), "--emit", "ast")
        _, compact, _ = run(
            "build", example(examples, "auth.compact.sir"), "--emit", "ast"
        )
        assert json.loads(strict) == json.loads(compact)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


class TestBuild:
    def test_emits_the_canonical_stream(self, examples, ch8):
        status, out, _ = run("build", example(examples, "auth.sir"))
        assert status == EXIT_OK
        assert out.strip() == ch8

    def test_compact_emission_uses_sigils(self, examples):
        _, out, _ = run("build", example(examples, "auth.sir"), "--emit", "compact")
        assert out.startswith("$User{")

    def test_ast_emission_omits_offsets(self, examples):
        """The tree is what the two encodings have in common; offsets are not."""
        _, out, _ = run("build", example(examples, "auth.sir"), "--emit", "ast")
        assert "offset" not in out
        assert json.loads(out)["kind"] == "Program"

    def test_json_response_carries_the_repaired_source(self, examples):
        _, out, _ = run("build", example(examples, "warn_autofix.sir"), "--json")
        payload = json.loads(out)
        assert payload["status"] == "OK"
        assert "@ttl(30m)" in payload["source"]
        assert "@fallback{ERR_UNAVAILABLE}" in payload["source"]

    def test_warnings_are_listed_without_failing(self, examples):
        status, out, _ = run("build", example(examples, "warn_autofix.sir"), "--json")
        assert status == EXIT_OK
        assert len(json.loads(out)["warnings"]) == 3


class TestNewlineHandling:
    def test_trailing_newline_is_rejected_by_default(self, examples):
        status, out, _ = run("build", example(examples, "err_newline.sir"), "--json")
        assert status == EXIT_REJECTED
        assert json.loads(out)["error_code"] == "NEWLINE_NOT_ALLOWED"

    def test_the_flag_is_needed_to_tolerate_it(self, examples):
        status, _, _ = run(
            "check", example(examples, "err_newline.sir"), "--allow-trailing-newline"
        )
        assert status == EXIT_OK


class TestView:
    def test_markdown_render(self, examples, dict_dir):
        status, out, _ = run(
            "view", example(examples, "auth.sir"), "--dict", dict_dir
        )
        assert status == EXIT_OK
        assert "# 要件定義書" in out
        assert "利用者（User）" in out

    def test_html_render(self, examples, dict_dir):
        _, out, _ = run(
            "view", example(examples, "auth.sir"), "--format", "html", "--dict", dict_dir
        )
        assert out.startswith("<!doctype html>")

    def test_missing_dictionary_entries_are_warned_not_fatal(self, examples, tmp_path):
        status, out, err = run(
            "view", example(examples, "full.sir"), "--dict", str(tmp_path)
        )
        assert status == EXIT_OK
        assert "Requirements" in out or "要件定義書" in out

    def test_a_rejected_program_is_not_rendered(self, examples, dict_dir):
        status, out, _ = run(
            "view", example(examples, "err_invariant.sir"), "--dict", dict_dir
        )
        assert status == EXIT_REJECTED
        assert out == ""


class TestDiagram:
    @pytest.mark.parametrize("kind", ["state", "sequence", "flow"])
    def test_each_kind_renders(self, examples, dict_dir, kind):
        status, out, _ = run(
            "diagram", example(examples, "full.sir"), "--kind", kind, "--dict", dict_dir
        )
        assert status == EXIT_OK
        assert out.strip()

    def test_fenced_output_is_markdown_ready(self, examples, dict_dir):
        _, out, _ = run(
            "diagram", example(examples, "full.sir"), "--fenced", "--dict", dict_dir
        )
        assert out.startswith("```mermaid")
        assert out.rstrip().endswith("```")

    def test_unknown_function_is_a_usage_error(self, examples, dict_dir):
        status, _, err = run(
            "diagram", example(examples, "full.sir"), "--kind", "flow",
            "--function", "Nope", "--dict", dict_dir,
        )
        assert status == 2
        assert "Nope" in err


class TestFmt:
    def test_it_indents_for_reading(self, examples):
        status, out, _ = run("fmt", example(examples, "auth.sir"))
        assert status == EXIT_OK
        assert "\n" in out

    def test_it_does_not_write_back(self, examples, ch8):
        """REQ-VIEW-003 is explicit that the prettified form is display only."""
        run("fmt", example(examples, "auth.sir"))
        with open(example(examples, "auth.sir"), encoding="utf-8") as handle:
            assert handle.read() == ch8

    def test_it_shows_auto_injected_defaults(self, examples):
        _, out, _ = run("fmt", example(examples, "warn_autofix.sir"))
        assert "@ttl(30m)" in out
        assert "ERR_UNAVAILABLE" in out

    def test_it_can_show_the_compact_dialect(self, examples):
        _, out, _ = run("fmt", example(examples, "auth.sir"), "--encoding", "compact")
        assert out.startswith("$User{")


class TestTranspileCommand:
    def test_it_writes_files(self, examples, dict_dir, tmp_path):
        status, out, _ = run(
            "transpile", example(examples, "auth.sir"), "--target", "python",
            "-o", str(tmp_path), "--dict", dict_dir,
        )
        assert status == EXIT_OK
        assert (tmp_path / "auth.py").exists()
        assert (tmp_path / "test_auth.py").exists()

    def test_it_refuses_a_rejected_program(self, examples, dict_dir, tmp_path):
        status, _, err = run(
            "transpile", example(examples, "err_invariant.sir"), "--target", "python",
            "-o", str(tmp_path), "--dict", dict_dir,
        )
        assert status == EXIT_REJECTED
        assert "REQ-TRP-001" in err
        assert not list(tmp_path.iterdir())

    def test_it_prints_to_stdout_without_an_output_directory(self, examples, dict_dir):
        status, out, _ = run(
            "transpile", example(examples, "auth.sir"), "--target", "rust",
            "--dict", dict_dir,
        )
        assert status == EXIT_OK
        assert "pub fn login" in out


class TestTokensCommand:
    def test_it_compares_the_encodings(self, examples):
        status, out, err = run("tokens", example(examples, "full.sir"))
        assert status == EXIT_OK
        assert "strict" in out and "compact" in out


class TestCodesCommand:
    def test_text_listing(self):
        status, out, _ = run("codes")
        assert status == EXIT_OK
        assert "MATRIX_INCOMPLETE" in out

    def test_json_listing_matches_the_registry(self):
        from strictir import diagnostics as diag

        _, out, _ = run("codes", "--json")
        assert set(json.loads(out)) == set(diag.CODES)


class TestMultiCellBranches:
    """One branch may carry several `#T` assertions for different rows."""

    def test_a_branch_can_cover_more_than_one_matrix_row(self, examples):
        """`full.sir`'s admin branch covers both admin rows at once."""
        status, out, _ = run("check", example(examples, "full.sir"), "--json")
        assert status == EXIT_OK, out

    def test_assertions_are_not_merged_into_one_pattern(self):
        """Merging would demand one row hold ACTIVE and SUSPENDED together."""
        from strictir.compiler import compile_source

        source = (
            "@db User{role:Enum[CUSTOMER,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};"
            "@matrix M{[ADMIN,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,"
            "[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
            "@fn F(u:User)->R@matrix(M)"
            "{?u.role==ADMIN#T[ADMIN,ACTIVE=>ALLOW]#T[ADMIN,SUSPENDED=>ALLOW]->ALLOW;"
            "?u.status==ACTIVE#T[CUSTOMER,ACTIVE=>ALLOW]->ALLOW;"
            "?_#T[CUSTOMER,SUSPENDED=>DENY]->DENY}"
        )
        assert compile_source(source).ok
