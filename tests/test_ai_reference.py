"""Drift control on the model-facing reference.

`docs/AI_REFERENCE.md` is what a model reads to learn the language. A reference
that describes a compiler which does not exist is worse than none at all: the
model follows it, the build fails, and the error blames the model. So the file
is generated, and these tests check that what it claims is true.
"""

from __future__ import annotations

import importlib.util
import os
import re

import pytest

from strictir import diagnostics as diag
from strictir.compiler import compile_source
from strictir.encode.dialect import SIGIL_TO_KEYWORD


@pytest.fixture(scope="session")
def generator(repo_root):
    path = os.path.join(repo_root, "tools", "gen_ai_reference.py")
    spec = importlib.util.spec_from_file_location("gen_ai_reference", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def reference(repo_root):
    path = os.path.join(repo_root, "docs", "AI_REFERENCE.md")
    assert os.path.exists(path), "run tools/gen_ai_reference.py -o docs/AI_REFERENCE.md"
    return open(path, encoding="utf-8").read()


class TestTheFileIsCurrent:
    def test_it_matches_what_the_generator_produces(self, generator, reference):
        """A stale reference is a wrong reference."""
        assert generator.build() == reference


class TestEveryExampleIsReal:
    """Examples are compiled during generation; assert that here too."""

    def test_accepted_examples_compile(self, generator):
        for title, _, source in generator.EXAMPLES:
            result = compile_source(source)
            assert result.ok, f"{title}: {[e.code for e in result.errors]}"

    def test_rejected_examples_fail_with_the_stated_code(self, generator):
        for source, expected in generator.REJECTED:
            result = compile_source(source)
            assert not result.ok, source
            assert expected in [e.code for e in result.errors], source

    def test_examples_obey_the_rules_they_teach(self, generator):
        """The reference forbids newlines and non-ASCII; its examples must too."""
        for _, _, source in generator.EXAMPLES:
            assert "\n" not in source
            assert source.isascii()
        for source, _ in generator.REJECTED:
            assert "\n" not in source
            assert source.isascii()


class TestDiagnosticTableDoesNotDrift:
    def test_every_registered_code_appears(self, reference):
        documented = set(re.findall(r"`([A-Z_]{4,})`", reference))
        assert set(diag.CODES) <= documented

    def test_no_invented_codes_appear(self, reference):
        """A code the compiler never emits would send a model chasing nothing."""
        table = reference.split("## Diagnostics")[1]
        listed = set(re.findall(r"^\| `([A-Z_]+)`", table, re.M))
        assert listed == set(diag.CODES)

    def test_every_code_carries_a_remedy(self):
        """The ch.6 protocol is what a model repairs from; a name is not enough."""
        for code, spec in diag.CODES.items():
            assert spec.fix, f"{code} has no fix guidance"
            assert spec.fix.endswith("."), code

    def test_the_remedy_reaches_the_error_response(self):
        entry = diag.make("MATRIX_INCOMPLETE", "x", target_symbol="M").as_dict()
        assert entry["fix"] == diag.CODES["MATRIX_INCOMPLETE"].fix


class TestKeywordTableDoesNotDrift:
    def test_every_sigil_is_documented(self, reference):
        table = reference.split("## Keyword spellings")[1].split("##")[0]
        for sigil, keyword in SIGIL_TO_KEYWORD.items():
            assert f"`{sigil}`" in table, sigil
            assert f"`{keyword}`" in table, keyword


class TestItIsWrittenForModels:
    def test_it_is_ascii(self, reference):
        """English was measured cheaper, and the audience is a tokenizer."""
        assert reference.isascii()

    def test_it_fits_in_a_prompt(self, reference):
        """A reference too large to paste is one nobody pastes."""
        assert len(reference) < 20000, len(reference)

    def test_it_states_the_hard_rules_first(self, reference):
        head = reference[: reference.index("## Grammar")]
        assert "ONE LINE" in head
        assert "NO COMMENTS" in head
        assert "ASCII ONLY" in head
