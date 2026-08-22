"""The compilation pipeline.

Order matters. Auto-injection (REQ-VAL-101/102) runs before validation so that
every later stage -- the gatekeeper checks, the views, the transpilers and the
canonical source output -- sees the completed program rather than the one the
author wrote.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import ast, autofix, validator
from . import diagnostics as diag
from .encode import render_compact, render_strict
from .parser import parse


@dataclass
class CompileResult:
    """Everything one compilation produced."""

    program: ast.Program | None
    diagnostics: list[diag.Diagnostic] = field(default_factory=list)

    @property
    def errors(self) -> list[diag.Diagnostic]:
        return [d for d in self.diagnostics if d.is_error]

    @property
    def warnings(self) -> list[diag.Diagnostic]:
        return [d for d in self.diagnostics if not d.is_error]

    @property
    def ok(self) -> bool:
        """True when the program passed validation 100% (REQ-TRP-001)."""
        return self.program is not None and not self.errors

    def source(self, encoding: str = "strict") -> str:
        """The canonical stream, including anything auto-injected."""
        if self.program is None:
            return ""
        return render_compact(self.program) if encoding == "compact" else render_strict(
            self.program
        )

    def response(self, *, encoding: str = "strict", include_source: bool = True) -> dict[str, Any]:
        """The ch.6 self-correction response."""
        source = self.source(encoding) if (include_source and self.program) else None
        return diag.build_response(self.diagnostics, source=source)


def compile_source(text: str, *, allow_trailing_newline: bool = False) -> CompileResult:
    """Lex, parse, auto-inject, then validate."""
    try:
        program = parse(text, allow_trailing_newline=allow_trailing_newline)
    except diag.CompileError as exc:
        # Lex and parse failures stop the pipeline: there is no tree to check.
        return CompileResult(None, [exc.diagnostic])

    diagnostics = autofix.apply(program)
    diagnostics.extend(validator.validate(program))
    return CompileResult(program, diagnostics)


def compile_file(path: str, *, allow_trailing_newline: bool = False) -> CompileResult:
    with open(path, encoding="utf-8") as handle:
        return compile_source(handle.read(), allow_trailing_newline=allow_trailing_newline)
