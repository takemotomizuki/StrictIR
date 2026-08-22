"""The gatekeeper: REQ-VAL-001 through REQ-VAL-005.

Syntax errors (REQ-VAL-001) are raised by the lexer and parser, which stop the
pipeline. Everything here is a whole-program property, so these checks collect
diagnostics rather than raising -- a model repairing its own output benefits from
seeing every problem at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator

from . import ast
from . import diagnostics as diag
from . import logic

# Path enumeration is exponential in the number of sibling branches. Real
# programs stay far below this; the cap exists so a pathological input degrades
# into partial analysis instead of hanging.
MAX_ACTIVE_PATHS = 2048


@dataclass(frozen=True)
class PathState:
    """One execution path: what is known at its end, and what it executed."""

    knowledge: logic.Knowledge
    trace: tuple[ast.Stmt, ...]

    @property
    def writes(self) -> list[ast.Assign]:
        return [s for s in self.trace if isinstance(s, ast.Assign)]


@dataclass(frozen=True)
class CallSite:
    call: ast.Call
    knowledge: logic.Knowledge


# --------------------------------------------------------------------------
# Path enumeration
# --------------------------------------------------------------------------


def _calls_in(expr: ast.Expr | None) -> list[ast.Call]:
    return [n for n in ast.walk_exprs(expr) if isinstance(n, ast.Call)]


def _statement_calls(stmt: ast.Stmt) -> list[ast.Call]:
    if isinstance(stmt, ast.Assign):
        return _calls_in(stmt.value)
    if isinstance(stmt, ast.ExprStmt):
        return _calls_in(stmt.expr)
    if isinstance(stmt, ast.Guard):
        return _calls_in(stmt.condition)
    return []


def _apply(known: logic.Knowledge, stmt: ast.Stmt) -> logic.Knowledge:
    """Fold one statement's effect into the knowledge base."""
    if isinstance(stmt, ast.Guard):
        return known.with_condition(stmt.condition)
    if isinstance(stmt, ast.Assign):
        path = stmt.target.text
        if stmt.op == "=":
            return known.with_assignment(path, logic.value_of(stmt.value))
        # Compound assignment: fold it when both sides are known integers,
        # otherwise the location becomes opaque rather than silently stale.
        current = known.store.get(known.env.canonical(path))
        delta = logic.value_of(stmt.value)
        if isinstance(current, int) and isinstance(delta, int):
            step = delta if stmt.op == "+=" else -delta
            return known.with_assignment(path, current + step)
        return known.with_assignment(path, None)
    return known


def walk_paths(
    block: ast.Block, known: logic.Knowledge, trace: tuple[ast.Stmt, ...] = ()
) -> tuple[list[PathState], list[CallSite]]:
    """Enumerate execution paths through a block.

    Branches are first-match-wins, so taking branch `i` implies that every
    earlier sibling condition was false. That is modelled by threading the
    negated condition into the states that continue past the branch.
    """
    completed: list[PathState] = []
    calls: list[CallSite] = []
    active: list[tuple[logic.Knowledge, tuple[ast.Stmt, ...]]] = [(known, trace)]

    for stmt in block.stmts:
        if len(active) > MAX_ACTIVE_PATHS:
            break

        if isinstance(stmt, ast.Branch):
            carry = []
            for state, seen in active:
                for call in _calls_in(stmt.condition):
                    calls.append(CallSite(call, state))
                sub_paths, sub_calls = walk_paths(
                    stmt.action, state.with_condition(stmt.condition), seen + (stmt,)
                )
                completed.extend(sub_paths)
                calls.extend(sub_calls)
                if stmt.condition is not None:
                    carry.append((state.with_condition(logic.negate(stmt.condition)), seen))
                # A default branch consumes every remaining state: nothing carries.
            active = carry

        elif isinstance(stmt, ast.Block):
            following = []
            for state, seen in active:
                sub_paths, sub_calls = walk_paths(stmt, state, seen)
                calls.extend(sub_calls)
                following.extend((p.knowledge, p.trace) for p in sub_paths)
            active = following

        else:
            following = []
            for state, seen in active:
                for call in _statement_calls(stmt):
                    calls.append(CallSite(call, state))
                following.append((_apply(state, stmt), seen + (stmt,)))
            active = following

    completed.extend(PathState(state, seen) for state, seen in active)
    return completed, calls


# --------------------------------------------------------------------------
# Branch helpers shared by the matrix and test checks
# --------------------------------------------------------------------------


def branch_outcome(branch: ast.Branch) -> ast.Outcome | None:
    """The outcome a branch yields, or None when it cannot be determined."""
    if any(isinstance(s, (ast.Branch, ast.Block)) for s in branch.action.stmts):
        return None
    results = [s for s in branch.action.stmts if isinstance(s, ast.Result)]
    return results[-1].outcome if results else None


def branch_constraints(
    branch: ast.Branch, universe: set[str]
) -> tuple[set[str], set[str], list[set[str]]]:
    """What a branch requires of a matrix row.

    Returns the symbols the condition requires present, the symbols it requires
    absent, and one set per `#T` assertion. The assertions are kept separate
    rather than unioned: each names a distinct cell the branch covers, so a
    branch carrying `#T[ADMIN,ACTIVE]` and `#T[ADMIN,SUSPENDED]` covers both
    rows. Merging them would demand a single row contain ACTIVE and SUSPENDED
    at once, and cover neither.
    """
    positive: set[str] = set()
    negative: set[str] = set()

    for atom in logic.atoms_of(branch.condition):
        if not isinstance(atom.value, str) or atom.value not in universe:
            continue
        if atom.op == "==":
            positive.add(atom.value)
        elif atom.op == "!=":
            negative.add(atom.value)

    patterns = [
        {s for s in test.pattern if s in universe}
        for test in branch.tests
        if any(s in universe for s in test.pattern)
    ]
    return positive, negative, patterns


def branch_matches_row(
    branch: ast.Branch, universe: set[str], values: set[str]
) -> bool:
    positive, negative, patterns = branch_constraints(branch, universe)
    if not positive <= values or negative & values:
        return False
    return not patterns or any(pattern <= values for pattern in patterns)


def _function_symbols(fn: ast.FnDecl) -> set[str]:
    symbols: set[str] = set()
    for branch in ast.branches(fn.body):
        symbols |= logic.symbols_in([branch.condition])
        for test in branch.tests:
            symbols |= set(test.pattern)
            if test.expected:
                symbols.add(test.expected.name)
    for stmt in ast.walk_stmts(fn.body):
        if isinstance(stmt, ast.Result):
            symbols.add(stmt.outcome.name)
    return symbols


def bound_functions(program: ast.Program, matrix: ast.MatrixDecl) -> list[ast.FnDecl]:
    """Functions responsible for covering a matrix.

    An explicit `@matrix(Name)` on a function wins. Otherwise any function whose
    branches mention one of the matrix's axis values is taken to implement it,
    which is what lets the chapter-8 sample bind `AuthMatrix` to `Login` without
    an annotation.
    """
    explicit = [fn for fn in program.functions if matrix.name in fn.matrices]
    if explicit:
        return explicit
    universe = matrix.universe
    return [fn for fn in program.functions if _function_symbols(fn) & universe]


# --------------------------------------------------------------------------
# REQ-VAL-002: matrix coverage
# --------------------------------------------------------------------------


def check_matrices(program: ast.Program) -> list[diag.Diagnostic]:
    found: list[diag.Diagnostic] = []

    for fn in program.functions:
        for name in fn.matrices:
            if program.matrix(name) is None:
                found.append(diag.make(
                    "UNKNOWN_SYMBOL",
                    f"@fn {fn.name} declares @matrix({name}) but no such matrix is defined.",
                    target_symbol=name, offset=fn.offset, referenced_by=fn.name,
                ))

    for matrix in program.matrices:
        functions = bound_functions(program, matrix)
        if not functions:
            found.append(diag.make(
                "MATRIX_UNBOUND",
                f"@matrix {matrix.name} is never exercised by any function. "
                "Reference one of its values from a branch, or bind it explicitly "
                f"with @matrix({matrix.name}) on the implementing function.",
                target_symbol=matrix.name, offset=matrix.offset,
                axis_values=sorted(matrix.universe),
            ))
            continue

        covered: dict[int, tuple[ast.FnDecl, ast.Branch]] = {}
        for fn in functions:
            for index, row in enumerate(matrix.rows):
                if index in covered:
                    continue
                owner = responsible_branch(fn, matrix, row)
                if owner is not None:
                    covered[index] = (fn, owner)

        missing = [row for i, row in enumerate(matrix.rows) if i not in covered]
        if missing:
            found.append(diag.make(
                "MATRIX_INCOMPLETE",
                f"The state pattern {missing[0].pattern_text} is defined in @matrix "
                "but missing in function conditional branch.",
                target_symbol=matrix.name,
                offset=matrix.offset,
                missing_patterns=[row.pattern_text for row in missing],
                checked_functions=[fn.name for fn in functions],
            ))

        found.extend(_check_row_outcomes(matrix, covered))

    return found


def responsible_branch(
    fn: ast.FnDecl, matrix: ast.MatrixDecl, row: ast.MatrixRow
) -> ast.Branch | None:
    """The first branch that matches a row, mirroring first-match-wins order."""
    universe = matrix.universe
    values = set(row.values)
    for branch in ast.branches(fn.body):
        if branch_matches_row(branch, universe, values):
            return branch
    return None


def _check_row_outcomes(
    matrix: ast.MatrixDecl, covered: dict[int, tuple[ast.FnDecl, ast.Branch]]
) -> Iterator[diag.Diagnostic]:
    for index, (fn, branch) in sorted(covered.items()):
        row = matrix.rows[index]
        actual = branch_outcome(branch)
        if actual is None:
            yield diag.make(
                "WARN_MATRIX_OUTCOME_UNVERIFIED",
                f"@fn {fn.name} covers {row.pattern_text} with a computed result, "
                f"so it cannot be checked against the declared {row.outcome.text}.",
                target_symbol=matrix.name, offset=branch.offset,
                pattern=row.pattern_text, expected=row.outcome.text,
            )
            continue
        if actual.name != row.outcome.name:
            yield diag.make(
                "MATRIX_OUTCOME_MISMATCH",
                f"@matrix {matrix.name} declares {row.pattern_text} => "
                f"{row.outcome.text}, but @fn {fn.name} yields {actual.text}.",
                target_symbol=matrix.name, offset=branch.offset,
                pattern=row.pattern_text, expected=row.outcome.text,
                actual=actual.text, function=fn.name,
            )
            continue

        # An omitted payload and a conflicting payload are different failures.
        # Reaching DENY without carrying ERR_SUSPENDED is an incomplete
        # implementation of the row; reaching DENY with a *different* code
        # contradicts it. Only the contradiction rejects the build.
        if actual.payload == row.outcome.payload:
            continue
        if actual.payload is None:
            yield diag.make(
                "WARN_MATRIX_PAYLOAD_OMITTED",
                f"@matrix {matrix.name} declares {row.pattern_text} => "
                f"{row.outcome.text}, but @fn {fn.name} yields {actual.text} without "
                f"the {row.outcome.payload} payload.",
                target_symbol=matrix.name, offset=branch.offset,
                pattern=row.pattern_text, expected=row.outcome.text,
                actual=actual.text, function=fn.name,
            )
        else:
            yield diag.make(
                "MATRIX_OUTCOME_MISMATCH",
                f"@matrix {matrix.name} declares {row.pattern_text} => "
                f"{row.outcome.text}, but @fn {fn.name} yields {actual.text}.",
                target_symbol=matrix.name, offset=branch.offset,
                pattern=row.pattern_text, expected=row.outcome.text,
                actual=actual.text, function=fn.name,
            )


# --------------------------------------------------------------------------
# REQ-VAL-003: test enforcement
# --------------------------------------------------------------------------


def check_tests(program: ast.Program) -> list[diag.Diagnostic]:
    found: list[diag.Diagnostic] = []
    for fn in program.functions:
        fn_branches = ast.branches(fn.body)
        assertions = sum(len(b.tests) for b in fn_branches)
        if assertions < len(fn_branches):
            found.append(diag.make(
                "TEST_ASSERTION_MISMATCH",
                f"@fn {fn.name} has {len(fn_branches)} conditional branches but only "
                f"{assertions} #T assertions; every branch needs one.",
                target_symbol=fn.name, offset=fn.offset,
                branches=len(fn_branches), assertions=assertions,
                missing=len(fn_branches) - assertions,
                untested_branch_columns=[
                    b.offset + 1 for b in fn_branches if not b.tests
                ],
            ))

        for branch in fn_branches:
            actual = branch_outcome(branch)
            if actual is None:
                continue
            for test in branch.tests:
                if test.expected is None:
                    continue
                if test.expected.name != actual.name or test.expected.payload != actual.payload:
                    found.append(diag.make(
                        "TEST_EXPECTATION_MISMATCH",
                        f"@fn {fn.name}: #T expects {test.expected.text} but the branch "
                        f"yields {actual.text}.",
                        target_symbol=fn.name, offset=test.offset,
                        expected=test.expected.text, actual=actual.text,
                    ))
    return found


# --------------------------------------------------------------------------
# REQ-VAL-004: invariants
# --------------------------------------------------------------------------


def _paths_of(expr: ast.Expr | None, env: logic.TypeEnv) -> set[str]:
    return {
        env.canonical(node.text)
        for node in ast.walk_exprs(expr)
        if isinstance(node, ast.Name) and not node.is_simple
    }


def _split_implication(condition: ast.Expr) -> tuple[ast.Expr | None, ast.Expr]:
    if isinstance(condition, ast.Binary) and condition.op == "=>":
        return condition.left, condition.right
    return None, condition


def check_invariants(program: ast.Program) -> list[diag.Diagnostic]:
    """Flag paths whose writes make an invariant's premise true without its conclusion.

    Only paths that actually write to a location the invariant mentions are
    considered, since REQ-VAL-004 is about data operations that break an
    invariant, not about every function that happens to run while one holds.
    """
    found: list[diag.Diagnostic] = []
    if not program.invariants:
        return found

    for fn in program.functions:
        env = logic.TypeEnv(program, fn)
        paths, _ = walk_paths(fn.body, logic.assumed_knowledge(program, fn))

        for path in paths:
            writes = path.writes
            if not writes:
                continue
            written = {env.canonical(w.target.text) for w in writes}

            for invariant in program.invariants:
                relevant = _paths_of(invariant.condition, env)
                if not (written & relevant):
                    continue
                antecedent, consequent = _split_implication(invariant.condition)
                if antecedent is not None and not path.knowledge.entails(antecedent):
                    continue
                if path.knowledge.entails(consequent):
                    continue

                culprit = next(
                    (w for w in writes if env.canonical(w.target.text) in relevant),
                    writes[-1],
                )
                found.append(diag.make(
                    "INVARIANT_VIOLATION",
                    f"@fn {fn.name} writes {culprit.target.text} on a path that makes "
                    f"{invariant.symbol} apply, but the path does not establish its "
                    "conclusion.",
                    target_symbol=fn.name, offset=culprit.offset,
                    invariant=invariant.symbol,
                    written=sorted(written & relevant),
                    unestablished=_render(consequent),
                ))
    return found


# --------------------------------------------------------------------------
# REQ-VAL-005: call contracts
# --------------------------------------------------------------------------


def check_contracts(program: ast.Program) -> list[diag.Diagnostic]:
    found: list[diag.Diagnostic] = []
    for fn in program.functions:
        _, call_sites = walk_paths(fn.body, logic.assumed_knowledge(program, fn))
        for site in call_sites:
            callee = program.function(site.call.name)
            if callee is None or not callee.pres:
                continue
            mapping = {
                param.name: argument
                for param, argument in zip(callee.params, site.call.args)
            }
            for pre in callee.pres:
                goal = logic.substitute(pre, mapping)
                if site.knowledge.entails(goal):
                    continue
                found.append(diag.make(
                    "PRE_CONDITION_UNSATISFIED",
                    f"@fn {fn.name} calls {callee.name} without establishing its "
                    f"@pre {{{_render(goal)}}}. Guard the call with a branch or "
                    "@guard that implies it.",
                    target_symbol=fn.name, offset=site.call.offset,
                    callee=callee.name, condition=_render(goal),
                ))
    return found


# --------------------------------------------------------------------------
# Declaration hygiene
# --------------------------------------------------------------------------


def check_declarations(program: ast.Program) -> list[diag.Diagnostic]:
    found: list[diag.Diagnostic] = []
    seen: dict[str, str] = {}
    groups: Iterable[tuple[str, list]] = (
        ("@db", program.entities),
        ("@matrix", program.matrices),
        ("@state", program.states),
        ("@fn", program.functions),
    )
    for kind, decls in groups:
        for decl in decls:
            if decl.name in seen:
                found.append(diag.make(
                    "DUPLICATE_SYMBOL",
                    f"{kind} {decl.name} redeclares a name already used by "
                    f"{seen[decl.name]}.",
                    target_symbol=decl.name, offset=decl.offset,
                    previous=seen[decl.name],
                ))
            else:
                seen[decl.name] = f"{kind} {decl.name}"
    return found


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def validate(program: ast.Program) -> list[diag.Diagnostic]:
    """Run every whole-program check, errors first within each category."""
    found: list[diag.Diagnostic] = []
    found.extend(check_declarations(program))
    found.extend(check_matrices(program))
    found.extend(check_tests(program))
    found.extend(check_invariants(program))
    found.extend(check_contracts(program))
    return found


def _render(expr: ast.Expr | None) -> str:
    """Compact expression text for diagnostic payloads."""
    from .encode.strict import render_expr

    return render_expr(expr) if expr is not None else ""
