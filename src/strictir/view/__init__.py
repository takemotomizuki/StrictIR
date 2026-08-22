"""The human view engine (requirements ch.4).

Nothing here is ever written to the repository. Every document is rendered from
the AST on demand, so the specification cannot drift away from the code that
implements it -- there is no second copy to fall out of date.
"""

from .diagram import render_diagram
from .dictionary import Dictionary, load_dictionary
from .spec import render_spec

__all__ = ["Dictionary", "load_dictionary", "render_diagram", "render_spec"]
