"""Target code generation (REQ-TRP-001/002/003).

The strong tests here compile the generated code with the real toolchains and
run the generated tests. Checking that output "looks right" catches far less --
a stray brace or a mistyped enum reference passes any string assertion and fails
the compiler. Those tests skip when a toolchain is absent so the suite stays
portable.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from strictir.compiler import compile_source
from strictir.transpile import NotVerified, transpile
from strictir.transpile.base import build_model, branch_cases
from strictir.view import load_dictionary


@pytest.fixture
def ja(repo_root):
    return load_dictionary("ja", os.path.join(repo_root, "dict"))


@pytest.fixture
def generated(ch8, ja, tmp_path):
    """All three targets, written to a temporary directory."""
    result = compile_source(ch8)
    assert result.ok
    for target in ("python", "typescript", "rust"):
        transpile(
            result.program, ja, target, "auth", verified=result.ok
        ).write(str(tmp_path))
    return tmp_path


def _run(command, cwd):
    return subprocess.run(
        command, cwd=str(cwd), capture_output=True, text=True, timeout=180
    )


class TestVerificationGate:
    """REQ-TRP-001: only a program that passed validation may be transpiled."""

    def test_unverified_program_is_refused(self, ch8, ja):
        program = compile_source(ch8).program
        with pytest.raises(NotVerified):
            transpile(program, ja, "python")

    def test_unknown_target_is_refused(self, ch8, ja):
        program = compile_source(ch8).program
        with pytest.raises(ValueError):
            transpile(program, ja, "cobol", verified=True)


class TestPython:
    def test_generated_module_imports_and_runs(self, generated):
        result = _run([sys.executable, "-c", "import auth; print(auth.login)"], generated)
        assert result.returncode == 0, result.stderr

    def test_generated_tests_pass(self, generated):
        result = _run([sys.executable, "-m", "pytest", "-q", "test_auth.py"], generated)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "passed" in result.stdout

    def test_precondition_is_enforced_at_runtime(self, generated):
        """REQ-TRP-002: the contract is real code, not a comment."""
        script = (
            "import auth\n"
            "try:\n"
            "    auth.login(auth.User(id='x', status=auth.UserStatus.SUSPENDED))\n"
            "except auth.ContractError as exc:\n"
            "    print('RAISED', exc)\n"
        )
        result = _run([sys.executable, "-c", script], generated)
        assert "RAISED" in result.stdout, result.stdout + result.stderr
        assert "u.status!=SUSPENDED" in result.stdout

    def test_allowed_input_returns_the_declared_outcome(self, generated):
        script = (
            "import auth\n"
            "r = auth.login(auth.User(id='x', status=auth.UserStatus.ACTIVE))\n"
            "print(r.outcome.value)\n"
        )
        result = _run([sys.executable, "-c", script], generated)
        assert result.stdout.strip() == "ALLOW", result.stderr

    def test_docstrings_come_from_the_dictionary(self, generated):
        source = (generated / "auth.py").read_text(encoding="utf-8")
        assert "ログイン（Login）" in source
        assert "利用者の状態（User.status）" in source

    def test_enum_value_used_but_not_declared_is_included(self, generated):
        """The sample tests DELETED against an enum that does not list it."""
        source = (generated / "auth.py").read_text(encoding="utf-8")
        assert "DELETED" in source
        assert "inferred" in source


class TestTypeScript:
    @pytest.mark.skipif(shutil.which("tsc") is None, reason="tsc not installed")
    def test_it_compiles_under_strict_mode(self, generated):
        result = _run(
            ["tsc", "--noEmit", "--strict", "--target", "es2020", "auth.ts"], generated
        )
        assert result.returncode == 0, result.stdout + result.stderr

    @pytest.mark.skipif(shutil.which("tsc") is None, reason="tsc not installed")
    def test_the_generated_test_file_compiles(self, generated):
        """Without vitest installed, type-checking is still worth doing."""
        result = _run(
            ["tsc", "--noEmit", "--strict", "--target", "es2020", "--types", "",
             "--skipLibCheck", "auth.test.ts"],
            generated,
        )
        # vitest itself is not installed, so only its import may fail.
        assert "auth.ts" not in result.stdout

    def test_jsdoc_comes_from_the_dictionary(self, generated):
        source = (generated / "auth.ts").read_text(encoding="utf-8")
        assert "ログイン（Login）" in source
        assert "@throws {ContractError} @pre u.status!=SUSPENDED" in source

    def test_strict_equality_is_used(self, generated):
        source = (generated / "auth.ts").read_text(encoding="utf-8")
        assert "===" in source and "!==" in source


class TestRust:
    @pytest.mark.skipif(shutil.which("rustc") is None, reason="rustc not installed")
    def test_it_compiles_without_warnings(self, generated):
        result = _run(
            ["rustc", "--crate-type", "lib", "--edition", "2021", "-o",
             os.devnull, "auth.rs"],
            generated,
        )
        assert result.returncode == 0, result.stderr
        assert "warning" not in result.stderr, result.stderr

    @pytest.mark.skipif(shutil.which("rustc") is None, reason="rustc not installed")
    def test_generated_tests_pass(self, generated, tmp_path):
        binary = str(tmp_path / "authtest")
        build = _run(
            ["rustc", "--test", "--edition", "2021", "-o", binary, "auth.rs"], generated
        )
        assert build.returncode == 0, build.stderr
        run = _run([binary], generated)
        assert run.returncode == 0, run.stdout
        assert "test result: ok" in run.stdout

    def test_doc_comments_come_from_the_dictionary(self, generated):
        source = (generated / "auth.rs").read_text(encoding="utf-8")
        assert "/// ログイン（Login）" in source
        assert "@pre `u.status!=SUSPENDED`" in source

    def test_tests_live_beside_the_code(self, generated):
        source = (generated / "auth.rs").read_text(encoding="utf-8")
        assert "#[cfg(test)]" in source
        assert not (generated / "auth_test.rs").exists()


class TestCaseSynthesis:
    """Inputs come from each branch's own path conditions."""

    def test_inputs_satisfy_the_branch_condition(self, ch8, ja):
        program = compile_source(ch8).program
        model = build_model(program, ja)
        cases = branch_cases(model, program.function("Login"))
        active = next(c for c in cases if c.label == "active")
        assert active.arguments["u"]["status"] == "ACTIVE"
        assert active.expected.name == "ALLOW"

    def test_a_branch_unreachable_under_its_own_contract_is_marked(self, ch8, ja):
        """`@pre status!=SUSPENDED` plus a two-value enum leaves the default
        branch of the chapter-8 sample unreachable."""
        program = compile_source(ch8).program
        model = build_model(program, ja)
        cases = branch_cases(model, program.function("Login"))
        default = next(c for c in cases if c.label == "default")
        assert not default.reachable

    def test_unreachable_cases_are_skipped_not_asserted(self, generated):
        python_tests = (generated / "test_auth.py").read_text(encoding="utf-8")
        assert "pytest.skip" in python_tests
        assert "unreachable" in python_tests

    def test_reachable_branches_produce_real_assertions(self, ja):
        source = (
            "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};"
            "@fn Check(u:User)->R"
            "{?u.status==ACTIVE#T[ACTIVE=>OK]->OK;?_#T[=>NG]->NG}"
        )
        result = compile_source(source)
        assert result.ok
        model = build_model(result.program, ja)
        cases = branch_cases(model, result.program.function("Check"))
        assert all(c.reachable for c in cases)
        assert {c.arguments["u"]["status"] for c in cases} == {"ACTIVE", "SUSPENDED"}


class TestAllTargetsAgree:
    @pytest.mark.parametrize("target", ["python", "typescript", "rust"])
    def test_every_target_emits_the_contract(self, ch8, ja, target):
        result = compile_source(ch8)
        files = transpile(result.program, ja, target, "auth", verified=True).files
        combined = "\n".join(files.values())
        assert "u.status!=SUSPENDED" in combined

    @pytest.mark.parametrize("target", ["python", "typescript", "rust"])
    def test_every_target_names_both_outcomes(self, ch8, ja, target):
        result = compile_source(ch8)
        combined = "\n".join(
            transpile(result.program, ja, target, "auth", verified=True).files.values()
        )
        assert "ALLOW" in combined and "DENY" in combined
