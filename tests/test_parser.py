"""Grammar coverage for the recursive-descent parser."""

from __future__ import annotations

import pytest

from strictir import ast
from strictir.diagnostics import CompileError
from strictir.parser import parse


class TestChapter8Sample:
    """The requirements document's sample must parse unchanged."""

    def test_declaration_shapes(self, ch8):
        program = parse(ch8)
        assert [type(d).__name__ for d in program.decls] == [
            "DbDecl", "InvariantDecl", "MatrixDecl", "FnDecl",
        ]

    def test_entity_fields_and_enum(self, ch8):
        user = parse(ch8).entity("User")
        assert [f.name for f in user.fields] == ["id", "status"]
        status = user.field_named("status")
        assert status.type.is_enum
        assert status.type.enum_values == ("ACTIVE", "SUSPENDED")
        assert status.type.required

    def test_invariant_is_an_implication(self, ch8):
        condition = parse(ch8).invariants[0].condition
        assert isinstance(condition, ast.Binary) and condition.op == "=>"
        assert condition.left.left.text == "User.status"

    def test_matrix_rows_and_payload(self, ch8):
        matrix = parse(ch8).matrix("AuthMatrix")
        assert matrix.width == 2
        assert matrix.axis_domain(0) == {"CUSTOMER"}
        assert matrix.axis_domain(1) == {"ACTIVE", "SUSPENDED"}
        assert matrix.rows[1].outcome.payload == "ERR_SUSPENDED"

    def test_function_contract_and_branches(self, ch8):
        fn = parse(ch8).function("Login")
        assert [p.name for p in fn.params] == ["u"]
        assert fn.returns.name == "Res"
        assert len(fn.pres) == 1
        branches = ast.branches(fn.body)
        assert len(branches) == 2
        assert branches[0].tests[0].pattern == ("ACTIVE",)
        assert branches[0].tests[0].expected.name == "ALLOW"
        assert branches[1].is_default
        assert branches[1].tests[0].pattern == ()


class TestOutcomesVersusCalls:
    """`DENY(ERR_X)` and `notify(x)` are only distinguishable via declarations."""

    def test_undeclared_name_in_result_position_is_an_outcome(self):
        fn = parse("@fn F()->R{?x==A->DENY(ERR_X)}").function("F")
        stmt = ast.branches(fn.body)[0].action.stmts[0]
        assert isinstance(stmt, ast.Result)
        assert stmt.outcome.payload == "ERR_X"

    def test_declared_function_in_result_position_is_a_call(self):
        program = parse("@fn Notify(x:User)->R{?_->OK}@fn F()->R{?x==A->Notify(x)}")
        stmt = ast.branches(program.function("F").body)[0].action.stmts[0]
        assert isinstance(stmt, ast.ExprStmt)
        assert isinstance(stmt.expr, ast.Call)
        assert stmt.expr.name == "Notify"

    def test_forward_reference_still_resolves_as_a_call(self):
        """The pre-scan means declaration order does not matter."""
        program = parse("@fn F()->R{?x==A->Notify(x)}@fn Notify(x:User)->R{?_->OK}")
        stmt = ast.branches(program.function("F").body)[0].action.stmts[0]
        assert isinstance(stmt.expr, ast.Call)


class TestExpressions:
    def test_implication_is_right_associative(self):
        expr = parse("@invariant a==1=>b==2=>c==3;").invariants[0].condition
        assert expr.op == "=>" and expr.right.op == "=>"

    def test_comparison_binds_tighter_than_conjunction(self):
        expr = parse("@fn F()->R@pre{a==1&&b==2}{?_->OK}").function("F").pres[0]
        assert expr.op == "&&"
        assert expr.left.op == "==" and expr.right.op == "=="

    def test_parentheses_override_precedence(self):
        expr = parse("@fn F()->R@pre{(a||b)&&c}{?_->OK}").function("F").pres[0]
        assert expr.op == "&&" and expr.left.op == "||"

    def test_dotted_paths(self):
        expr = parse("@invariant a.b.c==1;").invariants[0].condition
        assert expr.left.path == ("a", "b", "c")

    def test_negation(self):
        expr = parse("@fn F()->R@pre{!a}{?_->OK}").function("F").pres[0]
        assert isinstance(expr, ast.Unary) and expr.op == "!"


class TestFunctionModifiers:
    def test_all_modifiers_in_any_order(self):
        source = (
            "@fn F(x:User)->R@ext@timeout(5s)@post{r!=NULL}@pre{x!=NULL}"
            "@matrix(M)@fallback{ERR}{?_->OK}"
        )
        fn = parse(source).function("F")
        assert fn.is_external and fn.timeout == "5s"
        assert len(fn.pres) == 1 and len(fn.posts) == 1
        assert fn.matrices == ("M",)
        assert fn.fallback is not None

    def test_unknown_modifier_is_rejected(self):
        with pytest.raises(CompileError) as excinfo:
            parse("@fn F()->R@bogus{?_->OK}")
        assert excinfo.value.diagnostic.code == "UNEXPECTED_TOKEN"


class TestStateAndMatrix:
    def test_state_transitions_with_events_and_ttl(self):
        source = "@state Session{ACTIVE->EXPIRED@on(TIMEOUT),ACTIVE->CLOSED@on(LOGOUT)}@ttl(30m);"
        state = parse(source).states[0]
        assert state.ttl == "30m"
        assert state.states == ["ACTIVE", "EXPIRED", "CLOSED"]
        assert state.transitions[0].event == "TIMEOUT"

    def test_state_without_ttl_parses_as_none(self):
        state = parse("@state S{A->B};").states[0]
        assert state.ttl is None

    def test_named_axes(self):
        matrix = parse("@matrix M@axes(Role,Status){[C,A]=>OK};").matrices[0]
        assert matrix.axes == ("Role", "Status")
        assert matrix.axis_name(0) == "Role"

    def test_axis_name_defaults_when_unnamed(self):
        matrix = parse("@matrix M{[C,A]=>OK};").matrices[0]
        assert matrix.axis_name(1) == "AXIS1"


class TestStatements:
    def test_assignment_and_sequence_in_an_action(self):
        source = "@fn F(u:User)->R{?u.status==A->u.status=DELETED,Session.count=0,OK}"
        stmts = ast.branches(parse(source).function("F").body)[0].action.stmts
        assert isinstance(stmts[0], ast.Assign) and stmts[0].target.text == "u.status"
        assert isinstance(stmts[2], ast.Result)

    def test_nested_block_action(self):
        source = "@fn F(u:User)->R{?u.a==1->{?u.b==2->OK;?_->NG}}"
        outer = ast.branches(parse(source).function("F").body)
        assert len(outer) == 3  # the outer branch plus two nested ones

    def test_guard_statement(self):
        source = "@fn F(u:User)->R{@guard{u.status!=X};OK}"
        stmts = parse(source).function("F").body.stmts
        assert isinstance(stmts[0], ast.Guard)

    def test_compound_assignment(self):
        source = "@fn F()->R{?_->Session.count+=1,OK}"
        stmt = ast.branches(parse(source).function("F").body)[0].action.stmts[0]
        assert isinstance(stmt, ast.Assign) and stmt.op == "+="


class TestErrors:
    def test_unterminated_block_reports_eof(self):
        with pytest.raises(CompileError) as excinfo:
            parse("@fn F()->R{?_->OK")
        assert excinfo.value.diagnostic.code == "UNEXPECTED_EOF"

    def test_unknown_directive(self):
        with pytest.raises(CompileError) as excinfo:
            parse("@nope X{};")
        assert excinfo.value.diagnostic.code == "UNEXPECTED_TOKEN"

    def test_assignment_to_non_reference(self):
        with pytest.raises(CompileError) as excinfo:
            parse("@fn F()->R{?_->1=2}")
        assert excinfo.value.diagnostic.code == "UNEXPECTED_TOKEN"


class TestOffsetsExcludedFromEquality:
    """Round-trip equality must ignore where a construct happened to land."""

    def test_same_program_different_spacing_compares_equal(self):
        a = parse("@db User{id:ID!};")
        b = parse("@db   User { id : ID ! } ;")
        assert a == b
