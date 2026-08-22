"""Rust backend.

REQ-TRP-002: contracts become `assert!` calls carrying the StrictIR source of the
condition. REQ-TRP-003: `///` doc comments are drawn from the dictionary.

Enum variants keep their StrictIR spelling so that generated code and
specification read alike; the module opts out of the naming lint rather than
renaming and losing that correspondence.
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

SCALARS = {"ID": "String", "Int": "i64", "Str": "String", "Bool": "bool", "Time": "i64"}

HEADER = """// Generated from StrictIR by `strictir transpile --target rust`.
//
// Do not edit. Regenerate from the StrictIR source instead: this file has no
// authority of its own, and the compiler has already verified the properties
// the assertions below re-check at runtime.

#![allow(non_camel_case_types, dead_code)]
"""


def _snake(name: str) -> str:
    out: list[str] = []
    for index, ch in enumerate(name):
        if ch.isupper() and index and not name[index - 1].isupper():
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


class RustExpr(ExprRenderer):
    def enum_ref(self, enum: EnumType, value: str) -> str:
        return f"{enum.name}::{value}"

    def outcome_ref(self, name: str) -> str:
        return f"Outcome::{name}"

    def literal_str(self, value: str) -> str:
        return '"' + value.replace('"', '\\"') + '"'

    def ident(self, name: str) -> str:
        return _snake(name)


class RustBackend:
    def __init__(self, model: Model):
        self.model = model
        self.expr = RustExpr(model)

    def type_name(self, type_ref: ast.TypeRef, owner: str = "", field_name: str = "") -> str:
        if type_ref.is_enum:
            enum = self.model.enum_of_field(owner, field_name)
            return enum.name if enum else "String"
        if type_ref.name in SCALARS:
            return SCALARS[type_ref.name]
        if self.model.program.entity(type_ref.name) is not None:
            return type_ref.name
        return "Res"

    def enums(self) -> list[str]:
        blocks = []
        for enum in self.model.enums.values():
            lines = [
                f"/// {self.model.doc(enum.path)}",
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]",
                f"pub enum {enum.name} {{",
            ]
            for value in enum.declared:
                lines.append(f"    /// {self.model.doc(value)}")
                lines.append(f"    {value},")
            for value in enum.inferred:
                lines.append("    /// inferred: used but not in the declared Enum[...]")
                lines.append(f"    {value},")
            lines.append("}")
            blocks.append("\n".join(lines))
        return blocks

    def outcome_types(self) -> str:
        lines = [
            "/// Every outcome the specification names.",
            "#[derive(Debug, Clone, Copy, PartialEq, Eq)]",
            "pub enum Outcome {",
        ]
        for name in self.model.outcomes or ("OK",):
            lines.append(f"    /// {self.model.doc(name)}")
            lines.append(f"    {name},")
        lines.append("}")
        lines.append("")
        lines.append("/// An outcome and, where the specification names one, its detail.")
        lines.append("#[derive(Debug, Clone, PartialEq, Eq)]")
        lines.append("pub struct Res {")
        lines.append("    pub outcome: Outcome,")
        lines.append("    pub detail: Option<&'static str>,")
        lines.append("}")
        return "\n".join(lines)

    def entities(self) -> list[str]:
        blocks = []
        for entity in self.model.program.entities:
            lines = [
                f"/// {self.model.doc(entity.name)}",
                "#[derive(Debug, Clone, PartialEq, Eq)]",
                f"pub struct {entity.name} {{",
            ]
            for f in entity.fields:
                annotation = self.type_name(f.type, entity.name, f.name)
                if not f.type.required:
                    annotation = f"Option<{annotation}>"
                lines.append(f"    /// {self.model.doc(f'{entity.name}.{f.name}')}")
                lines.append(f"    pub {f.name}: {annotation},")
            lines.append("}")
            blocks.append("\n".join(lines))
        return blocks

    def function(self, fn: ast.FnDecl) -> str:
        self.expr.fn = fn
        params = ", ".join(
            f"{p.name}: &{self.type_name(p.type)}" for p in fn.params
        )
        lines = [f"/// {self.model.doc(fn.name)}"]
        for p in fn.params:
            lines.append(f"/// * `{p.name}` - {self.model.doc(p.name)}")
        for pre in fn.pres:
            lines.append(f"/// # Panics")
            lines.append(f"/// Panics when the @pre `{self.expr.source(pre)}` fails.")
        for post in fn.posts:
            lines.append(f"/// @post `{self.expr.source(post)}`")
        lines.append(
            f"pub fn {_snake(fn.name)}({params}) -> {self.type_name(fn.returns)} {{"
        )
        for pre in fn.pres:
            source = self.expr.source(pre)
            lines.append(
                f'    assert!({self.expr.render(pre)}, "@pre violated: {source}");'
            )
        body = self.block(fn.body, 1)
        lines.extend(body or ['    unimplemented!()'])
        lines.append("}")
        self.expr.fn = None
        return "\n".join(lines)

    def block(self, block: ast.Block, depth: int) -> list[str]:
        pad = "    " * depth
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
                        f"{pad}{keyword} {self.expr.render_condition(stmt.condition)} {{"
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
        pad = "    " * depth
        if isinstance(stmt, ast.Result):
            detail = (
                f'Some("{stmt.outcome.payload}")' if stmt.outcome.payload else "None"
            )
            return [
                f"{pad}return Res {{ outcome: Outcome::{stmt.outcome.name}, "
                f"detail: {detail} }};"
            ]
        if isinstance(stmt, ast.Assign):
            context = self.expr.env.canonical(stmt.target.text)
            target = self.expr.render(stmt.target)
            return [f"{pad}{target} {stmt.op} {self.expr.render(stmt.value, context)};"]
        if isinstance(stmt, ast.Guard):
            source = self.expr.source(stmt.condition)
            return [
                f'{pad}assert!({self.expr.render_condition(stmt.condition)}, '
                f'"@guard violated: {source}");'
            ]
        if isinstance(stmt, ast.ExprStmt):
            return [f"{pad}{self.expr.render(stmt.expr)};"]
        if isinstance(stmt, ast.Block):
            return self.block(stmt, depth)
        raise TypeError(f"cannot render: {stmt!r}")  # pragma: no cover


def _render_test(backend: RustBackend, case: TestCase) -> str:
    name = f"{_snake(case.function.name)}_{case.index}_{case.label}"
    lines = [f"    /// {case.condition} => "
             f"{case.expected.text if case.expected else '?'}"]
    if not case.reachable:
        lines.append("    /// Unreachable: no input satisfies this branch together")
        lines.append("    /// with the function's @pre and the declared enum values.")
        lines.append("    #[test]")
        lines.append("    #[ignore]")
        lines.append(f"    fn {name}() {{}}")
        return "\n".join(lines)

    lines.append("    #[test]")
    lines.append(f"    fn {name}() {{")
    call_args = []
    for param in case.function.params:
        entity = backend.model.program.entity(param.type.name)
        if entity is None:
            call_args.append('&String::new()')
            continue
        parts = []
        for f in entity.fields:
            enum = backend.model.enum_of_field(entity.name, f.name)
            raw = case.arguments.get(param.name, {}).get(f.name, "")
            if enum:
                parts.append(f"{f.name}: {enum.name}::{raw}")
            elif backend.type_name(f.type, entity.name, f.name) == "String":
                parts.append(f'{f.name}: "{raw}".to_string()')
            elif backend.type_name(f.type, entity.name, f.name) == "bool":
                parts.append(f"{f.name}: {str(raw).lower()}")
            else:
                parts.append(f"{f.name}: {raw or 0}")
        lines.append(
            f"        let {param.name} = {entity.name} {{ {', '.join(parts)} }};"
        )
        call_args.append(f"&{param.name}")
    lines.append(
        f"        let result = {_snake(case.function.name)}({', '.join(call_args)});"
    )
    if case.expected is not None:
        lines.append(f"        assert_eq!(result.outcome, Outcome::{case.expected.name});")
        if case.expected.payload:
            lines.append(
                f'        assert_eq!(result.detail, Some("{case.expected.payload}"));'
            )
    lines.append("    }")
    return "\n".join(lines)


def transpile(program: ast.Program, dictionary, module: str = "generated") -> TranspileResult:
    model = build_model(program, dictionary)
    backend = RustBackend(model)

    parts = [HEADER]
    parts.extend(f"\n{block}\n" for block in backend.enums())
    parts.append(f"\n{backend.outcome_types()}\n")
    parts.extend(f"\n{block}\n" for block in backend.entities())
    parts.extend(f"\n{backend.function(fn)}\n" for fn in program.functions)

    cases = [c for fn in program.functions for c in branch_cases(model, fn)]
    if cases:
        # Rust keeps tests beside the code they exercise, so the generated tests
        # go in the same file rather than a separate one.
        test_lines = [
            "",
            "/// Generated from the #T assertions in the StrictIR source.",
            "///",
            "/// REQ-VAL-003 guarantees an assertion for every branch, so these",
            "/// cases describe the specified behaviour completely.",
            "#[cfg(test)]",
            "mod tests {",
            "    use super::*;",
            "",
        ]
        test_lines.append("\n\n".join(_render_test(backend, c) for c in cases))
        test_lines.append("}")
        parts.append("\n".join(test_lines) + "\n")

    result = TranspileResult()
    result.add(f"{module}.rs", "\n".join(parts).rstrip() + "\n")
    return result
