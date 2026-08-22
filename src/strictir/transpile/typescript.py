"""TypeScript backend.

REQ-TRP-002: contracts become runtime guards that carry the StrictIR source of
the condition. REQ-TRP-003: JSDoc is drawn from the dictionary.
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

SCALARS = {"ID": "string", "Int": "number", "Str": "string", "Bool": "boolean",
           "Time": "number"}

HEADER = """// Generated from StrictIR by `strictir transpile --target typescript`.
//
// Do not edit. Regenerate from the StrictIR source instead: this file has no
// authority of its own, and the compiler has already verified the properties
// the guards below re-check at runtime.

export class ContractError extends Error {
  constructor(kind: string, source: string) {
    super(`${kind} violated: ${source}`);
    this.name = "ContractError";
  }
}

function require_(condition: boolean, kind: string, source: string): void {
  if (!condition) {
    throw new ContractError(kind, source);
  }
}
"""


def _camel(name: str) -> str:
    return name[:1].lower() + name[1:] if name else name


class TypeScriptExpr(ExprRenderer):
    def enum_ref(self, enum: EnumType, value: str) -> str:
        return f"{enum.name}.{value}"

    def outcome_ref(self, name: str) -> str:
        return f"Outcome.{name}"

    def ident(self, name: str) -> str:
        return _camel(name) if name[:1].isupper() else name

    def logical(self, op: str) -> str:
        return {"==": "===", "!=": "!=="}.get(op, op)


class TypeScriptBackend:
    def __init__(self, model: Model):
        self.model = model
        self.expr = TypeScriptExpr(model)

    def type_name(self, type_ref: ast.TypeRef, owner: str = "", field_name: str = "") -> str:
        if type_ref.is_enum:
            enum = self.model.enum_of_field(owner, field_name)
            return enum.name if enum else "string"
        if type_ref.name in SCALARS:
            return SCALARS[type_ref.name]
        if self.model.program.entity(type_ref.name) is not None:
            return type_ref.name
        return "Result"

    def enums(self) -> list[str]:
        blocks = []
        for enum in self.model.enums.values():
            lines = [f"/** {self.model.doc(enum.path)} */", f"export enum {enum.name} {{"]
            for value in enum.declared:
                lines.append(f'  {value} = "{value}", // {self.model.doc(value)}')
            for value in enum.inferred:
                lines.append(
                    f'  {value} = "{value}", // inferred: used but not in the '
                    "declared Enum[...]"
                )
            lines.append("}")
            blocks.append("\n".join(lines))
        return blocks

    def outcome_types(self) -> str:
        lines = ["/** Every outcome the specification names. */", "export enum Outcome {"]
        for name in self.model.outcomes or ("OK",):
            lines.append(f'  {name} = "{name}", // {self.model.doc(name)}')
        lines.append("}")
        lines.append("")
        lines.append("/** An outcome and, where the specification names one, its detail. */")
        lines.append("export interface Result {")
        lines.append("  outcome: Outcome;")
        lines.append("  detail?: string;")
        lines.append("}")
        return "\n".join(lines)

    def entities(self) -> list[str]:
        blocks = []
        for entity in self.model.program.entities:
            lines = [f"/** {self.model.doc(entity.name)} */", f"export interface {entity.name} {{"]
            for f in entity.fields:
                optional = "" if f.type.required else "?"
                annotation = self.type_name(f.type, entity.name, f.name)
                doc = self.model.doc(f"{entity.name}.{f.name}")
                lines.append(f"  {f.name}{optional}: {annotation}; // {doc}")
            lines.append("}")
            blocks.append("\n".join(lines))
        return blocks

    def function(self, fn: ast.FnDecl) -> str:
        self.expr.fn = fn
        params = ", ".join(f"{p.name}: {self.type_name(p.type)}" for p in fn.params)
        lines = [self.jsdoc(fn)]
        lines.append(
            f"export function {_camel(fn.name)}({params}): {self.type_name(fn.returns)} {{"
        )
        for pre in fn.pres:
            source = self.expr.source(pre)
            lines.append(
                f'  require_({self.expr.render(pre)}, "@pre", {source!r});'.replace(
                    "'", '"'
                )
            )
        body = self.block(fn.body, 1)
        lines.extend(body or ['  throw new Error("not implemented");'])
        lines.append("}")
        self.expr.fn = None
        return "\n".join(lines)

    def jsdoc(self, fn: ast.FnDecl) -> str:
        lines = ["/**", f" * {self.model.doc(fn.name)}"]
        for p in fn.params:
            lines.append(f" * @param {p.name} {self.model.doc(p.name)}")
        for pre in fn.pres:
            lines.append(f" * @throws {{ContractError}} @pre {self.expr.source(pre)}")
        for post in fn.posts:
            lines.append(f" * @remarks @post {self.expr.source(post)}")
        lines.append(" */")
        return "\n".join(lines)

    def block(self, block: ast.Block, depth: int) -> list[str]:
        pad = "  " * depth
        lines: list[str] = []
        first = True
        for stmt in block.stmts:
            if isinstance(stmt, ast.Branch):
                if stmt.is_default:
                    # A default branch ends the chain: emit the else (or, when
                    # nothing opened a chain, the body alone) and close it here,
                    # so the trailing close below must not fire again.
                    if first:
                        lines.extend(self.block(stmt.action, depth))
                    else:
                        lines.append(f"{pad}}} else {{")
                        lines.extend(self.block(stmt.action, depth + 1))
                        lines.append(f"{pad}}}")
                    first = True
                    continue
                else:
                    keyword = "if" if first else "} else if"
                    lines.append(
                        f"{pad}{keyword} ({self.expr.render_condition(stmt.condition)}) {{"
                    )
                lines.extend(self.block(stmt.action, depth + 1))
                first = False
                continue
            if not first:
                lines.append(f"{pad}}}")
                first = True
            lines.extend(self.simple(stmt, depth))
        if not first:
            lines.append(f"{pad}}}")
        return lines

    def simple(self, stmt: ast.Stmt, depth: int) -> list[str]:
        pad = "  " * depth
        if isinstance(stmt, ast.Result):
            detail = (
                f', detail: "{stmt.outcome.payload}"' if stmt.outcome.payload else ""
            )
            return [f"{pad}return {{ outcome: Outcome.{stmt.outcome.name}{detail} }};"]
        if isinstance(stmt, ast.Assign):
            context = self.expr.env.canonical(stmt.target.text)
            target = self.expr.render(stmt.target)
            return [f"{pad}{target} {stmt.op} {self.expr.render(stmt.value, context)};"]
        if isinstance(stmt, ast.Guard):
            source = self.expr.source(stmt.condition)
            return [
                f'{pad}require_({self.expr.render_condition(stmt.condition)}, "@guard", "{source}");'
            ]
        if isinstance(stmt, ast.ExprStmt):
            return [f"{pad}{self.expr.render(stmt.expr)};"]
        if isinstance(stmt, ast.Block):
            return self.block(stmt, depth)
        raise TypeError(f"cannot render: {stmt!r}")  # pragma: no cover


def _render_test(backend: TypeScriptBackend, case: TestCase, module: str) -> str:
    title = f"{case.function.name}: {case.condition} => " + (
        case.expected.text if case.expected else "?"
    )
    if not case.reachable:
        return (
            f'  it.skip("{title}", () => {{\n'
            "    // unreachable: no input satisfies this branch together with the\n"
            "    // function's @pre and the declared enum values.\n"
            "  });"
        )
    lines = [f'  it("{title}", () => {{']
    call_args = []
    for param in case.function.params:
        entity = backend.model.program.entity(param.type.name)
        if entity is None:
            call_args.append('""')
            continue
        parts = []
        for f in entity.fields:
            enum = backend.model.enum_of_field(entity.name, f.name)
            raw = case.arguments.get(param.name, {}).get(f.name, "")
            parts.append(
                f"{f.name}: {enum.name}.{raw}" if enum else f'{f.name}: {raw!r}'.replace("'", '"')
            )
        lines.append(f"    const {param.name}: {entity.name} = {{ {', '.join(parts)} }};")
        call_args.append(param.name)
    lines.append(f"    const result = {_camel(case.function.name)}({', '.join(call_args)});")
    if case.expected is not None:
        lines.append(f"    expect(result.outcome).toBe(Outcome.{case.expected.name});")
        if case.expected.payload:
            lines.append(f'    expect(result.detail).toBe("{case.expected.payload}");')
    lines.append("  });")
    return "\n".join(lines)


def transpile(program: ast.Program, dictionary, module: str = "generated") -> TranspileResult:
    model = build_model(program, dictionary)
    backend = TypeScriptBackend(model)

    parts = [HEADER]
    parts.extend(f"\n{block}\n" for block in backend.enums())
    parts.append(f"\n{backend.outcome_types()}\n")
    parts.extend(f"\n{block}\n" for block in backend.entities())
    parts.extend(f"\n{backend.function(fn)}\n" for fn in program.functions)

    result = TranspileResult()
    result.add(f"{module}.ts", "\n".join(parts).rstrip() + "\n")

    cases = [c for fn in program.functions for c in branch_cases(model, fn)]
    if cases:
        imported = sorted(
            {e.name for e in model.enums.values()}
            | {"Outcome"}
            | {e.name for e in program.entities}
            | {_camel(fn.name) for fn in program.functions}
        )
        lines = [
            "// Generated from the #T assertions in the StrictIR source.",
            "//",
            "// REQ-VAL-003 guarantees an assertion for every branch, so these cases",
            "// describe the specified behaviour completely. Inputs are synthesised",
            "// from each branch's own path conditions.",
            "",
            'import { describe, expect, it } from "vitest";',
            "",
            f'import {{ {", ".join(imported)} }} from "./{module}";',
            "",
            f'describe("{module}", () => {{',
        ]
        lines.extend(_render_test(backend, c, module) for c in cases)
        lines.append("});")
        result.add(f"{module}.test.ts", "\n".join(lines) + "\n")

    return result
