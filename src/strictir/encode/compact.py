"""The compact encoding: sigil keywords, for storage and transport.

Measured at roughly 11% fewer tokens than strict with lowercase identifiers, and
about 21% fewer than the requirements document's chapter-8 sample. See
`docs/TOKENS.md`. Identifiers are untouched, so nothing needs a symbol table and
meaning survives the trip.
"""

from __future__ import annotations

from .. import ast
from .dialect import COMPACT
from .emitter import FLAT, render_program

__all__ = ["render"]


def render(program: ast.Program) -> str:
    return render_program(program, COMPACT, FLAT)
