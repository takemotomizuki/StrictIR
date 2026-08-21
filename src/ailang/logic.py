"""Predicate reasoning shared by the invariant and contract checks.

REQ-VAL-004 and REQ-VAL-005 both reduce to the same question: given what is
known at a program point, does a condition necessarily hold? Implementing that
once, here, is what keeps the two validators small.

The reasoning is deliberately modest -- possible-value sets for enums and
interval bounds for integers -- but it is sound in the direction that matters:
it only ever claims entailment it can justify. An unproven condition is reported
as unsatisfied rather than assumed, and a contradictory knowledge base entails
everything, which prevents false positives on unreachable paths.

One precedence rule matters. A value written by an assignment is ground truth
and overrides the declared enum domain, because a declaration may be incomplete.
The chapter-8 sample relies on this: it assigns and tests `DELETED` on a field
whose declared enum lists only ACTIVE and SUSPENDED.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Iterable

from . import ast

# A concrete value is either an enum symbol (str) or an integer.
Value = object


# --------------------------------------------------------------------------
# Type environment
# --------------------------------------------------------------------------


class TypeEnv:
    """Resolves dotted paths to declared enum domains.

    A path resolves through either a function parameter (`u.status` where
    `u:User`) or an entity name used directly (`Session.count`). Anything that
    does not resolve carries no information, which is intentional: the
    requirements list no error for referencing an undeclared entity, and the
    chapter-8 sample references `Session` without declaring it.
    """

    def __init__(self, program: ast.Program, fn: ast.FnDecl | None = None):
        self.program = program
        self.bindings: dict[str, str] = {e.name: e.name for e in program.entities}
        if fn is not None:
            for param in fn.params:
                self.bindings[param.name] = param.type.name

    def field_of(self, path: tuple[str, ...]) -> ast.Field | None:
        if len(path) < 2:
            return None
        entity_name = self.bindings.get(path[0])
        if entity_name is None:
            return None
        entity = self.program.entity(entity_name)
        if entity is None:
            return None
        return entity.field_named(path[1])

    def enum_domain(self, path: tuple[str, ...]) -> frozenset[str] | None:
        declared = self.field_of(path)
        if declared is None or not declared.type.is_enum:
            return None
        return frozenset(declared.type.enum_values)

    def canonical(self, path_text: str) -> str:
        """Rewrite a path through its entity, so `u.status` becomes `User.status`.

        Invariants are stated about entities (`User.status == DELETED`) while
        function bodies work through parameters (`u.status = DELETED`). Both must
        name the same location or the invariant check never fires.

        Two parameters of the same entity type therefore alias. That is an
        over-approximation, and the right one: a declared @invariant constrains
        the entity, not one particular instance of it.
        """
        parts = path_text.split(".")
        if len(parts) < 2:
            return path_text
        entity = self.bindings.get(parts[0])
        if entity is None:
            return path_text
        return ".".join([entity, *parts[1:]])


# --------------------------------------------------------------------------
# Atoms
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Atom:
    """A comparison between a dotted path and a concrete value."""

    path: str
    op: str
    value: Value

    def negated(self) -> "Atom":
        return replace(self, op=NEGATED_OPS[self.op])

    def __str__(self) -> str:  # pragma: no cover - diagnostics only
        return f"{self.path}{self.op}{self.value}"


NEGATED_OPS = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}


def value_of(expr: ast.Expr) -> Value | None:
    """The concrete value an expression denotes, or None if it is not concrete."""
    if isinstance(expr, ast.Name) and expr.is_simple:
        return expr.head
    if isinstance(expr, ast.Num):
        return expr.value
    if isinstance(expr, ast.Str):
        return expr.value
    return None


def as_atom(expr: ast.Expr) -> Atom | None:
    """Read a comparison as an atom, normalising `V == path` to `path == V`."""
    if not isinstance(expr, ast.Binary) or expr.op not in ast.COMPARISONS:
        return None
    if isinstance(expr.left, ast.Name) and not expr.left.is_simple:
        value = value_of(expr.right)
        if value is not None:
            return Atom(expr.left.text, expr.op, value)
    if isinstance(expr.right, ast.Name) and not expr.right.is_simple:
        value = value_of(expr.left)
        if value is not None:
            return Atom(expr.right.text, FLIPPED_OPS[expr.op], value)
    # A bare identifier compared against a value, e.g. `role==ADMIN`.
    if isinstance(expr.left, ast.Name):
        value = value_of(expr.right)
        if value is not None and expr.left.text != str(value):
            return Atom(expr.left.text, expr.op, value)
    return None


FLIPPED_OPS = {"==": "==", "!=": "!=", "<": ">", ">": "<", "<=": ">=", ">=": "<="}


def conjuncts(expr: ast.Expr | None) -> list[ast.Expr]:
    """Split a conjunction into its parts; anything else is a single part."""
    if expr is None:
        return []
    if isinstance(expr, ast.Binary) and expr.op == "&&":
        return conjuncts(expr.left) + conjuncts(expr.right)
    return [expr]


def atoms_of(expr: ast.Expr | None) -> list[Atom]:
    """Every atom that is necessarily true when `expr` is true."""
    found: list[Atom] = []
    for part in conjuncts(expr):
        if isinstance(part, ast.Unary) and part.op == "!":
            inner = as_atom(part.operand)
            if inner is not None:
                found.append(inner.negated())
            continue
        atom = as_atom(part)
        if atom is not None:
            found.append(atom)
    return found


def negate(expr: ast.Expr) -> ast.Expr:
    """Push a negation inward so the result is still analysable."""
    if isinstance(expr, ast.Unary) and expr.op == "!":
        return expr.operand
    if isinstance(expr, ast.Binary):
        if expr.op in ast.COMPARISONS:
            return ast.Binary(NEGATED_OPS[expr.op], expr.left, expr.right, expr.offset)
        if expr.op == "&&":
            return ast.Binary("||", negate(expr.left), negate(expr.right), expr.offset)
        if expr.op == "||":
            return ast.Binary("&&", negate(expr.left), negate(expr.right), expr.offset)
        if expr.op == "=>":
            # !(p => q) is p && !q
            return ast.Binary("&&", expr.left, negate(expr.right), expr.offset)
    return ast.Unary("!", expr, getattr(expr, "offset", -1))


# --------------------------------------------------------------------------
# Integer bounds
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Bounds:
    lo: int | None = None
    hi: int | None = None
    excluded: frozenset[int] = frozenset()

    @property
    def is_contradictory(self) -> bool:
        if self.lo is not None and self.hi is not None and self.lo > self.hi:
            return True
        return self.lo is not None and self.lo == self.hi and self.lo in self.excluded

    def narrow(self, op: str, n: int) -> "Bounds":
        lo, hi, excluded = self.lo, self.hi, set(self.excluded)
        if op == "==":
            lo = n if lo is None else max(lo, n)
            hi = n if hi is None else min(hi, n)
        elif op == "!=":
            excluded.add(n)
        elif op == ">":
            lo = n + 1 if lo is None else max(lo, n + 1)
        elif op == ">=":
            lo = n if lo is None else max(lo, n)
        elif op == "<":
            hi = n - 1 if hi is None else min(hi, n - 1)
        elif op == "<=":
            hi = n if hi is None else min(hi, n)
        return Bounds(lo, hi, frozenset(excluded))

    def entails(self, op: str, n: int) -> bool:
        if op == "==":
            return self.lo == n and self.hi == n
        if op == "!=":
            if n in self.excluded:
                return True
            return (self.lo is not None and n < self.lo) or (
                self.hi is not None and n > self.hi
            )
        if op == ">":
            return self.lo is not None and self.lo > n
        if op == ">=":
            return self.lo is not None and self.lo >= n
        if op == "<":
            return self.hi is not None and self.hi < n
        if op == "<=":
            return self.hi is not None and self.hi <= n
        return False


# --------------------------------------------------------------------------
# Knowledge
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Knowledge:
    """What is known to hold at one point on one execution path."""

    env: TypeEnv
    store: dict[str, Value] = field(default_factory=dict)
    atoms: tuple[Atom, ...] = ()

    # -- construction --------------------------------------------------

    def with_condition(self, expr: ast.Expr | None) -> "Knowledge":
        if expr is None:
            return self
        canonical = tuple(
            replace(a, path=self.env.canonical(a.path)) for a in atoms_of(expr)
        )
        return replace(self, atoms=self.atoms + canonical)

    def with_assignment(self, path: str, value: Value | None) -> "Knowledge":
        key = self.env.canonical(path)
        store = dict(self.store)
        # Path conditions recorded before the write no longer describe the path.
        atoms = tuple(a for a in self.atoms if a.path != key)
        if value is None:
            # An opaque write invalidates whatever was known about the path.
            store.pop(key, None)
        else:
            store[key] = value
        return replace(self, store=store, atoms=atoms)

    # -- queries -------------------------------------------------------

    def possible_values(self, path: str) -> frozenset[str] | None:
        """Enum values the path may still hold, or None when unconstrained."""
        path = self.env.canonical(path)
        if path in self.store:
            value = self.store[path]
            return frozenset({value}) if isinstance(value, str) else None

        domain = self.env.enum_domain(tuple(path.split(".")))
        relevant = [a for a in self.atoms if a.path == path and isinstance(a.value, str)]
        if domain is None and not relevant:
            return None

        values = set(domain) if domain is not None else None
        for atom in relevant:
            if atom.op == "==":
                values = {atom.value} if values is None else values & {atom.value}
            elif atom.op == "!=":
                if values is not None:
                    values = values - {atom.value}
        return None if values is None else frozenset(values)

    def bounds(self, path: str) -> Bounds:
        path = self.env.canonical(path)
        result = Bounds()
        if path in self.store and isinstance(self.store[path], int):
            result = result.narrow("==", self.store[path])
            return result
        for atom in self.atoms:
            if atom.path == path and isinstance(atom.value, int):
                result = result.narrow(atom.op, atom.value)
        return result

    @property
    def is_contradictory(self) -> bool:
        """True when no state satisfies what is known, making the path dead."""
        paths = {a.path for a in self.atoms} | set(self.store)
        for path in paths:
            values = self.possible_values(path)
            if values is not None and not values:
                return True
            if self.bounds(path).is_contradictory:
                return True
        return False

    # -- entailment ----------------------------------------------------

    def entails(self, expr: ast.Expr | None) -> bool:
        """True when `expr` necessarily holds under this knowledge."""
        if expr is None:
            return True
        if self.is_contradictory:
            return True  # ex falso: a dead path proves anything
        return self._entails(expr)

    def refutes(self, expr: ast.Expr | None) -> bool:
        """True when `expr` necessarily fails under this knowledge."""
        if expr is None:
            return False
        return self.entails(negate(expr))

    def _entails(self, expr: ast.Expr) -> bool:
        if isinstance(expr, ast.Unary) and expr.op == "!":
            return self._entails(negate(expr.operand))
        if isinstance(expr, ast.Binary):
            if expr.op == "&&":
                return self._entails(expr.left) and self._entails(expr.right)
            if expr.op == "||":
                return self._entails(expr.left) or self._entails(expr.right)
            if expr.op == "=>":
                if self.refutes(expr.left):
                    return True
                return self.with_condition(expr.left).entails(expr.right)
            if expr.op in ast.COMPARISONS:
                atom = as_atom(expr)
                return self._entails_atom(atom) if atom else False
        return False

    def _entails_atom(self, goal: Atom) -> bool:
        goal = replace(goal, path=self.env.canonical(goal.path))
        if isinstance(goal.value, int):
            return self.bounds(goal.path).entails(goal.op, goal.value)

        values = self.possible_values(goal.path)
        if values is not None:
            if not values:
                return True
            if goal.op == "==":
                return values == {goal.value}
            if goal.op == "!=":
                return goal.value not in values
            return False

        # No domain information: fall back to atom-level implication.
        return any(_atom_entails(known, goal) for known in self.atoms)


def _atom_entails(known: Atom, goal: Atom) -> bool:
    """Whether one atom alone proves another, without domain knowledge."""
    if known.path != goal.path:
        return False
    if known == goal:
        return True
    if known.op == "==" and goal.op == "!=":
        return known.value != goal.value
    return False


def knowledge_for(program: ast.Program, fn: ast.FnDecl | None = None) -> Knowledge:
    """A fresh knowledge base scoped to one function."""
    return Knowledge(env=TypeEnv(program, fn))


def assumed_knowledge(program: ast.Program, fn: ast.FnDecl) -> Knowledge:
    """Entry knowledge for a function: its own @pre conditions hold on entry."""
    known = knowledge_for(program, fn)
    for pre in fn.pres:
        known = known.with_condition(pre)
    return known


def substitute(expr: ast.Expr, mapping: dict[str, ast.Expr]) -> ast.Expr:
    """Replace parameter names with argument expressions, for call sites.

    Used to turn a callee's `@pre{u.status!=SUSPENDED}` into a condition stated
    in the caller's own variables.
    """
    if isinstance(expr, ast.Name):
        head = expr.head
        if head in mapping:
            argument = mapping[head]
            rest = expr.path[1:]
            if not rest:
                return argument
            if isinstance(argument, ast.Name):
                return ast.Name(argument.path + rest, expr.offset)
            return expr
        return expr
    if isinstance(expr, ast.Binary):
        return ast.Binary(
            expr.op, substitute(expr.left, mapping), substitute(expr.right, mapping), expr.offset
        )
    if isinstance(expr, ast.Unary):
        return ast.Unary(expr.op, substitute(expr.operand, mapping), expr.offset)
    if isinstance(expr, ast.Call):
        return ast.Call(
            expr.name, tuple(substitute(a, mapping) for a in expr.args), expr.offset
        )
    return expr


def symbols_in(exprs: Iterable[ast.Expr | None]) -> set[str]:
    """Bare identifiers appearing in expressions -- candidate enum symbols."""
    found: set[str] = set()
    for expr in exprs:
        for node in ast.walk_exprs(expr):
            if isinstance(node, ast.Name) and node.is_simple:
                found.add(node.head)
    return found
