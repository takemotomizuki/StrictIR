"""Surface encodings of the StrictIR AST.

Two encodings, differing only by a fixed keyword table:

* `strict`  -- word keywords (`@db`, `@fn`). What a model generates and reads.
* `compact` -- sigil keywords (`$`, `` ` ``). For storage and transport, ~11%
  cheaper in tokens.

The mapping is a stateless bijection, so no symbol table travels with the source
and identifiers keep their meaning in both. `pretty` is a third *output* form for
human debugging only; it is never written back to a file (REQ-VIEW-003).
"""

from .compact import render as render_compact
from .dialect import COMPACT, SIGIL_TO_KEYWORD, STRICT, Dialect
from .pretty import render as render_pretty
from .strict import render as render_strict, render_expr

__all__ = [
    "COMPACT",
    "STRICT",
    "SIGIL_TO_KEYWORD",
    "Dialect",
    "render_compact",
    "render_expr",
    "render_pretty",
    "render_strict",
]
