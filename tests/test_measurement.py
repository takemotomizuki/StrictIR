"""Drift control on the measurement harness.

The encoding decisions rest on `docs/TOKENS.md`, so the variants it measures
must be the language this repository actually implements. A sigil table that
drifted out of sync here would produce numbers for a language that does not
exist -- and the numbers would still look plausible.
"""

from __future__ import annotations

import importlib.util
import os

import pytest

from strictir.encode import SIGIL_TO_KEYWORD, render_compact, render_strict
from strictir.parser import parse


@pytest.fixture(scope="module")
def harness(repo_root):
    path = os.path.join(repo_root, "tools", "measure_tokens.py")
    spec = importlib.util.spec_from_file_location("measure_tokens", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestVariantsAreRealStrictIR:
    @pytest.mark.parametrize("name", ["CH8", "LOWER", "SIGIL"])
    def test_ascii_variants_are_valid_strictir(self, harness, name):
        """A variant the compiler would reject is not a measurement of anything."""
        assert parse(getattr(harness, name)) is not None

    @pytest.mark.parametrize("name", ["UNICODE_OPS", "JAPANESE"])
    def test_the_rejected_variants_really_are_rejected(self, harness, name):
        """These two exist to price hypotheses the language does not accept.

        Their rejection is itself part of the finding: the wider character set
        costs more tokens *and* is outside REQ-SYN-004.
        """
        from strictir.diagnostics import CompileError

        with pytest.raises(CompileError) as excinfo:
            parse(getattr(harness, name))
        assert excinfo.value.diagnostic.code == "NON_ASCII_CHARACTER"

    def test_the_sigil_variant_is_the_lowercase_program(self, harness):
        """Variant 3 must differ from variant 2 only in keyword spelling."""
        assert parse(harness.SIGIL) == parse(harness.LOWER)

    def test_the_sigil_variant_matches_what_the_encoder_emits(self, harness):
        """The measured spelling has to be the one `strictir build` produces."""
        assert render_compact(parse(harness.LOWER)) == harness.SIGIL

    def test_the_lowercase_variant_is_the_sample_lowercased(self, harness):
        """Variant 2 isolates letter case; nothing else may differ."""
        expected = render_strict(parse(harness.CH8))
        # `#T` is a keyword rather than an identifier, so it keeps its case.
        assert harness.LOWER == expected.lower().replace("#t[", "#T[")


class TestScalingVariants:
    def test_the_generated_programs_parse(self, harness):
        sigil, intern_all, intern_rep = harness.build_scaled(3)
        assert parse(sigil) is not None
        # The interned forms carry a symbol-table segment that is not StrictIR, so
        # only the program part is checked.
        for text in (intern_all, intern_rep):
            assert parse(text.split(";", 1)[1] if text.startswith("^a:") else text)

    def test_the_sigil_scaling_form_uses_the_shipped_table(self, harness):
        sigil, _, _ = harness.build_scaled(1)
        assert render_compact(parse(sigil)) == sigil


class TestSigilTableIsSingleSourced:
    def test_the_harness_comment_names_the_shipped_sigils(self, harness, repo_root):
        path = os.path.join(repo_root, "tools", "measure_tokens.py")
        text = open(path, encoding="utf-8").read()
        for sigil in SIGIL_TO_KEYWORD:
            assert sigil in text, f"harness never exercises the {sigil!r} sigil"

    def test_no_retired_sigil_lingers(self, harness):
        """`&` and `<` were candidates that the grammar already uses."""
        assert "&" not in harness.SIGIL
        assert "<" not in harness.SIGIL
