"""Target code generation (requirements ch.5).

REQ-TRP-001 gates this: only a program that passed validation 100% may be
transpiled, which `transpile` enforces rather than trusting the caller.
"""

from __future__ import annotations

from .. import ast
from ..view.dictionary import Dictionary
from .base import TARGETS, TranspileResult
from . import python, rust, typescript

BACKENDS = {
    "python": python.transpile,
    "typescript": typescript.transpile,
    "rust": rust.transpile,
}

__all__ = ["BACKENDS", "TARGETS", "TranspileResult", "transpile"]


class NotVerified(RuntimeError):
    """Raised when transpilation is attempted on a program that failed validation."""


def transpile(
    program: ast.Program,
    dictionary: Dictionary,
    target: str,
    module: str = "generated",
    *,
    verified: bool = False,
) -> TranspileResult:
    """Generate target code for a verified program.

    `verified` is required rather than assumed: the whole premise of the
    toolchain is that generated code descends only from a specification the
    gatekeeper accepted, so the caller has to state that it did.
    """
    if not verified:
        raise NotVerified(
            "REQ-TRP-001: only a program that passed validation may be transpiled"
        )
    if target not in BACKENDS:
        raise ValueError(f"unsupported target: {target} (expected one of {TARGETS})")
    return BACKENDS[target](program, dictionary, module)
