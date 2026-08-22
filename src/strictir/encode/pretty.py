"""Indented display for debugging (REQ-VIEW-003).

This is a *view*, never a file format. The requirement is explicit that the
prettified form is shown on screen and not written back, so nothing in the
toolchain reads it: `strictir fmt` prints it to stdout and stops there.
"""

from __future__ import annotations

from .. import ast
from .dialect import STRICT, Dialect
from .emitter import Layout, render_program

__all__ = ["render"]

INDENTED = Layout(indent="  ", newline="\n")


def render(program: ast.Program, dialect: Dialect = STRICT, indent: str = "  ") -> str:
    """Break the stream at `;` and `{}` and indent it for reading."""
    return render_program(program, dialect, Layout(indent=indent, newline="\n"))
