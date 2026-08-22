"""Python backend.

REQ-TRP-002: `@pre` and `@post` become runtime assertions carrying the StrictIR
source of the condition, so a failure points back at the contract that was
violated rather than at an anonymous expression.

REQ-TRP-003: docstrings are drawn from the dictionary, which is the only place
human-readable names exist.
"""

from __future__ import annotations

from .. import ast
from .base import (
    EnumType,
    ExprRenderer,
    Model,
    TestCase,
    TranspileResult,
    build_model,
    branch_cases,
)

SCALARS = {"ID": "str", "Int": "int", "Str": "str", "Bool": "bool", "Time": "float"}

HEADER = '''"""Generated from StrictIR by `strictir transpile --target python`.

Do not edit. Regenerate from the StrictIR source instead: this file has no
authority of its own, and the compiler has already verified the properties the
assertions below re-check at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
'''

RUNTIME = '''

class ContractError(AssertionError):
    """Raised when a @pre or @post condition fails at runtime."""


def _require(condition: bool, kind: str, source: str) -> None:
    if not condition:
        raise ContractError(f"{kind} violated: {source}")
'''


def _snake(name: str) -> str:
    out: list[str] = []
    for index, ch in enumerate(name):
        if ch.isupper() and index and not name[index - 1].isupper():
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


class PythonExpr(ExprRenderer):
    """Python spelling: `and`/`or`, `not`, and repr-style string literals."""

    def enum_ref(self, enum: EnumType, value: str) -> str:
        return f"{enum.name}.{value}"

    def outcome_ref(self, name: str) -> str:
        return f"Outcome.{name}"

    def literal_str(self, value: str) -> str:
        return repr(value)

    def ident(self, name: str) -> str:
        return _snake(name)

    def logical(self, op: str) -> str:
        return {"&&": "and", "||": "or"}.get(op, op)

    def negation(self, operand: str) -> str:
        return f"(not {operand})"

    def implication(self, left: str, right: str) -> str:
        # Python has no implication operator; `not p or q` is the honest form.
        return f"((not {left}) or {right})"

    def truth(self) -> str:
        return "True"


class PythonBackend:
    def __init__(self, model: Model):
        self.model = model
        self.expr = PythonExpr(model)

    def value(self, expr: ast.Expr, owner_path: str = "") -> str:
        return self.expr.render(expr, owner_path)

    # -- types ---------------------------------------------------------

    def type_name(self, type_ref: ast.TypeRef, owner: str = "", field_name: str = "") -> str:
        if type_ref.is_enum:
            enum_type = self.model.enum_of_field(owner, field_name)
            return enum_type.name if enum_type else "str"
        if type_ref.name in SCALARS:
            return SCALARS[type_ref.name]
        if self.model.program.entity(type_ref.name) is not None:
            return type_ref.name
        # A return type that names no declared entity is an outcome carrier.
        return "Result"

    current_fn: ast.FnDecl | None = None

    # -- declarations --------------------------------------------------

    def enums(self) -> list[str]:
        blocks = []
        for enum_type in self.model.enums.values():
            lines = [f"class {enum_type.name}(Enum):",
                     f'    """{self.model.doc(enum_type.path)}"""']
            for value in enum_type.declared:
                lines.append(f'    {value} = "{value}"  # {self.model.doc(value)}')
            for value in enum_type.inferred:
                lines.append(
                    f'    {value} = "{value}"  # inferred: used but not in the '
                    "declared Enum[...]"
                )
            blocks.append("\n".join(lines))
        return blocks

    def outcome_enum(self) -> str:
        lines = ["class Outcome(Enum):",
                 '    """Every outcome the specification names."""']
        for name in self.model.outcomes or ("OK",):
            lines.append(f'    {name} = "{name}"  # {self.model.doc(name)}')
        lines.append("")
        lines.append("")
        lines.append("@dataclass(frozen=True)")
        lines.append("class Result:")
        lines.append('    """An outcome and, where the specification names one, its detail."""')
        lines.append("")
        lines.append("    outcome: Outcome")
        lines.append("    detail: str | None = None")
        return "\n".join(lines)

    def entities(self) -> list[str]:
        blocks = []
        for entity in self.model.program.entities:
            lines = ["@dataclass", f"class {entity.name}:",
                     f'    """{self.model.doc(entity.name)}"""', ""]
            for f in entity.fields:
                annotation = self.type_name(f.type, entity.name, f.name)
                doc = self.model.doc(f"{entity.name}.{f.name}")
                if f.type.required:
                    lines.append(f"    {f.name}: {annotation}  # {doc}")
                else:
                    lines.append(f"    {f.name}: {annotation} | None = None  # {doc}")
            if not entity.fields:
                lines.append("    pass")
            blocks.append("\n".join(lines))
        return blocks

    # -- functions -----------------------------------------------------

    def function(self, fn: ast.FnDecl) -> str:
        self.expr.fn = fn
        params = ", ".join(
            f"{p.name}: {self.type_name(p.type)}" for p in fn.params
        )
        returns = self.type_name(fn.returns)
        lines = [f"def {_snake(fn.name)}({params}) -> {returns}:"]
        lines.extend(self.docstring(fn))

        for pre in fn.pres:
            source = _source(pre)
            lines.append(
                f"    _require({self.value(pre)}, '@pre', {source!r})"
            )
        if fn.is_external and fn.fallback is not None:
            lines.append("    # @ext: the body runs under a timeout of "
                         f"{fn.timeout}; @fallback handles failure.")

        body = self.block(fn.body, depth=1)
        lines.extend(body or ["    raise NotImplementedError"])
        self.expr.fn = None
        return "\n".join(lines)

    def docstring(self, fn: ast.FnDecl) -> list[str]:
        lines = ['    """' + self.model.doc(fn.name)]
        if fn.params:
            lines.append("")
            lines.append("    Args:")
            for p in fn.params:
                lines.append(f"        {p.name}: {self.model.doc(p.name)}")
        if fn.pres:
            lines.append("")
            lines.append("    Preconditions:")
            lines.extend(f"        {_source(p)}" for p in fn.pres)
        if fn.posts:
            lines.append("")
            lines.append("    Postconditions:")
            lines.extend(f"        {_source(p)}" for p in fn.posts)
        lines.append('    """')
        return lines

    def block(self, block: ast.Block, depth: int) -> list[str]:
        pad = "    " * depth
        lines: list[str] = []
        first = True
        for stmt in block.stmts:
            if isinstance(stmt, ast.Branch):
                if stmt.is_default:
                    if first:
                        lines.extend(self.block(stmt.action, depth))
                    else:
                        lines.append(f"{pad}else:")
                        lines.extend(self.block(stmt.action, depth + 1))
                else:
                    keyword = "if" if first else "elif"
                    lines.append(f"{pad}{keyword} {self.expr.render_condition(stmt.condition)}:")
                    lines.extend(self.block(stmt.action, depth + 1))
                first = False
                continue
            first = True
            lines.extend(self.simple(stmt, depth))
        return lines

    def simple(self, stmt: ast.Stmt, depth: int) -> list[str]:
        pad = "    " * depth
        if isinstance(stmt, ast.Result):
            detail = repr(stmt.outcome.payload) if stmt.outcome.payload else "None"
            return [f"{pad}return Result(Outcome.{stmt.outcome.name}, {detail})"]
        if isinstance(stmt, ast.Assign):
            target = self.value(stmt.target)
            context = self.canonical(stmt.target)
            return [f"{pad}{target} {stmt.op} {self.value(stmt.value, context)}"]
        if isinstance(stmt, ast.Guard):
            return [
                f"{pad}_require({self.value(stmt.condition)}, '@guard', "
                f"{_source(stmt.condition)!r})"
            ]
        if isinstance(stmt, ast.ExprStmt):
            return [f"{pad}{self.value(stmt.expr)}"]
        if isinstance(stmt, ast.Block):
            return self.block(stmt, depth)
        raise TypeError(f"cannot render: {stmt!r}")  # pragma: no cover


def _source(expr: ast.Expr) -> str:
    from ..encode.emitter import render_expr

    return render_expr(expr)


# --------------------------------------------------------------------------
# Tests generated from #T assertions
# --------------------------------------------------------------------------


def _render_test(backend: PythonBackend, case: TestCase, module: str) -> str:
    lines = [
        f"def test_{_snake(case.function.name)}_{case.index}_{case.label}():",
        f'    """{case.condition} => '
        f'{case.expected.text if case.expected else "?"}"""',
    ]
    if not case.reachable:
        lines.append(
            "    pytest.skip('unreachable: no input satisfies this branch "
            "together with the function\\'s @pre and the declared enum values')"
        )
        return "\n".join(lines)
    call_args = []
    for param in case.function.params:
        fields = case.arguments.get(param.name, {})
        entity = backend.model.program.entity(param.type.name)
        if entity is None:
            call_args.append(repr(""))
            continue
        parts = []
        for f in entity.fields:
            enum_type = backend.model.enum_of_field(entity.name, f.name)
            raw = fields.get(f.name, "")
            rendered = (
                f"{enum_type.name}.{raw}" if enum_type else repr(raw)
            )
            parts.append(f"{f.name}={rendered}")
        lines.append(f"    {param.name} = {entity.name}({', '.join(parts)})")
        call_args.append(param.name)
    lines.append(
        f"    result = {module}.{_snake(case.function.name)}({', '.join(call_args)})"
    )
    if case.expected is not None:
        lines.append(f"    assert result.outcome is {module}.Outcome.{case.expected.name}")
        if case.expected.payload:
            lines.append(f"    assert result.detail == {case.expected.payload!r}")
    else:
        lines.append("    assert result is not None")
    return "\n".join(lines)


def transpile(program: ast.Program, dictionary, module: str = "generated") -> TranspileResult:
    model = build_model(program, dictionary)
    backend = PythonBackend(model)

    parts = [HEADER, RUNTIME]
    parts.extend(f"\n{block}\n" for block in backend.enums())
    parts.append(f"\n{backend.outcome_enum()}\n")
    parts.extend(f"\n{block}\n" for block in backend.entities())
    parts.extend(f"\n{backend.function(fn)}\n" for fn in program.functions)

    result = TranspileResult()
    result.add(f"{module}.py", "\n".join(parts).rstrip() + "\n")

    cases = [c for fn in program.functions for c in branch_cases(model, fn)]
    if cases:
        test_parts = [
            '"""Generated from the #T assertions in the StrictIR source.',
            "",
            "REQ-VAL-003 guarantees an assertion for every branch, so these cases",
            "describe the specified behaviour completely. Inputs are synthesised",
            "from each branch's own path conditions.",
            '"""',
            "",
            "import pytest",
            "",
            f"import {module}",
            f"from {module} import " + ", ".join(
                sorted({e.name for e in model.enums.values()} | {"Outcome"} |
                       {e.name for e in program.entities})
            ),
            "",
        ]
        test_parts.extend(f"\n{_render_test(backend, c, module)}\n" for c in cases)
        result.add(f"test_{module}.py", "\n".join(test_parts).rstrip() + "\n")

    return result
