"""The gatekeeper checks: REQ-VAL-002 through REQ-VAL-005, plus 101/102."""

from __future__ import annotations

from strictir.compiler import compile_source


def codes(source: str) -> set[str]:
    return {d.code for d in compile_source(source).diagnostics}


def result_for(source: str):
    return compile_source(source)


USER = "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};"


class TestChapter8Compiles:
    """The acceptance case: the requirements sample passes unchanged."""

    def test_it_passes_validation(self, ch8):
        assert result_for(ch8).ok

    def test_it_reports_the_gap_between_matrix_and_branch(self, ch8):
        """The sample denies without the error code its own matrix declares.

        That is a real omission, so it is surfaced -- but as a warning, since
        the branch does reach the declared outcome.
        """
        warnings = {d.code for d in result_for(ch8).warnings}
        assert "WARN_MATRIX_PAYLOAD_OMITTED" in warnings

    def test_canonical_source_is_byte_identical(self, ch8):
        assert result_for(ch8).source("strict") == ch8


class TestMatrixCoverage:
    """REQ-VAL-002."""

    def test_uncovered_pattern_is_rejected(self):
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
            + "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW}"
        )
        result = result_for(source)
        assert not result.ok
        error = next(e for e in result.errors if e.code == "MATRIX_INCOMPLETE")
        assert error.target_symbol == "M"
        assert error.details["missing_patterns"] == ["[CUSTOMER, SUSPENDED]"]

    def test_default_branch_covers_the_remainder(self):
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
            + "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}"
        )
        assert "MATRIX_INCOMPLETE" not in codes(source)

    def test_negative_condition_excludes_a_row(self):
        """`?u.status!=SUSPENDED` must not be credited with the SUSPENDED row."""
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
            + "@fn F(u:User)->R{?u.status!=SUSPENDED#T[ACTIVE=>ALLOW]->ALLOW}"
        )
        assert "MATRIX_INCOMPLETE" in codes(source)

    def test_conflicting_outcome_is_an_error(self):
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>ALLOW};"
            + "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>DENY]->DENY}"
        )
        assert "MATRIX_OUTCOME_MISMATCH" in codes(source)

    def test_conflicting_payload_is_an_error(self):
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>DENY(ERR_A)};"
            + "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>DENY]->DENY(ERR_B)}"
        )
        assert "MATRIX_OUTCOME_MISMATCH" in codes(source)

    def test_matrix_nothing_implements_is_rejected(self):
        source = "@matrix M{[X,Y]=>OK};@fn F()->R{?a==1#T[=>OK]->OK}"
        result = result_for(source)
        assert "MATRIX_UNBOUND" in {e.code for e in result.errors}

    def test_explicit_binding_selects_the_function(self):
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
            + "@fn F(u:User)->R@matrix(M)"
            + "{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}"
        )
        assert result_for(source).ok

    def test_binding_to_an_undeclared_matrix_is_rejected(self):
        source = "@fn F()->R@matrix(Nope){?_#T[=>OK]->OK}"
        assert "UNKNOWN_SYMBOL" in codes(source)

    def test_computed_outcome_is_warned_not_rejected(self):
        source = (
            USER
            + "@matrix M{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
            + "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->{?u.id==1#T[=>ALLOW]->ALLOW;"
            + "?_#T[=>ALLOW]->ALLOW};?_#T[=>DENY]->DENY}"
        )
        result = result_for(source)
        assert "WARN_MATRIX_OUTCOME_UNVERIFIED" in {w.code for w in result.warnings}


class TestTestEnforcement:
    """REQ-VAL-003."""

    def test_branch_without_an_assertion_is_rejected(self):
        source = "@fn F(u:User)->R{?u.a==1#T[=>OK]->OK;?_->NG}"
        result = result_for(source)
        error = next(e for e in result.errors if e.code == "TEST_ASSERTION_MISMATCH")
        assert error.details["branches"] == 2
        assert error.details["assertions"] == 1
        assert error.details["missing"] == 1

    def test_matching_counts_pass(self):
        source = "@fn F(u:User)->R{?u.a==1#T[=>OK]->OK;?_#T[=>NG]->NG}"
        assert "TEST_ASSERTION_MISMATCH" not in codes(source)

    def test_assertion_expecting_the_wrong_outcome_is_rejected(self):
        source = "@fn F(u:User)->R{?u.a==1#T[=>OK]->NG}"
        assert "TEST_EXPECTATION_MISMATCH" in codes(source)

    def test_nested_branches_are_counted(self):
        source = "@fn F(u:User)->R{?u.a==1#T[=>OK]->{?u.b==2->OK;?_->NG}}"
        error = next(
            e for e in result_for(source).errors if e.code == "TEST_ASSERTION_MISMATCH"
        )
        assert error.details["branches"] == 3


class TestInvariants:
    """REQ-VAL-004."""

    INVARIANT = USER + "@invariant User.status==DELETED=>Session.count==0;"

    def test_write_that_triggers_a_premise_without_its_conclusion(self):
        source = self.INVARIANT + (
            "@fn Del(u:User)->R{?_#T[=>OK]->u.status=DELETED,OK}"
        )
        result = result_for(source)
        error = next(e for e in result.errors if e.code == "INVARIANT_VIOLATION")
        assert error.target_symbol == "Del"
        assert error.details["written"] == ["User.status"]

    def test_establishing_the_conclusion_clears_it(self):
        source = self.INVARIANT + (
            "@fn Del(u:User)->R{?_#T[=>OK]->u.status=DELETED,Session.count=0,OK}"
        )
        assert "INVARIANT_VIOLATION" not in codes(source)

    def test_a_write_that_does_not_trigger_the_premise_is_fine(self):
        source = self.INVARIANT + (
            "@fn Suspend(u:User)->R{?_#T[=>OK]->u.status=SUSPENDED,OK}"
        )
        assert "INVARIANT_VIOLATION" not in codes(source)

    def test_read_only_functions_are_not_considered(self):
        source = self.INVARIANT + "@fn Get(u:User)->R{?_#T[=>OK]->OK}"
        assert "INVARIANT_VIOLATION" not in codes(source)

    def test_only_one_path_needs_to_be_bad(self):
        source = self.INVARIANT + (
            "@fn Del(u:User)->R{?u.id==1#T[=>OK]->u.status=DELETED,Session.count=0,OK;"
            "?_#T[=>OK]->u.status=DELETED,OK}"
        )
        assert "INVARIANT_VIOLATION" in codes(source)


class TestContracts:
    """REQ-VAL-005."""

    CALLEE = USER + "@fn Login(u:User)->R@pre{u.status!=SUSPENDED}{?_#T[=>OK]->OK}"

    def test_unguarded_call_is_rejected(self):
        source = self.CALLEE + "@fn Caller(u:User)->R{?_#T[=>OK]->Login(u)}"
        result = result_for(source)
        error = next(e for e in result.errors if e.code == "PRE_CONDITION_UNSATISFIED")
        assert error.details["callee"] == "Login"
        assert error.details["condition"] == "u.status!=SUSPENDED"

    def test_branch_condition_can_establish_the_contract(self):
        source = self.CALLEE + (
            "@fn Caller(u:User)->R{?u.status!=SUSPENDED#T[=>OK]->Login(u);?_#T[=>NG]->NG}"
        )
        assert "PRE_CONDITION_UNSATISFIED" not in codes(source)

    def test_enum_reasoning_bridges_the_gap(self):
        """`status==ACTIVE` proves `status!=SUSPENDED` from the declared domain."""
        source = self.CALLEE + (
            "@fn Caller(u:User)->R{?u.status==ACTIVE#T[=>OK]->Login(u);?_#T[=>NG]->NG}"
        )
        assert "PRE_CONDITION_UNSATISFIED" not in codes(source)

    def test_explicit_guard_statement_works(self):
        source = self.CALLEE + (
            "@fn Caller(u:User)->R{@guard{u.status!=SUSPENDED};?_#T[=>OK]->Login(u)}"
        )
        assert "PRE_CONDITION_UNSATISFIED" not in codes(source)

    def test_the_default_branch_inherits_the_negated_condition(self):
        """Falling through `?u.status==SUSPENDED` proves the contract holds."""
        source = self.CALLEE + (
            "@fn Caller(u:User)->R{?u.status==SUSPENDED#T[=>NG]->NG;?_#T[=>OK]->Login(u)}"
        )
        assert "PRE_CONDITION_UNSATISFIED" not in codes(source)


class TestAutoInjection:
    """REQ-VAL-101 and REQ-VAL-102."""

    def test_state_without_ttl_gets_the_default(self):
        result = result_for("@state S{A->B@on(E)};")
        assert result.ok
        assert "WARN_MISSING_TTL" in {w.code for w in result.warnings}
        assert result.program.states[0].ttl == "30m"

    def test_declared_ttl_is_left_alone(self):
        result = result_for("@state S{A->B}@ttl(5m);")
        assert result.program.states[0].ttl == "5m"
        assert "WARN_MISSING_TTL" not in {w.code for w in result.warnings}

    def test_external_function_gets_timeout_and_fallback(self):
        result = result_for("@fn Fetch()->R@ext{?_#T[=>OK]->OK}")
        warnings = {w.code for w in result.warnings}
        assert warnings >= {"WARN_MISSING_TTL", "WARN_MISSING_FALLBACK"}
        fn = result.program.function("Fetch")
        assert fn.timeout == "5s" and fn.fallback is not None

    def test_injections_appear_in_the_canonical_source(self):
        """A default that never shows up anywhere is indistinguishable from a bug."""
        source = result_for("@fn Fetch()->R@ext{?_#T[=>OK]->OK}").source("strict")
        assert "@timeout(5s)" in source
        assert "@fallback{ERR_UNAVAILABLE}" in source

    def test_non_external_functions_are_untouched(self):
        result = result_for("@fn Local()->R{?_#T[=>OK]->OK}")
        assert result.program.function("Local").fallback is None
        assert not result.warnings


class TestDeclarations:
    def test_duplicate_names_across_kinds_are_rejected(self):
        assert "DUPLICATE_SYMBOL" in codes("@db X{a:ID!};@fn X()->R{?_#T[=>OK]->OK}")

    def test_distinct_names_are_fine(self):
        assert "DUPLICATE_SYMBOL" not in codes("@db X{a:ID!};@fn Y()->R{?_#T[=>OK]->OK}")


class TestSyntaxErrorsStopThePipeline:
    def test_parse_failure_yields_no_program(self):
        result = result_for("@db User{id:ID!};\n")
        assert result.program is None
        assert result.errors[0].code == "NEWLINE_NOT_ALLOWED"

    def test_response_shape_for_a_syntax_error(self):
        response = result_for("@db User{id:ID!};// note").response()
        assert response["status"] == "COMPILE_ERROR"
        assert response["error_code"] == "COMMENT_NOT_ALLOWED"
