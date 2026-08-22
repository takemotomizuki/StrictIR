"""REQ-VIEW-001: render the AST as a human requirements document.

Rendered on demand and never stored. The traceability column in the matrix
tables is the reason this beats a hand-written specification: it is computed
from the same coverage analysis the compiler gates on, so a row can only be
reported as implemented if the gatekeeper agrees that it is.
"""

from __future__ import annotations

import html
from dataclasses import dataclass

from .. import ast, logic, validator
from ..encode.emitter import render_expr, render_type
from .dictionary import Dictionary

# Phrasing per language. The structure is shared; only the connectives differ.
PHRASES: dict[str, dict[str, str]] = {
    "ja": {
        "==": "{left}が{right}である",
        "!=": "{left}が{right}でない",
        "<": "{left}が{right}未満である",
        "<=": "{left}が{right}以下である",
        ">": "{left}が{right}を超える",
        ">=": "{left}が{right}以上である",
        "&&": "{left}、かつ{right}",
        "||": "{left}、または{right}",
        "=>": "{left}ならば{right}",
        "!": "{operand}でない",
        "title": "要件定義書",
        "generated": "本書は StrictIR の構文木から動的に生成されている。ファイルとして保存されることはない。",
        "model": "データモデル",
        "invariants": "不変条件",
        "matrices": "ユースケースマトリクス",
        "functions": "機能仕様",
        "states": "状態遷移",
        "field": "フィールド",
        "type": "型",
        "required": "必須",
        "outcome": "結果",
        "condition": "条件",
        "tests": "テスト",
        "coverage": "実装",
        "pre": "事前条件",
        "post": "事後保証",
        "signature": "シグネチャ",
        "otherwise": "上記以外",
        "yes": "はい",
        "no": "いいえ",
        "uncovered": "未実装",
        "transition": "遷移",
        "event": "契機",
        "ttl": "生存期間",
        "external": "外部通信",
        "timeout": "タイムアウト",
        "fallback": "フォールバック",
        "none": "なし",
        "empty": "定義なし",
        "axis": "軸{n}",
    },
    "en": {
        "==": "{left} is {right}",
        "!=": "{left} is not {right}",
        "<": "{left} is less than {right}",
        "<=": "{left} is at most {right}",
        ">": "{left} is greater than {right}",
        ">=": "{left} is at least {right}",
        "&&": "{left}, and {right}",
        "||": "{left}, or {right}",
        "=>": "if {left} then {right}",
        "!": "not {operand}",
        "title": "Requirements",
        "generated": "Rendered from the StrictIR AST on demand; never stored as a file.",
        "model": "Data model",
        "invariants": "Invariants",
        "matrices": "Use case matrices",
        "functions": "Functions",
        "states": "State machines",
        "field": "Field",
        "type": "Type",
        "required": "Required",
        "outcome": "Outcome",
        "condition": "Condition",
        "tests": "Tests",
        "coverage": "Implemented by",
        "pre": "Precondition",
        "post": "Postcondition",
        "signature": "Signature",
        "otherwise": "otherwise",
        "yes": "yes",
        "no": "no",
        "uncovered": "not implemented",
        "transition": "Transition",
        "event": "Event",
        "ttl": "Lifetime",
        "external": "External call",
        "timeout": "Timeout",
        "fallback": "Fallback",
        "none": "none",
        "empty": "none declared",
        "axis": "Axis {n}",
    },
}


@dataclass
class Renderer:
    program: ast.Program
    dictionary: Dictionary
    # Set while rendering one function, so `u.status` can be looked up as
    # `User.status` and pick up the entity's own wording.
    env: "logic.TypeEnv | None" = None

    @property
    def phrases(self) -> dict[str, str]:
        return PHRASES.get(self.dictionary.lang, PHRASES["en"])

    def word(self, key: str) -> str:
        return self.phrases[key]

    def name(self, key: str) -> str:
        if self.env is not None and "." in key:
            canonical = self.env.canonical(key)
            translated = self.dictionary.term(canonical)
            if translated != canonical:
                return translated
        return self.dictionary.term(key)

    def axis_label(self, matrix: ast.MatrixDecl, index: int) -> str:
        """Declared axis names go through the dictionary; generated ones do not.

        `AXIS0` is the renderer's own invention, so counting it as a missing
        dictionary entry would report a gap the author never created.
        """
        if index < len(matrix.axes):
            return self.name(matrix.axes[index])
        return self.phrases["axis"].format(n=index + 1)

    # -- expressions ---------------------------------------------------

    def describe(self, expr: ast.Expr | None) -> str:
        """Turn a condition into a sentence using the dictionary."""
        if expr is None:
            return self.word("otherwise")
        if isinstance(expr, ast.Name):
            return self.name(expr.text)
        if isinstance(expr, ast.Num):
            return str(expr.value)
        if isinstance(expr, (ast.Dur, ast.Str)):
            return str(expr.value)
        if isinstance(expr, ast.Wildcard):
            return self.word("otherwise")
        if isinstance(expr, ast.Call):
            args = "、".join(self.describe(a) for a in expr.args)
            return f"{self.name(expr.name)}({args})"
        if isinstance(expr, ast.Unary):
            template = self.phrases.get(expr.op)
            if template:
                return template.format(operand=self.describe(expr.operand))
            return f"{expr.op}{self.describe(expr.operand)}"
        if isinstance(expr, ast.Binary):
            template = self.phrases.get(expr.op)
            if template:
                return template.format(
                    left=self.describe(expr.left), right=self.describe(expr.right)
                )
            return (
                f"{self.describe(expr.left)} {expr.op} {self.describe(expr.right)}"
            )
        return render_expr(expr)  # pragma: no cover

    def describe_outcome(self, outcome: ast.Outcome | None) -> str:
        if outcome is None:
            return "-"
        text = self.name(outcome.name)
        if outcome.payload:
            text += f"（{self.name(outcome.payload)}）"
        return text

    # -- sections ------------------------------------------------------

    def data_model(self) -> list["Node"]:
        out: list[Node] = []
        for entity in self.program.entities:
            out.append(Heading(3, self.dictionary.gloss(entity.name)))
            rows = []
            for f in entity.fields:
                type_text = render_type(f.type)
                if f.type.enum_values:
                    values = "、".join(self.name(v) for v in f.type.enum_values)
                    type_text = f"{self.name(f.type.name)}［{values}］"
                rows.append([
                    self.dictionary.gloss(f"{entity.name}.{f.name}"),
                    type_text,
                    self.word("yes") if f.type.required else self.word("no"),
                ])
            out.append(Table(
                [self.word("field"), self.word("type"), self.word("required")], rows
            ))
        return out

    def invariants(self) -> list["Node"]:
        if not self.program.invariants:
            return []
        items = [self.describe(inv.condition) for inv in self.program.invariants]
        return [Heading(2, self.word("invariants")), Bullets(items)]

    def matrices(self) -> list["Node"]:
        if not self.program.matrices:
            return []
        out: list[Node] = [Heading(2, self.word("matrices"))]
        for matrix in self.program.matrices:
            out.append(Heading(3, self.dictionary.gloss(matrix.name)))
            functions = validator.bound_functions(self.program, matrix)
            headers = [
                self.axis_label(matrix, i) for i in range(matrix.width)
            ] + [self.word("outcome"), self.word("coverage")]

            rows = []
            for row in matrix.rows:
                owner = self._owner_of(functions, matrix, row)
                rows.append(
                    [self.name(v) for v in row.values]
                    + [self.describe_outcome(row.outcome), owner]
                )
            out.append(Table(headers, rows))
        return out

    def _owner_of(self, functions, matrix, row) -> str:
        for fn in functions:
            branch = validator.responsible_branch(fn, matrix, row)
            if branch is None:
                continue
            if branch.is_default:
                return f"{self.name(fn.name)}: {self.word('otherwise')}"
            # The condition belongs to the owning function, so it has to be read
            # in that function's scope for `u.status` to resolve to its entity.
            previous, self.env = self.env, logic.TypeEnv(self.program, fn)
            try:
                condition = self.describe(branch.condition)
            finally:
                self.env = previous
            return f"{self.name(fn.name)}: {condition}"
        return self.word("uncovered")

    def functions(self) -> list["Node"]:
        if not self.program.functions:
            return []
        out: list[Node] = [Heading(2, self.word("functions"))]
        for fn in self.program.functions:
            self.env = logic.TypeEnv(self.program, fn)
            out.append(Heading(3, self.dictionary.gloss(fn.name)))
            params = "、".join(
                f"{self.name(p.name)}: {self.name(p.type.name)}" for p in fn.params
            )
            facts = [f"{self.word('signature')}: {params or self.word('none')} → "
                     f"{self.name(fn.returns.name)}"]
            for pre in fn.pres:
                facts.append(f"{self.word('pre')}: {self.describe(pre)}")
            for post in fn.posts:
                facts.append(f"{self.word('post')}: {self.describe(post)}")
            if fn.is_external:
                facts.append(
                    f"{self.word('external')}: {self.word('timeout')} {fn.timeout}"
                )
            if fn.fallback is not None:
                outcomes = [
                    self.describe_outcome(s.outcome)
                    for s in fn.fallback.stmts
                    if isinstance(s, ast.Result)
                ]
                facts.append(
                    f"{self.word('fallback')}: {'、'.join(outcomes) or self.word('none')}"
                )
            out.append(Bullets(facts))

            branches = ast.branches(fn.body)
            if branches:
                rows = []
                for branch in branches:
                    tests = "、".join(
                        self.describe_outcome(t.expected) for t in branch.tests
                    ) or "-"
                    rows.append([
                        self.word("otherwise") if branch.is_default
                        else self.describe(branch.condition),
                        self.describe_outcome(validator.branch_outcome(branch)),
                        tests,
                    ])
                out.append(Table(
                    [self.word("condition"), self.word("outcome"), self.word("tests")],
                    rows,
                ))
        self.env = None
        return out

    def states(self) -> list["Node"]:
        if not self.program.states:
            return []
        out: list[Node] = [Heading(2, self.word("states"))]
        for state in self.program.states:
            out.append(Heading(3, self.dictionary.gloss(state.name)))
            out.append(Bullets([f"{self.word('ttl')}: {state.ttl or self.word('none')}"]))
            rows = [
                [
                    f"{self.name(t.src)} → {self.name(t.dst)}",
                    self.name(t.event) if t.event else "-",
                ]
                for t in state.transitions
            ]
            out.append(Table([self.word("transition"), self.word("event")], rows))
        return out

    def document(self) -> list["Node"]:
        nodes: list[Node] = [Heading(1, self.word("title")), Note(self.word("generated"))]
        model = self.data_model()
        if model:
            nodes.append(Heading(2, self.word("model")))
            nodes.extend(model)
        nodes.extend(self.invariants())
        nodes.extend(self.matrices())
        nodes.extend(self.functions())
        nodes.extend(self.states())
        if len(nodes) == 2:
            nodes.append(Note(self.word("empty")))
        return nodes


# --------------------------------------------------------------------------
# A tiny document model, so Markdown and HTML share one traversal
# --------------------------------------------------------------------------


@dataclass
class Heading:
    level: int
    text: str


@dataclass
class Note:
    text: str


@dataclass
class Bullets:
    items: list[str]


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]


Node = Heading | Note | Bullets | Table


def _to_markdown(nodes: list[Node]) -> str:
    out: list[str] = []
    for node in nodes:
        if isinstance(node, Heading):
            out.append(f"{'#' * node.level} {node.text}")
        elif isinstance(node, Note):
            out.append(f"> {node.text}")
        elif isinstance(node, Bullets):
            out.extend(f"- {item}" for item in node.items)
        elif isinstance(node, Table):
            out.append("| " + " | ".join(node.headers) + " |")
            out.append("|" + "---|" * len(node.headers))
            for row in node.rows:
                out.append("| " + " | ".join(row) + " |")
        out.append("")
    return "\n".join(out).strip() + "\n"


HTML_STYLE = """
body{font-family:system-ui,-apple-system,"Hiragino Sans","Noto Sans JP",sans-serif;
line-height:1.7;max-width:56rem;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
h1{border-bottom:2px solid #333;padding-bottom:.3rem}
h3{margin-top:1.6rem;color:#333}
table{border-collapse:collapse;width:100%;margin:.6rem 0}
th,td{border:1px solid #ccc;padding:.4rem .6rem;text-align:left;vertical-align:top}
th{background:#f2f2f2}
blockquote{color:#666;border-left:4px solid #ddd;margin:0;padding:.2rem 1rem}
"""


def _to_html(nodes: list[Node], title: str) -> str:
    body: list[str] = []
    for node in nodes:
        if isinstance(node, Heading):
            body.append(f"<h{node.level}>{html.escape(node.text)}</h{node.level}>")
        elif isinstance(node, Note):
            body.append(f"<blockquote>{html.escape(node.text)}</blockquote>")
        elif isinstance(node, Bullets):
            items = "".join(f"<li>{html.escape(i)}</li>" for i in node.items)
            body.append(f"<ul>{items}</ul>")
        elif isinstance(node, Table):
            head = "".join(f"<th>{html.escape(h)}</th>" for h in node.headers)
            rows = "".join(
                "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>"
                for row in node.rows
            )
            body.append(f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>")
    return (
        "<!doctype html>\n<html><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(title)}</title><style>{HTML_STYLE}</style></head>"
        f"<body>{''.join(body)}</body></html>\n"
    )


def render_spec(
    program: ast.Program, dictionary: Dictionary, fmt: str = "md"
) -> str:
    """Render the requirements document in Markdown or HTML."""
    renderer = Renderer(program, dictionary)
    nodes = renderer.document()
    if fmt == "html":
        return _to_html(nodes, renderer.word("title"))
    if fmt == "md":
        return _to_markdown(nodes)
    raise ValueError(f"unsupported format: {fmt}")
