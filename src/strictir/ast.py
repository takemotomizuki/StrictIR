"""AST for StrictIR.

The AST is the single source of truth: every surface encoding is a codec over
these nodes, and every validation rule is a property of these nodes. That is
what keeps the number of encodings independent of the amount of validation code.

Source offsets are carried for diagnostics but excluded from equality, so that
`decode(encode(ast)) == ast` is a meaningful round-trip property even though the
two encodings put the same construct at different columns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator, Union

# Offsets participate in neither equality nor repr; see module docstring.
def _pos() -> Any:
    return field(default=-1, compare=False, repr=False)


# --------------------------------------------------------------------------
# Types
# --------------------------------------------------------------------------

# Built-in scalar types. Anything else names a declared @db entity.
BUILTIN_TYPES = ("ID", "Int", "Str", "Bool", "Time", "Enum")


@dataclass
class TypeRef:
    name: str
    enum_values: tuple[str, ...] = ()
    required: bool = False
    offset: int = _pos()

    @property
    def is_enum(self) -> bool:
        return self.name == "Enum"

    @property
    def is_builtin(self) -> bool:
        return self.name in BUILTIN_TYPES


# --------------------------------------------------------------------------
# Expressions
# --------------------------------------------------------------------------


@dataclass
class Name:
    """A dotted reference: `u`, `u.status`, `Session.count`."""

    path: tuple[str, ...]
    offset: int = _pos()

    @property
    def head(self) -> str:
        return self.path[0]

    @property
    def text(self) -> str:
        return ".".join(self.path)

    @property
    def is_simple(self) -> bool:
        """True for a bare identifier, which may be an enum symbol."""
        return len(self.path) == 1


@dataclass
class Num:
    value: int
    offset: int = _pos()


@dataclass
class Dur:
    """A duration literal such as `30m`."""

    value: str
    offset: int = _pos()

    @property
    def seconds(self) -> int:
        unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[self.value[-1]]
        return int(self.value[:-1]) * unit


@dataclass
class Str:
    value: str
    offset: int = _pos()


@dataclass
class Wildcard:
    """`_`, the default branch condition."""

    offset: int = _pos()


@dataclass
class Unary:
    op: str
    operand: "Expr"
    offset: int = _pos()


@dataclass
class Binary:
    op: str
    left: "Expr"
    right: "Expr"
    offset: int = _pos()


@dataclass
class Call:
    name: str
    args: tuple["Expr", ...] = ()
    offset: int = _pos()


Expr = Union[Name, Num, Dur, Str, Wildcard, Unary, Binary, Call]

COMPARISONS = ("==", "!=", "<", "<=", ">", ">=")
# `=>` is implication inside @invariant, not a comparison.
IMPLICATION = "=>"
LOGICALS = ("&&", "||")


# --------------------------------------------------------------------------
# Statements
# --------------------------------------------------------------------------


@dataclass
class Outcome:
    """A branch result: `ALLOW`, or `DENY(ERR_SUSPENDED)`."""

    name: str
    payload: str | None = None
    offset: int = _pos()

    @property
    def text(self) -> str:
        return f"{self.name}({self.payload})" if self.payload else self.name


@dataclass
class TestAssertion:
    """`#T[ACTIVE=>ALLOW]` -- the pattern this branch covers and its expectation.

    The pattern may be empty (`#T[=>DENY]`), which asserts an outcome without
    naming the matrix cell it comes from.
    """

    pattern: tuple[str, ...]
    expected: Outcome | None
    offset: int = _pos()


@dataclass
class Result:
    """A bare outcome produced by a branch or body."""

    outcome: Outcome
    offset: int = _pos()


@dataclass
class Assign:
    target: Name
    op: str  # '=', '+=', '-='
    value: Expr
    offset: int = _pos()


@dataclass
class ExprStmt:
    expr: Expr
    offset: int = _pos()


@dataclass
class Guard:
    """`@guard{expr}` -- an explicit assumption a caller establishes."""

    condition: Expr
    offset: int = _pos()


@dataclass
class Block:
    stmts: tuple["Stmt", ...] = ()
    offset: int = _pos()


@dataclass
class Branch:
    """`?cond #T[...] -> action`. A None condition is the `?_` default."""

    condition: Expr | None
    tests: tuple[TestAssertion, ...]
    action: Block
    offset: int = _pos()

    @property
    def is_default(self) -> bool:
        return self.condition is None


Stmt = Union[Branch, Assign, ExprStmt, Guard, Result, Block]


# --------------------------------------------------------------------------
# Declarations
# --------------------------------------------------------------------------


@dataclass
class Field:
    name: str
    type: TypeRef
    offset: int = _pos()


@dataclass
class DbDecl:
    name: str
    fields: tuple[Field, ...]
    offset: int = _pos()

    def field_named(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


@dataclass
class InvariantDecl:
    condition: Expr
    index: int = 0
    offset: int = _pos()

    @property
    def symbol(self) -> str:
        return f"invariant#{self.index}"


@dataclass
class MatrixRow:
    values: tuple[str, ...]
    outcome: Outcome
    offset: int = _pos()

    @property
    def pattern_text(self) -> str:
        return "[" + ", ".join(self.values) + "]"


@dataclass
class MatrixDecl:
    name: str
    rows: tuple[MatrixRow, ...]
    axes: tuple[str, ...] = ()
    offset: int = _pos()

    @property
    def width(self) -> int:
        return max((len(r.values) for r in self.rows), default=0)

    def axis_domain(self, index: int) -> set[str]:
        return {r.values[index] for r in self.rows if index < len(r.values)}

    @property
    def universe(self) -> set[str]:
        """Every symbol appearing anywhere in the matrix."""
        return {v for row in self.rows for v in row.values}

    def axis_name(self, index: int) -> str:
        if index < len(self.axes):
            return self.axes[index]
        return f"AXIS{index}"


@dataclass
class Transition:
    src: str
    dst: str
    event: str | None = None
    offset: int = _pos()


@dataclass
class StateDecl:
    name: str
    transitions: tuple[Transition, ...]
    ttl: str | None = None
    offset: int = _pos()

    @property
    def states(self) -> list[str]:
        seen: list[str] = []
        for t in self.transitions:
            for s in (t.src, t.dst):
                if s not in seen:
                    seen.append(s)
        return seen


@dataclass
class Param:
    name: str
    type: TypeRef
    offset: int = _pos()


@dataclass
class FnDecl:
    name: str
    params: tuple[Param, ...]
    returns: TypeRef
    body: Block
    pres: tuple[Expr, ...] = ()
    posts: tuple[Expr, ...] = ()
    matrices: tuple[str, ...] = ()
    fallback: Block | None = None
    is_external: bool = False
    timeout: str | None = None
    offset: int = _pos()

    def param_named(self, name: str) -> Param | None:
        return next((p for p in self.params if p.name == name), None)


Decl = Union[DbDecl, InvariantDecl, MatrixDecl, StateDecl, FnDecl]


@dataclass
class Program:
    decls: tuple[Decl, ...] = ()

    def of_type(self, kind: type) -> list:
        return [d for d in self.decls if isinstance(d, kind)]

    @property
    def entities(self) -> list[DbDecl]:
        return self.of_type(DbDecl)

    @property
    def invariants(self) -> list[InvariantDecl]:
        return self.of_type(InvariantDecl)

    @property
    def matrices(self) -> list[MatrixDecl]:
        return self.of_type(MatrixDecl)

    @property
    def states(self) -> list[StateDecl]:
        return self.of_type(StateDecl)

    @property
    def functions(self) -> list[FnDecl]:
        return self.of_type(FnDecl)

    def entity(self, name: str) -> DbDecl | None:
        return next((d for d in self.entities if d.name == name), None)

    def function(self, name: str) -> FnDecl | None:
        return next((d for d in self.functions if d.name == name), None)

    def matrix(self, name: str) -> MatrixDecl | None:
        return next((d for d in self.matrices if d.name == name), None)


# --------------------------------------------------------------------------
# Traversal helpers, used by the validator and the views
# --------------------------------------------------------------------------


def walk_stmts(block: Block) -> Iterator[Stmt]:
    """Yield every statement in `block`, depth first, including nested ones."""
    for stmt in block.stmts:
        yield stmt
        if isinstance(stmt, Branch):
            yield from walk_stmts(stmt.action)
        elif isinstance(stmt, Block):
            yield from walk_stmts(stmt)


def walk_exprs(node: Expr | None) -> Iterator[Expr]:
    """Yield `node` and every sub-expression within it."""
    if node is None:
        return
    yield node
    if isinstance(node, Binary):
        yield from walk_exprs(node.left)
        yield from walk_exprs(node.right)
    elif isinstance(node, Unary):
        yield from walk_exprs(node.operand)
    elif isinstance(node, Call):
        for arg in node.args:
            yield from walk_exprs(arg)


def branches(block: Block) -> list[Branch]:
    return [s for s in walk_stmts(block) if isinstance(s, Branch)]


def calls_in(block: Block) -> Iterator[tuple[Call, Stmt]]:
    """Yield every call expression in `block`, paired with its statement."""
    for stmt in walk_stmts(block):
        sources: list[Expr | None] = []
        if isinstance(stmt, Assign):
            sources.append(stmt.value)
        elif isinstance(stmt, ExprStmt):
            sources.append(stmt.expr)
        elif isinstance(stmt, Guard):
            sources.append(stmt.condition)
        elif isinstance(stmt, Branch):
            sources.append(stmt.condition)
        for source in sources:
            for expr in walk_exprs(source):
                if isinstance(expr, Call):
                    yield expr, stmt


def to_dict(node: object) -> object:
    """Serialise a node for `strictir build --emit ast`.

    Offsets are dropped: they describe one particular spelling of the program,
    and the tree is what two encodings of it have in common. Leaving them in
    would make the dump differ between strict and compact input for what is the
    same program.
    """
    from dataclasses import fields, is_dataclass

    if is_dataclass(node) and not isinstance(node, type):
        payload: dict[str, object] = {"kind": type(node).__name__}
        for f in fields(node):
            if f.name == "offset":
                continue
            payload[f.name] = to_dict(getattr(node, f.name))
        return payload
    if isinstance(node, (list, tuple)):
        return [to_dict(item) for item in node]
    return node
