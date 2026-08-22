"""The strict encoding: word keywords, the form models generate and read."""

from __future__ import annotations

from .. import ast
from .dialect import STRICT
from .emitter import FLAT, render_expr, render_program

__all__ = ["render", "render_expr"]


def render(program: ast.Program) -> str:
    """The canonical single-line stream (REQ-SYN-001)."""
    return render_program(program, STRICT, FLAT)
