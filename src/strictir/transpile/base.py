"""Shared model extraction for the transpilers (requirements ch.5).

The three targets differ in syntax, not in what they need to know, so the
analysis happens once here and each backend only renders.

Two things are worked out at this level:

* **Enum types.** A generated enum carries its declared values plus any value
  the program actually uses against that field. The chapter-8 sample needs
  this: it tests `DELETED` on a field whose enum lists only ACTIVE and
  SUSPENDED. Emitting only the declared values would produce code that cannot
  express the program, so the extras are included and marked as inferred.

* **Test cases.** REQ-VAL-003 guarantees a `#T` assertion per branch, which
  makes the assertions a complete description of the expected behaviour. Inputs
  are synthesised from the path conditions using the same reasoning the
  validator uses, so a generated test exercises the branch it names rather than
  standing in as a placeholder.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import ast, logic, validator
from ..view.dictionary import Dictionary

TARGETS = ("python", "typescript", "rust")


@dataclass(frozen=True)
class EnumType:
    """An enum-typed field, lifted into a named type for the target language."""

    name: str
    owner: str
    field_name: str
    declared: tuple[str, ...]
    inferred: tuple[str, ...] = ()

    @property
    def path(self) -> str:
        return f"{self.owner}.{self.field_name}"

    @property
    def values(self) -> tuple[str, ...]:
        return self.declared + self.inferred


@dataclass(frozen=True)
class TestCase:
    """One `#T` assertion, with concrete inputs that reach its branch."""

    function: ast.FnDecl
    index: int
    label: str
    arguments: dict[str, dict[str, str]]
    expected: ast.Outcome | None
    condition: str
    # False when the branch cannot be reached under the function's own contract
    # and declared enum domains. Generating a test for such a branch would
    # produce inputs the branch rejects, so the case is emitted as skipped with
    # the reason instead.
    reachable: bool = True

    @property
    def name(self) -> str:
        return f"{self.function.name}_{self.index}_{self.label}"


@dataclass
class Model:
    """Everything a backend needs, resolved once."""

    program: ast.Program
    dictionary: Dictionary
    enums: dict[str, EnumType] = field(default_factory=dict)
    outcomes: tuple[str, ...] = ()
    payloads: tuple[str, ...] = ()

    def enum_for(self, path: str) -> EnumType | None:
        return self.enums.get(path)

    def enum_of_field(self, entity: str, field_name: str) -> EnumType | None:
        return self.enums.get(f"{entity}.{field_name}")

    def doc(self, key: str) -> str:
        """The dictionary gloss used for generated documentation (REQ-TRP-003)."""
        return self.dictionary.gloss(key)


def _pascal(*parts: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in parts if p)


def build_model(program: ast.Program, dictionary: Dictionary) -> Model:
    enums: dict[str, EnumType] = {}
    used = _symbols_used_per_path(program)

    for entity in program.entities:
        for declared_field in entity.fields:
            if not declared_field.type.is_enum:
                continue
            path = f"{entity.name}.{declared_field.name}"
            declared = tuple(declared_field.type.enum_values)
            extra = tuple(sorted(used.get(path, set()) - set(declared)))
            enums[path] = EnumType(
                name=_pascal(entity.name, declared_field.name),
                owner=entity.name,
                field_name=declared_field.name,
                declared=declared,
                inferred=extra,
            )

    outcomes: list[str] = []
    payloads: list[str] = []
    for name, payload in _outcomes_of(program):
        if name not in outcomes:
            outcomes.append(name)
        if payload and payload not in payloads:
            payloads.append(payload)

    return Model(program, dictionary, enums, tuple(outcomes), tuple(payloads))


def _symbols_used_per_path(program: ast.Program) -> dict[str, set[str]]:
    """Enum symbols the program compares or assigns against each field."""
    used: dict[str, set[str]] = {}

    def record(env: logic.TypeEnv, path: str, value: object) -> None:
        if isinstance(value, str):
            used.setdefault(env.canonical(path), set()).add(value)

    base_env = logic.TypeEnv(program)
    for invariant in program.invariants:
        for atom in _all_atoms(invariant.condition):
            record(base_env, atom.path, atom.value)

    for fn in program.functions:
        env = logic.TypeEnv(program, fn)
        for expr in [*fn.pres, *fn.posts]:
            for atom in _all_atoms(expr):
                record(env, atom.path, atom.value)
        for stmt in ast.walk_stmts(fn.body):
            if isinstance(stmt, ast.Branch):
                for atom in _all_atoms(stmt.condition):
                    record(env, atom.path, atom.value)
            elif isinstance(stmt, ast.Guard):
                for atom in _all_atoms(stmt.condition):
                    record(env, atom.path, atom.value)
            elif isinstance(stmt, ast.Assign):
                record(env, stmt.target.text, logic.value_of(stmt.value))
    return used


def _all_atoms(expr: ast.Expr | None) -> list[logic.Atom]:
    """Every comparison in an expression, ignoring how they are combined.

    Unlike `logic.atoms_of`, which only reports what is necessarily true, this
    is a survey: for deciding which enum values a target language must be able
    to express, a value mentioned under a disjunction still counts.
    """
    found = []
    for node in ast.walk_exprs(expr):
        atom = logic.as_atom(node)
        if atom is not None:
            found.append(atom)
    return found


def _outcomes_of(program: ast.Program) -> list[tuple[str, str | None]]:
    found: list[tuple[str, str | None]] = []
    for matrix in program.matrices:
        found.extend((r.outcome.name, r.outcome.payload) for r in matrix.rows)
    for fn in program.functions:
        blocks = [fn.body] + ([fn.fallback] if fn.fallback else [])
        for block in blocks:
            for stmt in ast.walk_stmts(block):
                if isinstance(stmt, ast.Result):
                    found.append((stmt.outcome.name, stmt.outcome.payload))
                if isinstance(stmt, ast.Branch):
                    for test in stmt.tests:
                        if test.expected:
                            found.append((test.expected.name, test.expected.payload))
    return found


# --------------------------------------------------------------------------
# Test case synthesis
# --------------------------------------------------------------------------

DEFAULTS = {"ID": "id-1", "Int": 0, "Str": "", "Bool": True, "Time": 0}


def branch_cases(model: Model, fn: ast.FnDecl) -> list[TestCase]:
    """Concrete cases for every `#T` assertion in a function."""
    program = model.program
    env = logic.TypeEnv(program, fn)
    paths, _ = validator.walk_paths(fn.body, logic.assumed_knowledge(program, fn))

    cases: list[TestCase] = []
    for index, path in enumerate(paths, start=1):
        branch = next(
            (s for s in reversed(path.trace) if isinstance(s, ast.Branch)), None
        )
        if branch is None:
            continue
        expected = validator.branch_outcome(branch)
        reachable = not path.knowledge.is_contradictory
        arguments = _synthesise_arguments(model, fn, env, path.knowledge)
        for test in branch.tests or [None]:
            label = "_".join(test.pattern) if test and test.pattern else (
                "default" if branch.is_default else "case"
            )
            cases.append(TestCase(
                function=fn,
                index=index,
                label=label.lower(),
                arguments=arguments,
                expected=(test.expected if test and test.expected else expected),
                condition=(
                    "otherwise"
                    if branch.is_default
                    else _flat(branch.condition)
                ),
                reachable=reachable,
            ))
    return cases


def _flat(expr: ast.Expr | None) -> str:
    from ..encode.emitter import render_expr

    return render_expr(expr)


def _synthesise_arguments(
    model: Model, fn: ast.FnDecl, env: logic.TypeEnv, known: logic.Knowledge
) -> dict[str, dict[str, str]]:
    """Field values for each entity-typed parameter that satisfy the path.

    Where the path pins a field to one value, that value is used. Where it only
    narrows the field, the first remaining value is picked -- still a value the
    branch accepts, which is what the test needs.
    """
    arguments: dict[str, dict[str, str]] = {}
    for param in fn.params:
        entity = model.program.entity(param.type.name)
        if entity is None:
            arguments[param.name] = {}
            continue
        values: dict[str, str] = {}
        for declared_field in entity.fields:
            path = f"{entity.name}.{declared_field.name}"
            enum_type = model.enum_for(path)
            if enum_type is not None:
                possible = known.possible_values(path)
                candidates = [
                    v for v in enum_type.values if possible is None or v in possible
                ]
                values[declared_field.name] = (
                    candidates[0] if candidates else enum_type.values[0]
                )
            else:
                values[declared_field.name] = DEFAULTS.get(declared_field.type.name, "")
        arguments[param.name] = values
    return arguments


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------


@dataclass
class TranspileResult:
    """Generated files, keyed by relative path."""

    files: dict[str, str] = field(default_factory=dict)

    def add(self, name: str, content: str) -> None:
        self.files[name] = content

    def write(self, directory: str) -> list[str]:
        import os

        written = []
        for name, content in self.files.items():
            path = os.path.join(directory, name)
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
            written.append(path)
        return written


# --------------------------------------------------------------------------
# Shared expression rendering
# --------------------------------------------------------------------------


class ExprRenderer:
    """Traversal shared by every backend; subclasses supply the spelling.

    The subtle part is enum resolution, and it lives here so the three targets
    cannot disagree about it. A bare `ACTIVE` carries no type of its own -- it
    is only an enum member because of the field it is compared or assigned to --
    so the traversal threads that field down as `owner_path`.
    """

    def __init__(self, model: Model, fn: ast.FnDecl | None = None):
        self.model = model
        self.fn = fn

    @property
    def env(self) -> logic.TypeEnv:
        return logic.TypeEnv(self.model.program, self.fn)

    # -- hooks ---------------------------------------------------------

    def enum_ref(self, enum: EnumType, value: str) -> str:
        raise NotImplementedError

    def outcome_ref(self, name: str) -> str:
        raise NotImplementedError

    def literal_str(self, value: str) -> str:
        return '"' + value.replace('"', '\\"') + '"'

    def ident(self, name: str) -> str:
        return name

    def field_access(self, parts: tuple[str, ...]) -> str:
        head, *rest = parts
        return ".".join([self.ident(head), *rest])

    def call(self, name: str, args: list[str]) -> str:
        return f"{self.ident(name)}({', '.join(args)})"

    def logical(self, op: str) -> str:
        return op

    def negation(self, operand: str) -> str:
        return f"(!{operand})"

    def implication(self, left: str, right: str) -> str:
        return f"((!{left}) || {right})"

    def truth(self) -> str:
        return "true"

    # -- traversal -----------------------------------------------------

    def render(self, expr: ast.Expr, owner_path: str = "") -> str:
        if isinstance(expr, ast.Name):
            if expr.is_simple:
                enum = self.model.enum_for(owner_path)
                if enum and expr.head in enum.values:
                    return self.enum_ref(enum, expr.head)
                if expr.head in self.model.outcomes:
                    return self.outcome_ref(expr.head)
                if expr.head in self.model.payloads:
                    return self.literal_str(expr.head)
                return self.ident(expr.head)
            return self.field_access(expr.path)
        if isinstance(expr, ast.Num):
            return str(expr.value)
        if isinstance(expr, ast.Dur):
            return str(expr.seconds)
        if isinstance(expr, ast.Str):
            return self.literal_str(expr.value)
        if isinstance(expr, ast.Wildcard):
            return self.truth()
        if isinstance(expr, ast.Call):
            return self.call(expr.name, [self.render(a) for a in expr.args])
        if isinstance(expr, ast.Unary):
            if expr.op == "!":
                return self.negation(self.render(expr.operand))
            return f"({expr.op}{self.render(expr.operand)})"
        if isinstance(expr, ast.Binary):
            if expr.op == "=>":
                return self.implication(
                    self.render(expr.left), self.render(expr.right)
                )
            context = self.context_of(expr)
            left = self.render(expr.left, context)
            right = self.render(expr.right, context)
            return f"({left} {self.logical(expr.op)} {right})"
        raise TypeError(f"cannot render: {expr!r}")  # pragma: no cover

    def context_of(self, expr: ast.Binary) -> str:
        """The field a bare symbol in this comparison should resolve against."""
        for side in (expr.left, expr.right):
            if isinstance(side, ast.Name) and not side.is_simple:
                return self.env.canonical(side.text)
        return ""

    def render_condition(self, expr: ast.Expr | None) -> str:
        """Render for a position that is already a condition.

        The traversal parenthesises every binary node so that precedence
        survives nesting, but the outermost pair is always redundant here and
        Rust warns about it, so it is dropped.
        """
        if expr is None:
            return self.truth()
        return _unwrap(self.render(expr))

    def source(self, expr: ast.Expr) -> str:
        """The StrictIR text of a condition, for contract failure messages."""
        from ..encode.emitter import render_expr

        return render_expr(expr)


def _unwrap(text: str) -> str:
    """Drop one enclosing pair of parentheses when it wraps the whole string."""
    if not (text.startswith("(") and text.endswith(")")):
        return text
    depth = 0
    for index, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                # The opening paren closes before the end, so it is not the
                # outermost group -- e.g. "(a) && (b)".
                return text if index != len(text) - 1 else text[1:-1]
    return text
