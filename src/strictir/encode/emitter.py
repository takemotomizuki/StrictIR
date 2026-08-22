"""The single emitter both encodings drive.

Rendering is parameterised by a `Dialect` and by a layout, so the canonical
single-line stream and the indented debugging view come from the same traversal.
Keeping one emitter is what makes `decode(encode(ast)) == ast` testable in both
directions without two sets of bugs.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import ast
from .dialect import STRICT, Dialect

# Binding powers, loosest first. Used to emit the minimum parentheses that still
# reparse to the same tree.
PRECEDENCE: dict[str, int] = {
    "=>": 1,
    "||": 2,
    "&&": 3,
    "==": 4, "!=": 4, "<": 4, "<=": 4, ">": 4, ">=": 4,
    "+": 5, "-": 5,
}
UNARY_PRECEDENCE = 6
ATOM_PRECEDENCE = 7


@dataclass(frozen=True)
class Layout:
    """Whitespace policy. The canonical stream uses none at all."""

    indent: str = ""
    newline: str = ""

    @property
    def is_flat(self) -> bool:
        return not self.newline

    def line(self, depth: int) -> str:
        return self.newline + self.indent * depth if self.newline else ""

    def items(self, items: list[str], depth: int, separator: str) -> str:
        """Lay out a delimited list, flat or one per line.

        No trailing separator is emitted in either mode: folding the indentation
        back out of the pretty form has to yield parseable StrictIR, which is what
        keeps the debugging view honest about the source it describes.
        """
        if self.is_flat:
            return separator.join(items)
        inner = depth + 1
        joined = (separator + self.line(inner)).join(items)
        return self.line(inner) + joined + self.line(depth)


FLAT = Layout()


# --------------------------------------------------------------------------
# Expressions
# --------------------------------------------------------------------------


def render_expr(expr: ast.Expr | None, parent: int = 0) -> str:
    if expr is None:
        return "_"
    if isinstance(expr, ast.Name):
        return expr.text
    if isinstance(expr, ast.Num):
        return str(expr.value)
    if isinstance(expr, ast.Dur):
        return expr.value
    if isinstance(expr, ast.Str):
        return f"'{expr.value}'"
    if isinstance(expr, ast.Wildcard):
        return "_"
    if isinstance(expr, ast.Call):
        args = ",".join(render_expr(a) for a in expr.args)
        return f"{expr.name}({args})"
    if isinstance(expr, ast.Unary):
        return f"{expr.op}{render_expr(expr.operand, UNARY_PRECEDENCE)}"
    if isinstance(expr, ast.Binary):
        power = PRECEDENCE.get(expr.op, ATOM_PRECEDENCE)
        # `=>` is right associative; everything else is left associative, so the
        # side that would re-parse differently gets the tighter requirement.
        left_min = power + 1 if expr.op == "=>" else power
        right_min = power if expr.op == "=>" else power + 1
        text = (
            f"{render_expr(expr.left, left_min)}{expr.op}"
            f"{render_expr(expr.right, right_min)}"
        )
        return f"({text})" if power < parent else text
    raise TypeError(f"cannot render expression: {expr!r}")  # pragma: no cover


def render_type(type_ref: ast.TypeRef) -> str:
    text = type_ref.name
    if type_ref.enum_values:
        text += "[" + ",".join(type_ref.enum_values) + "]"
    return text + ("!" if type_ref.required else "")


def render_outcome(outcome: ast.Outcome) -> str:
    return outcome.text


# --------------------------------------------------------------------------
# Statements
# --------------------------------------------------------------------------


def render_stmt(stmt: ast.Stmt, dialect: Dialect, layout: Layout, depth: int) -> str:
    if isinstance(stmt, ast.Result):
        return render_outcome(stmt.outcome)
    if isinstance(stmt, ast.Assign):
        return f"{stmt.target.text}{stmt.op}{render_expr(stmt.value)}"
    if isinstance(stmt, ast.ExprStmt):
        return render_expr(stmt.expr)
    if isinstance(stmt, ast.Guard):
        return f"{dialect.keyword('@guard')}{{{render_expr(stmt.condition)}}}"
    if isinstance(stmt, ast.Block):
        return render_block(stmt, dialect, layout, depth)
    if isinstance(stmt, ast.Branch):
        return render_branch(stmt, dialect, layout, depth)
    raise TypeError(f"cannot render statement: {stmt!r}")  # pragma: no cover


def render_branch(branch: ast.Branch, dialect: Dialect, layout: Layout, depth: int) -> str:
    condition = "_" if branch.is_default else render_expr(branch.condition)
    tests = "".join(render_test(t, dialect) for t in branch.tests)
    return f"?{condition}{tests}->{render_action(branch.action, dialect, layout, depth)}"


def render_test(test: ast.TestAssertion, dialect: Dialect) -> str:
    pattern = ",".join(test.pattern)
    expected = render_outcome(test.expected) if test.expected else ""
    return f"{dialect.keyword('#T')}[{pattern}=>{expected}]"


def render_action(action: ast.Block, dialect: Dialect, layout: Layout, depth: int) -> str:
    """A branch's right-hand side.

    A sequence of simple statements is written as a comma list; anything
    containing control flow needs braces. Both re-parse to the same block, so
    the choice is presentational.
    """
    needs_braces = any(isinstance(s, (ast.Branch, ast.Block)) for s in action.stmts)
    if needs_braces or not action.stmts:
        return render_block(action, dialect, layout, depth)
    return ",".join(render_stmt(s, dialect, layout, depth) for s in action.stmts)


def render_block(block: ast.Block, dialect: Dialect, layout: Layout, depth: int) -> str:
    if not block.stmts:
        return "{}"
    inner = depth if layout.is_flat else depth + 1
    body = [render_stmt(s, dialect, layout, inner) for s in block.stmts]
    return "{" + layout.items(body, depth, ";") + "}"


# --------------------------------------------------------------------------
# Declarations
# --------------------------------------------------------------------------


def render_db(decl: ast.DbDecl, dialect: Dialect, layout: Layout) -> str:
    fields = [f"{f.name}:{render_type(f.type)}" for f in decl.fields]
    body = layout.items(fields, 0, ",") if fields else ""
    return f"{dialect.lead('@db')}{decl.name}{{{body}}};"


def render_invariant(decl: ast.InvariantDecl, dialect: Dialect) -> str:
    return f"{dialect.lead('@invariant')}{render_expr(decl.condition)};"


def render_matrix(decl: ast.MatrixDecl, dialect: Dialect, layout: Layout) -> str:
    axes = f"{dialect.keyword('@axes')}({','.join(decl.axes)})" if decl.axes else ""
    rows = [
        f"[{','.join(r.values)}]=>{render_outcome(r.outcome)}" for r in decl.rows
    ]
    body = layout.items(rows, 0, ",") if rows else ""
    return f"{dialect.lead('@matrix')}{decl.name}{axes}{{{body}}};"


def render_state(decl: ast.StateDecl, dialect: Dialect, layout: Layout) -> str:
    parts = []
    for t in decl.transitions:
        event = f"{dialect.keyword('@on')}({t.event})" if t.event else ""
        parts.append(f"{t.src}->{t.dst}{event}")
    ttl = f"{dialect.keyword('@ttl')}({decl.ttl})" if decl.ttl else ""
    body = layout.items(parts, 0, ",") if parts else ""
    return f"{dialect.lead('@state')}{decl.name}{{{body}}}{ttl};"


def render_fn(decl: ast.FnDecl, dialect: Dialect, layout: Layout) -> str:
    params = ",".join(f"{p.name}:{render_type(p.type)}" for p in decl.params)
    head = (
        f"{dialect.lead('@fn')}{decl.name}({params})->{render_type(decl.returns)}"
    )

    # Canonical modifier order. Parsing accepts any order, so emitting a fixed
    # one keeps the canonical form of a program unique.
    modifiers = []
    for pre in decl.pres:
        modifiers.append(f"{dialect.keyword('@pre')}{{{render_expr(pre)}}}")
    for post in decl.posts:
        modifiers.append(f"{dialect.keyword('@post')}{{{render_expr(post)}}}")
    if decl.matrices:
        modifiers.append(f"{dialect.keyword('@matrix')}({','.join(decl.matrices)})")
    if decl.is_external:
        modifiers.append(dialect.keyword("@ext"))
    if decl.timeout:
        modifiers.append(f"{dialect.keyword('@timeout')}({decl.timeout})")
    if decl.fallback is not None:
        body = render_block(decl.fallback, dialect, layout, 0)
        modifiers.append(f"{dialect.keyword('@fallback')}{body}")

    return head + "".join(modifiers) + render_block(decl.body, dialect, layout, 0)


def render_decl(decl: ast.Decl, dialect: Dialect, layout: Layout) -> str:
    if isinstance(decl, ast.DbDecl):
        return render_db(decl, dialect, layout)
    if isinstance(decl, ast.InvariantDecl):
        return render_invariant(decl, dialect)
    if isinstance(decl, ast.MatrixDecl):
        return render_matrix(decl, dialect, layout)
    if isinstance(decl, ast.StateDecl):
        return render_state(decl, dialect, layout)
    if isinstance(decl, ast.FnDecl):
        return render_fn(decl, dialect, layout)
    raise TypeError(f"cannot render declaration: {decl!r}")  # pragma: no cover


def render_program(
    program: ast.Program, dialect: Dialect = STRICT, layout: Layout = FLAT
) -> str:
    separator = layout.newline * 2 if layout.newline else ""
    return separator.join(render_decl(d, dialect, layout) for d in program.decls)
