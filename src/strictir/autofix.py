"""Warning-level completions the compiler performs on the author's behalf.

REQ-VAL-101 and REQ-VAL-102 exist so that non-critical omissions do not block a
generating model. Both work the same way: warn, then inject a default into the
AST so that everything downstream -- validation, views, transpilation and the
canonical source output -- sees the completed program rather than the original.

The injected values are visible in `strictir build --emit strict`, which matters:
a silent default that never appears in any output is indistinguishable from a
bug, so the repaired source is always recoverable.
"""

from __future__ import annotations

from . import ast
from . import diagnostics as diag

DEFAULT_TTL = "30m"
DEFAULT_TIMEOUT = "5s"
DEFAULT_FALLBACK_OUTCOME = "ERR_UNAVAILABLE"


def apply(program: ast.Program) -> list[diag.Diagnostic]:
    """Complete the program in place, returning the warnings raised."""
    warnings: list[diag.Diagnostic] = []
    warnings.extend(_inject_state_ttl(program))
    warnings.extend(_inject_external_defaults(program))
    return warnings


def _inject_state_ttl(program: ast.Program) -> list[diag.Diagnostic]:
    """REQ-VAL-101: a state declaration without a lifetime gets the default."""
    warnings = []
    for state in program.states:
        if state.ttl is not None:
            continue
        state.ttl = DEFAULT_TTL
        warnings.append(
            diag.make(
                "WARN_MISSING_TTL",
                f"@state {state.name} declares no lifetime; "
                f"ttl:{DEFAULT_TTL} was injected.",
                target_symbol=state.name,
                offset=state.offset,
                injected={"ttl": DEFAULT_TTL},
            )
        )
    return warnings


def _inject_external_defaults(program: ast.Program) -> list[diag.Diagnostic]:
    """REQ-VAL-102: external calls get a timeout and a fallback handler."""
    warnings = []
    for fn in program.functions:
        if not fn.is_external:
            continue

        if fn.timeout is None:
            fn.timeout = DEFAULT_TIMEOUT
            warnings.append(
                diag.make(
                    "WARN_MISSING_TTL",
                    f"@fn {fn.name} is external but declares no @timeout; "
                    f"{DEFAULT_TIMEOUT} was injected.",
                    target_symbol=fn.name,
                    offset=fn.offset,
                    injected={"timeout": DEFAULT_TIMEOUT},
                )
            )

        if fn.fallback is None:
            fn.fallback = ast.Block(
                (ast.Result(ast.Outcome(DEFAULT_FALLBACK_OUTCOME)),), fn.offset
            )
            warnings.append(
                diag.make(
                    "WARN_MISSING_FALLBACK",
                    f"@fn {fn.name} performs external communication but declares no "
                    f"@fallback; a handler returning {DEFAULT_FALLBACK_OUTCOME} was injected.",
                    target_symbol=fn.name,
                    offset=fn.offset,
                    injected={"fallback": DEFAULT_FALLBACK_OUTCOME},
                )
            )
    return warnings
