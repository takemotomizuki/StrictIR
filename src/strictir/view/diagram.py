"""REQ-VIEW-002: Mermaid diagrams derived from the AST.

Three kinds, each answering a different question about the program:

* `state`    -- what states exist and what moves between them (`@state`).
* `sequence` -- who calls whom, and under which contract (`@fn` call graph).
* `flow`     -- how one function's branches decide an outcome.

Labels go through the dictionary, so a diagram reads in the viewer's language
while the source stays ASCII.
"""

from __future__ import annotations

from .. import ast, validator
from .dictionary import Dictionary

KINDS = ("state", "sequence", "flow")


def _safe(identifier: str) -> str:
    """A Mermaid-safe node id."""
    return "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in identifier)


def _label(text: str) -> str:
    """Quote a label so punctuation cannot break Mermaid's parser."""
    escaped = text.replace('"', "'")
    return f'"{escaped}"'


def render_state_diagram(program: ast.Program, dictionary: Dictionary) -> str:
    states = program.states
    if not states:
        return "stateDiagram-v2\n  note \"no @state declarations\" as N1\n"

    lines = ["stateDiagram-v2"]
    for machine in states:
        lines.append(f"  state {_label(dictionary.term(machine.name))} as {_safe(machine.name)} {{")
        reachable = {t.dst for t in machine.transitions}
        for entry in [s for s in machine.states if s not in reachable]:
            lines.append(f"    [*] --> {_safe(entry)}")
        for transition in machine.transitions:
            event = (
                f" : {dictionary.term(transition.event)}" if transition.event else ""
            )
            lines.append(
                f"    {_safe(transition.src)} --> {_safe(transition.dst)}{event}"
            )
        for name in machine.states:
            translated = dictionary.term(name)
            if translated != name:
                lines.append(f"    {_safe(name)} : {translated}")
        lines.append("  }")
        if machine.ttl:
            lines.append(f"  note right of {_safe(machine.name)} : ttl {machine.ttl}")
    return "\n".join(lines) + "\n"


def render_sequence_diagram(program: ast.Program, dictionary: Dictionary) -> str:
    """Call relationships between declared functions, annotated with contracts."""
    lines = ["sequenceDiagram", "  autonumber"]
    participants = [fn.name for fn in program.functions]
    if not participants:
        return "sequenceDiagram\n  note over Caller: no @fn declarations\n"

    lines.append("  participant Caller")
    for name in participants:
        lines.append(f"  participant {_safe(name)} as {dictionary.term(name)}")

    known = {fn.name for fn in program.functions}
    for fn in program.functions:
        callees = [
            call.name
            for call, _ in ast.calls_in(fn.body)
            if call.name in known and call.name != fn.name
        ]
        source = _safe(fn.name)
        if not callees:
            lines.append(f"  Caller->>{source}: {dictionary.term(fn.name)}")
            for pre in fn.pres:
                lines.append(f"  note over {source}: pre {_flat(pre)}")
            outcomes = _outcomes_of(fn, dictionary)
            if outcomes:
                lines.append(f"  {source}-->>Caller: {outcomes}")
            continue
        for callee_name in dict.fromkeys(callees):
            callee = program.function(callee_name)
            lines.append(
                f"  {source}->>{_safe(callee_name)}: {dictionary.term(callee_name)}"
            )
            if callee is not None and callee.pres:
                conditions = ", ".join(_flat(p) for p in callee.pres)
                lines.append(f"  note over {_safe(callee_name)}: pre {conditions}")
            lines.append(f"  {_safe(callee_name)}-->>{source}: {_outcomes_of(callee, dictionary)}")
    return "\n".join(lines) + "\n"


def _flat(expr: ast.Expr) -> str:
    from ..encode.emitter import render_expr

    return render_expr(expr).replace(":", " ")


def _outcomes_of(fn: ast.FnDecl | None, dictionary: Dictionary) -> str:
    if fn is None:
        return ""
    names: list[str] = []
    for stmt in ast.walk_stmts(fn.body):
        if isinstance(stmt, ast.Result) and stmt.outcome.name not in names:
            names.append(stmt.outcome.name)
    return " / ".join(dictionary.term(n) for n in names)


def render_flow_diagram(
    program: ast.Program, dictionary: Dictionary, function: str | None = None
) -> str:
    """One function's branch structure as a decision flowchart."""
    functions = program.functions
    if function is not None:
        chosen = program.function(function)
        if chosen is None:
            raise ValueError(f"no such function: {function}")
        functions = [chosen]
    if not functions:
        return "flowchart TD\n  none[no @fn declarations]\n"

    lines = ["flowchart TD"]
    counter = 0
    for fn in functions:
        entry = f"{_safe(fn.name)}_in"
        lines.append(f"  {entry}([{_label(dictionary.term(fn.name))}])")
        previous = entry
        for branch in ast.branches(fn.body):
            counter += 1
            node = f"n{counter}"
            outcome = validator.branch_outcome(branch)
            result_node = f"r{counter}"
            if branch.is_default:
                lines.append(f"  {previous} --> {result_node}")
            else:
                condition = _flat(branch.condition)
                lines.append(f"  {node}{{{_label(condition)}}}")
                lines.append(f"  {previous} --> {node}")
                lines.append(f"  {node} -->|yes| {result_node}")
                previous = node
            label = (
                dictionary.term(outcome.name) if outcome is not None else "..."
            )
            lines.append(f"  {result_node}[{_label(label)}]")
            if not branch.is_default:
                lines.append(f"  {node} -.->|no| next{counter}[ ]")
                lines.append(f"  style next{counter} fill:none,stroke:none")
    return "\n".join(lines) + "\n"


def render_diagram(
    program: ast.Program,
    dictionary: Dictionary,
    kind: str = "state",
    function: str | None = None,
) -> str:
    if kind == "state":
        return render_state_diagram(program, dictionary)
    if kind == "sequence":
        return render_sequence_diagram(program, dictionary)
    if kind == "flow":
        return render_flow_diagram(program, dictionary, function)
    raise ValueError(f"unsupported diagram kind: {kind} (expected one of {KINDS})")
