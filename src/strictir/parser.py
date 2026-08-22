"""Recursive-descent parser for StrictIR.

The grammar is specified in `docs/SPEC.md`. Two decisions worth knowing about:

* Outcomes versus calls. `DENY(ERR_SUSPENDED)` and `notify(user)` are
  syntactically identical, so the parser pre-scans the token stream for `@fn`
  declarations and treats a call as a call only when the name is a declared
  function. Everything else in result position is an outcome. This keeps
  forward references working without a separate resolution pass.

* Expressions stop at `#T` and `->` naturally, because neither is an operator.
  That is what lets `?u.status==ACTIVE#T[...]->ALLOW` parse without lookahead.
"""

from __future__ import annotations

from . import ast
from . import diagnostics as diag
from .lexer import Token, TokenKind, tokenize

# Directives that may modify an @fn declaration, in any order.
FN_MODIFIERS = ("@pre", "@post", "@fallback", "@matrix", "@ext", "@timeout")

DEFAULT_TTL = "30m"


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0
        self.function_names = self._prescan_function_names(tokens)
        self._invariant_count = 0

    # -- token helpers ----------------------------------------------------

    @staticmethod
    def _prescan_function_names(tokens: list[Token]) -> set[str]:
        names = set()
        for i, tok in enumerate(tokens):
            if tok.is_directive("@fn") and i + 1 < len(tokens):
                nxt = tokens[i + 1]
                if nxt.kind is TokenKind.IDENT:
                    names.add(nxt.value)
        return names

    @property
    def current(self) -> Token:
        return self.tokens[self.pos]

    def peek(self, ahead: int = 1) -> Token:
        index = min(self.pos + ahead, len(self.tokens) - 1)
        return self.tokens[index]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        if tok.kind is not TokenKind.EOF:
            self.pos += 1
        return tok

    def at_end(self) -> bool:
        return self.current.kind is TokenKind.EOF

    def _fail(self, expected: str, token: Token | None = None) -> None:
        token = token or self.current
        if token.kind is TokenKind.EOF:
            diag.raise_error(
                "UNEXPECTED_EOF",
                f"Source ended while expecting {expected}.",
                offset=token.offset,
                expected=expected,
            )
        diag.raise_error(
            "UNEXPECTED_TOKEN",
            f"Expected {expected} but found {token.value!r} at column {token.offset + 1}.",
            offset=token.offset,
            expected=expected,
            found=token.value,
        )

    def expect_punct(self, value: str) -> Token:
        if not self.current.is_punct(value):
            self._fail(f"{value!r}")
        return self.advance()

    def expect_ident(self, what: str = "an identifier") -> Token:
        if self.current.kind is not TokenKind.IDENT:
            self._fail(what)
        return self.advance()

    def accept_punct(self, *values: str) -> Token | None:
        if self.current.is_punct(*values):
            return self.advance()
        return None

    def accept_directive(self, *values: str) -> Token | None:
        if self.current.is_directive(*values):
            return self.advance()
        return None

    # -- program ----------------------------------------------------------

    def parse_program(self) -> ast.Program:
        decls: list[ast.Decl] = []
        while not self.at_end():
            # Stray separators between declarations are harmless.
            if self.accept_punct(";"):
                continue
            decls.append(self.parse_decl())
        return ast.Program(tuple(decls))

    def parse_decl(self) -> ast.Decl:
        tok = self.current
        if tok.kind is not TokenKind.DIRECTIVE:
            self._fail("a declaration directive (@db, @invariant, @matrix, @state, @fn)")
        handlers = {
            "@db": self.parse_db,
            "@invariant": self.parse_invariant,
            "@matrix": self.parse_matrix,
            "@state": self.parse_state,
            "@fn": self.parse_fn,
        }
        handler = handlers.get(tok.value)
        if handler is None:
            self._fail("a declaration directive (@db, @invariant, @matrix, @state, @fn)")
        return handler()

    # -- @db --------------------------------------------------------------

    def parse_db(self) -> ast.DbDecl:
        start = self.advance().offset  # '@db'
        name = self.expect_ident("an entity name")
        self.expect_punct("{")
        fields: list[ast.Field] = []
        if not self.current.is_punct("}"):
            while True:
                fields.append(self.parse_field())
                if not self.accept_punct(","):
                    break
        self.expect_punct("}")
        self.accept_punct(";")
        return ast.DbDecl(name.value, tuple(fields), start)

    def parse_field(self) -> ast.Field:
        name = self.expect_ident("a field name")
        self.expect_punct(":")
        type_ref = self.parse_type()
        return ast.Field(name.value, type_ref, name.offset)

    def parse_type(self) -> ast.TypeRef:
        tok = self.expect_ident("a type name")
        enum_values: tuple[str, ...] = ()
        if tok.value == "Enum" or self.current.is_punct("["):
            self.expect_punct("[")
            values: list[str] = []
            if not self.current.is_punct("]"):
                while True:
                    values.append(self.expect_ident("an enum value").value)
                    if not self.accept_punct(","):
                        break
            self.expect_punct("]")
            enum_values = tuple(values)
        required = self.accept_punct("!") is not None
        return ast.TypeRef(tok.value, enum_values, required, tok.offset)

    # -- @invariant -------------------------------------------------------

    def parse_invariant(self) -> ast.InvariantDecl:
        start = self.advance().offset  # '@invariant'
        condition = self.parse_expr()
        self.accept_punct(";")
        self._invariant_count += 1
        return ast.InvariantDecl(condition, self._invariant_count, start)

    # -- @matrix ----------------------------------------------------------

    def parse_matrix(self) -> ast.MatrixDecl:
        start = self.advance().offset  # '@matrix'
        name = self.expect_ident("a matrix name")
        axes: tuple[str, ...] = ()
        if self.accept_directive("@axes"):
            axes = tuple(self.parse_ident_list())
        self.expect_punct("{")
        rows: list[ast.MatrixRow] = []
        if not self.current.is_punct("}"):
            while True:
                rows.append(self.parse_matrix_row())
                if not self.accept_punct(","):
                    break
        self.expect_punct("}")
        self.accept_punct(";")
        return ast.MatrixDecl(name.value, tuple(rows), axes, start)

    def parse_ident_list(self) -> list[str]:
        self.expect_punct("(")
        values: list[str] = []
        if not self.current.is_punct(")"):
            while True:
                values.append(self.expect_ident().value)
                if not self.accept_punct(","):
                    break
        self.expect_punct(")")
        return values

    def parse_matrix_row(self) -> ast.MatrixRow:
        start = self.expect_punct("[").offset
        values: list[str] = []
        if not self.current.is_punct("]"):
            while True:
                values.append(self.expect_ident("a matrix axis value").value)
                if not self.accept_punct(","):
                    break
        self.expect_punct("]")
        self.expect_punct("=>")
        return ast.MatrixRow(tuple(values), self.parse_outcome(), start)

    def parse_outcome(self) -> ast.Outcome:
        tok = self.expect_ident("an outcome name")
        payload: str | None = None
        if self.current.is_punct("("):
            self.advance()
            if not self.current.is_punct(")"):
                payload = self.expect_ident("an outcome payload").value
            self.expect_punct(")")
        return ast.Outcome(tok.value, payload, tok.offset)

    # -- @state -----------------------------------------------------------

    def parse_state(self) -> ast.StateDecl:
        start = self.advance().offset  # '@state'
        name = self.expect_ident("a state machine name")
        self.expect_punct("{")
        transitions: list[ast.Transition] = []
        if not self.current.is_punct("}"):
            while True:
                transitions.append(self.parse_transition())
                if not self.accept_punct(","):
                    break
        self.expect_punct("}")
        ttl: str | None = None
        while self.current.kind is TokenKind.DIRECTIVE:
            directive = self.advance()
            if directive.value == "@ttl":
                self.expect_punct("(")
                if self.current.kind is not TokenKind.DURATION:
                    self._fail("a duration such as 30m")
                ttl = self.advance().value
                self.expect_punct(")")
            else:
                self._fail("@ttl", directive)
        self.accept_punct(";")
        return ast.StateDecl(name.value, tuple(transitions), ttl, start)

    def parse_transition(self) -> ast.Transition:
        src = self.expect_ident("a source state")
        self.expect_punct("->")
        dst = self.expect_ident("a destination state")
        event: str | None = None
        if self.accept_directive("@on"):
            self.expect_punct("(")
            event = self.expect_ident("an event name").value
            self.expect_punct(")")
        return ast.Transition(src.value, dst.value, event, src.offset)

    # -- @fn --------------------------------------------------------------

    def parse_fn(self) -> ast.FnDecl:
        start = self.advance().offset  # '@fn'
        name = self.expect_ident("a function name")
        params = self.parse_params()
        self.expect_punct("->")
        returns = self.parse_type()

        pres: list[ast.Expr] = []
        posts: list[ast.Expr] = []
        matrices: list[str] = []
        fallback: ast.Block | None = None
        is_external = False
        timeout: str | None = None

        while self.current.kind is TokenKind.DIRECTIVE:
            directive = self.current
            if directive.value not in FN_MODIFIERS:
                self._fail("an @fn modifier (@pre, @post, @fallback, @matrix, @ext, @timeout)")
            self.advance()
            if directive.value == "@pre":
                pres.append(self.parse_braced_expr())
            elif directive.value == "@post":
                posts.append(self.parse_braced_expr())
            elif directive.value == "@fallback":
                fallback = self.parse_block()
            elif directive.value == "@matrix":
                matrices.extend(self.parse_ident_list())
            elif directive.value == "@ext":
                is_external = True
            elif directive.value == "@timeout":
                self.expect_punct("(")
                if self.current.kind is not TokenKind.DURATION:
                    self._fail("a duration such as 5s")
                timeout = self.advance().value
                self.expect_punct(")")

        body = self.parse_block()
        return ast.FnDecl(
            name=name.value,
            params=params,
            returns=returns,
            body=body,
            pres=tuple(pres),
            posts=tuple(posts),
            matrices=tuple(matrices),
            fallback=fallback,
            is_external=is_external,
            timeout=timeout,
            offset=start,
        )

    def parse_params(self) -> tuple[ast.Param, ...]:
        self.expect_punct("(")
        params: list[ast.Param] = []
        if not self.current.is_punct(")"):
            while True:
                name = self.expect_ident("a parameter name")
                self.expect_punct(":")
                params.append(ast.Param(name.value, self.parse_type(), name.offset))
                if not self.accept_punct(","):
                    break
        self.expect_punct(")")
        return tuple(params)

    def parse_braced_expr(self) -> ast.Expr:
        self.expect_punct("{")
        expr = self.parse_expr()
        self.expect_punct("}")
        return expr

    # -- statements -------------------------------------------------------

    def parse_block(self) -> ast.Block:
        start = self.expect_punct("{").offset
        stmts: list[ast.Stmt] = []
        while not self.current.is_punct("}"):
            if self.at_end():
                self._fail("'}'")
            if self.accept_punct(";"):
                continue
            stmts.append(self.parse_stmt())
        self.expect_punct("}")
        return ast.Block(tuple(stmts), start)

    def parse_stmt(self) -> ast.Stmt:
        if self.current.is_punct("?"):
            return self.parse_branch()
        if self.current.is_punct("{"):
            return self.parse_block()
        if self.current.is_directive("@guard"):
            offset = self.advance().offset
            return ast.Guard(self.parse_braced_expr(), offset)
        return self.parse_simple_stmt()

    def parse_branch(self) -> ast.Branch:
        start = self.expect_punct("?").offset
        condition: ast.Expr | None
        if self.current.kind is TokenKind.IDENT and self.current.value == "_":
            self.advance()
            condition = None  # the default branch
        else:
            condition = self.parse_expr()

        tests: list[ast.TestAssertion] = []
        while self.current.kind is TokenKind.TEST:
            tests.append(self.parse_test_assertion())

        self.expect_punct("->")
        action = self.parse_action()
        return ast.Branch(condition, tuple(tests), action, start)

    def parse_test_assertion(self) -> ast.TestAssertion:
        start = self.advance().offset  # '#T'
        self.expect_punct("[")
        pattern: list[str] = []
        while self.current.kind is TokenKind.IDENT:
            pattern.append(self.advance().value)
            if not self.accept_punct(","):
                break
        expected: ast.Outcome | None = None
        if self.accept_punct("=>"):
            if self.current.kind is TokenKind.IDENT:
                expected = self.parse_outcome()
        self.expect_punct("]")
        return ast.TestAssertion(tuple(pattern), expected, start)

    def parse_action(self) -> ast.Block:
        """Parse the right-hand side of `->`.

        Either a nested block, or a comma-separated sequence of statements whose
        last element is normally the outcome the branch yields.
        """
        if self.current.is_punct("{"):
            return self.parse_block()
        start = self.current.offset
        stmts: list[ast.Stmt] = [self.parse_simple_stmt()]
        while self.accept_punct(","):
            stmts.append(self.parse_simple_stmt())
        return ast.Block(tuple(stmts), start)

    def parse_simple_stmt(self) -> ast.Stmt:
        start = self.current.offset

        # An outcome is a bare identifier, optionally with a payload, that does
        # not name a declared function. Checked first because `DENY(ERR_X)` and
        # `notify(x)` are otherwise indistinguishable.
        if self.current.kind is TokenKind.IDENT and self._looks_like_outcome():
            return ast.Result(self.parse_outcome(), start)

        expr = self.parse_expr()
        if self.current.is_punct("=", "+=", "-="):
            op = self.advance().value
            if not isinstance(expr, ast.Name):
                diag.raise_error(
                    "UNEXPECTED_TOKEN",
                    f"Assignment target at column {start + 1} must be a field reference.",
                    offset=start,
                )
            return ast.Assign(expr, op, self.parse_expr(), start)
        return ast.ExprStmt(expr, start)

    def _looks_like_outcome(self) -> bool:
        """True when the identifier at the cursor is a result, not an expression."""
        name = self.current.value
        if name in self.function_names:
            return False
        nxt = self.peek()
        if nxt.is_punct("."):
            return False  # a field reference
        if nxt.is_punct("("):
            # `NAME(payload)` where NAME is not a declared function.
            return True
        # A bare identifier is an outcome only when nothing can continue an
        # expression; otherwise it is an operand.
        return not nxt.is_punct(
            "==", "!=", "<", "<=", ">", ">=", "&&", "||", "+", "-", "*", "=", "+=", "-="
        )

    # -- expressions ------------------------------------------------------

    def parse_expr(self) -> ast.Expr:
        return self.parse_implication()

    def parse_implication(self) -> ast.Expr:
        left = self.parse_or()
        if self.current.is_punct("=>"):
            offset = self.advance().offset
            # Right associative: `a=>b=>c` is `a=>(b=>c)`.
            return ast.Binary("=>", left, self.parse_implication(), offset)
        return left

    def parse_or(self) -> ast.Expr:
        left = self.parse_and()
        while self.current.is_punct("||"):
            offset = self.advance().offset
            left = ast.Binary("||", left, self.parse_and(), offset)
        return left

    def parse_and(self) -> ast.Expr:
        left = self.parse_comparison()
        while self.current.is_punct("&&"):
            offset = self.advance().offset
            left = ast.Binary("&&", left, self.parse_comparison(), offset)
        return left

    def parse_comparison(self) -> ast.Expr:
        left = self.parse_additive()
        if self.current.is_punct(*ast.COMPARISONS):
            op_token = self.advance()
            return ast.Binary(op_token.value, left, self.parse_additive(), op_token.offset)
        return left

    def parse_additive(self) -> ast.Expr:
        left = self.parse_unary()
        while self.current.is_punct("+", "-"):
            op_token = self.advance()
            left = ast.Binary(op_token.value, left, self.parse_unary(), op_token.offset)
        return left

    def parse_unary(self) -> ast.Expr:
        if self.current.is_punct("!", "-"):
            op_token = self.advance()
            return ast.Unary(op_token.value, self.parse_unary(), op_token.offset)
        return self.parse_primary()

    def parse_primary(self) -> ast.Expr:
        tok = self.current
        if tok.kind is TokenKind.NUMBER:
            self.advance()
            return ast.Num(int(tok.value), tok.offset)
        if tok.kind is TokenKind.DURATION:
            self.advance()
            return ast.Dur(tok.value, tok.offset)
        if tok.kind is TokenKind.STRING:
            self.advance()
            return ast.Str(tok.value, tok.offset)
        if tok.is_punct("("):
            self.advance()
            inner = self.parse_expr()
            self.expect_punct(")")
            return inner
        if tok.kind is TokenKind.IDENT:
            if tok.value == "_":
                self.advance()
                return ast.Wildcard(tok.offset)
            self.advance()
            if self.current.is_punct("("):
                self.advance()
                args: list[ast.Expr] = []
                if not self.current.is_punct(")"):
                    while True:
                        args.append(self.parse_expr())
                        if not self.accept_punct(","):
                            break
                self.expect_punct(")")
                return ast.Call(tok.value, tuple(args), tok.offset)
            path = [tok.value]
            while self.current.is_punct(".") and self.peek().kind is TokenKind.IDENT:
                self.advance()
                path.append(self.advance().value)
            return ast.Name(tuple(path), tok.offset)
        self._fail("an expression")
        raise AssertionError("unreachable")  # pragma: no cover


def parse(source: str, *, allow_trailing_newline: bool = False) -> ast.Program:
    """Parse StrictIR source into a Program, raising CompileError on failure."""
    tokens = tokenize(source, allow_trailing_newline=allow_trailing_newline)
    return Parser(tokens).parse_program()
