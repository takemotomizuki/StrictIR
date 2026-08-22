"""Command line interface.

Exit codes are meant to be useful in a pipeline: 0 when the program is
acceptable, 1 when the gatekeeper rejected it, 2 for a usage problem. Every
command that compiles first will refuse to do its work on a rejected program,
so a broken specification cannot leak into a document or into generated code.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import ast
from . import diagnostics as diag
from . import tokens as tokenlib
from .compiler import compile_source
from .encode import render_compact, render_pretty, render_strict
from .encode.dialect import COMPACT, STRICT
from .transpile import TARGETS, transpile
from .view import load_dictionary, render_diagram, render_spec
from .view.diagram import KINDS

EXIT_OK = 0
EXIT_REJECTED = 1
EXIT_USAGE = 2


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        raise SystemExit(f"strictir: cannot read {path}: {exc.strerror}")


def _compile(args):
    result = compile_source(
        _read(args.file), allow_trailing_newline=args.allow_trailing_newline
    )
    return result


def _report(result, *, quiet: bool = False) -> None:
    """Human-readable diagnostics on stderr."""
    if quiet:
        return
    for item in result.diagnostics:
        marker = "error" if item.is_error else "warning"
        column = f":{item.offset + 1}" if item.offset is not None else ""
        target = f" [{item.target_symbol}]" if item.target_symbol else ""
        print(
            f"{marker}{column}{target} {item.code}: {item.message}", file=sys.stderr
        )


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def cmd_build(args) -> int:
    result = _compile(args)

    if args.json:
        response = result.response(encoding=args.emit if args.emit != "ast" else "strict")
        if args.emit == "ast" and result.program is not None:
            response["ast"] = ast.to_dict(result.program)
        print(diag.to_json(response))
        return EXIT_OK if result.ok else EXIT_REJECTED

    _report(result)
    if not result.ok:
        return EXIT_REJECTED
    if args.emit == "ast":
        print(json.dumps(ast.to_dict(result.program), ensure_ascii=False, indent=2))
    else:
        print(result.source(args.emit))
    return EXIT_OK


def cmd_check(args) -> int:
    result = _compile(args)
    if args.json:
        print(diag.to_json(result.response(include_source=False)))
    else:
        _report(result)
        if result.ok:
            counts = f"{len(result.warnings)} warning(s)" if result.warnings else "clean"
            print(f"OK: {args.file} passed validation ({counts})", file=sys.stderr)
    return EXIT_OK if result.ok else EXIT_REJECTED


def cmd_view(args) -> int:
    result = _compile(args)
    _report(result)
    if not result.ok:
        return EXIT_REJECTED
    dictionary = load_dictionary(args.lang, args.dict)
    output = render_spec(result.program, dictionary, args.format)
    # REQ-VAL-103 warnings can only be known after rendering.
    for warning in dictionary.diagnostics():
        print(f"warning {warning.code}: {warning.message}", file=sys.stderr)
    print(output)
    return EXIT_OK


def cmd_diagram(args) -> int:
    result = _compile(args)
    _report(result)
    if not result.ok:
        return EXIT_REJECTED
    dictionary = load_dictionary(args.lang, args.dict)
    try:
        output = render_diagram(result.program, dictionary, args.kind, args.function)
    except ValueError as exc:
        print(f"strictir: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.fenced:
        print(f"```mermaid\n{output.rstrip()}\n```")
    else:
        print(output, end="")
    return EXIT_OK


def cmd_fmt(args) -> int:
    """REQ-VIEW-003: prettify for reading. Never written back to the file."""
    result = _compile(args)
    _report(result, quiet=True)
    if result.program is None:
        _report(result)
        return EXIT_REJECTED
    dialect = COMPACT if args.encoding == "compact" else STRICT
    print(render_pretty(result.program, dialect=dialect, indent=" " * args.indent))
    return EXIT_OK


def cmd_transpile(args) -> int:
    result = _compile(args)
    _report(result)
    if not result.ok:
        print(
            "strictir: refusing to transpile a program that failed validation "
            "(REQ-TRP-001)",
            file=sys.stderr,
        )
        return EXIT_REJECTED

    dictionary = load_dictionary(args.lang, args.dict)
    module = args.module or os.path.splitext(os.path.basename(args.file))[0]
    generated = transpile(
        result.program, dictionary, args.target, module, verified=True
    )
    for warning in dictionary.diagnostics():
        print(f"warning {warning.code}: {warning.message}", file=sys.stderr)

    if args.output:
        for path in generated.write(args.output):
            print(path)
    else:
        for name, content in generated.files.items():
            print(f"// ==== {name} ====" if not name.endswith(".py") else f"# ==== {name} ====")
            print(content)
    return EXIT_OK


def cmd_tokens(args) -> int:
    result = _compile(args)
    _report(result, quiet=True)
    if result.program is None:
        _report(result)
        return EXIT_REJECTED

    variants = {
        "strict": render_strict(result.program),
        "compact": render_compact(result.program),
    }
    encodings = tokenlib.available_encodings()
    if not encodings:
        print(
            "strictir: no BPE tokenizer available, so token counts cannot be "
            "reported.\n"
            "        Install tiktoken; in a restricted network seed its cache "
            "with\n"
            "        `python3 tools/measure_tokens.py --seed-cache DIR` and set "
            "TIKTOKEN_CACHE_DIR.\n"
            "        Character counts are not a substitute: BPE cost tracks "
            "vocabulary\n"
            "        hits, not length.",
            file=sys.stderr,
        )
        for label, text in variants.items():
            print(f"{label:8s} chars={len(text):5d} bytes={len(text.encode()):5d}")
        return EXIT_OK

    for encoding in encodings:
        print(f"{encoding}:")
        baseline = None
        for label, text in variants.items():
            measured = tokenlib.measure(text, label, encoding)
            baseline = baseline if baseline is not None else measured.tokens
            delta = (
                f"  {(measured.tokens - baseline) / baseline * 100:+.0f}%"
                if baseline
                else ""
            )
            print(
                f"  {label:8s} tokens={measured.tokens:5d} chars={measured.chars:5d}"
                f"{delta}"
            )
    return EXIT_OK


def cmd_codes(args) -> int:
    """Dump the diagnostic registry, which SPEC.md documents."""
    if args.json:
        print(json.dumps(
            {
                code: {
                    "severity": spec.severity.value,
                    "category": spec.category.value,
                    "requirement": spec.requirement,
                    "summary": spec.summary,
                }
                for code, spec in diag.CODES.items()
            },
            ensure_ascii=False,
            indent=2,
        ))
        return EXIT_OK
    width = max(len(c) for c in diag.CODES)
    for code, spec in diag.CODES.items():
        print(f"{code:<{width}}  {spec.severity.value:<7}  {spec.requirement}  {spec.summary}")
    return EXIT_OK


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="strictir",
        description="StrictIR: verifying compiler, view engine and transpiler.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def with_source(sub, *, dictionary: bool = False):
        sub.add_argument("file", help="path to an StrictIR source file")
        sub.add_argument(
            "--allow-trailing-newline",
            action="store_true",
            help="tolerate exactly one newline at end of file (REQ-SYN-001 forbids "
            "it by default)",
        )
        if dictionary:
            sub.add_argument("--lang", default="ja", help="dictionary language (default: ja)")
            sub.add_argument("--dict", default=None, help="directory holding dict.<lang>.json")
        return sub

    build = with_source(subparsers.add_parser(
        "build", help="compile and emit the canonical source"))
    build.add_argument("--json", action="store_true",
                       help="emit the ch.6 self-correction response")
    build.add_argument("--emit", choices=["strict", "compact", "ast"], default="strict")
    build.set_defaults(func=cmd_build)

    check = with_source(subparsers.add_parser("check", help="validate only"))
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=cmd_check)

    view = with_source(
        subparsers.add_parser("view", help="render the requirements document"),
        dictionary=True,
    )
    view.add_argument("--format", choices=["md", "html"], default="md")
    view.set_defaults(func=cmd_view)

    diagram = with_source(
        subparsers.add_parser("diagram", help="render a Mermaid diagram"),
        dictionary=True,
    )
    diagram.add_argument("--kind", choices=list(KINDS), default="state")
    diagram.add_argument("--function", default=None, help="restrict a flow diagram")
    diagram.add_argument("--fenced", action="store_true",
                         help="wrap the output in a ```mermaid fence")
    diagram.set_defaults(func=cmd_diagram)

    fmt = with_source(subparsers.add_parser(
        "fmt", help="prettified display only; never written back to the file"))
    fmt.add_argument("--encoding", choices=["strict", "compact"], default="strict")
    fmt.add_argument("--indent", type=int, default=2)
    fmt.set_defaults(func=cmd_fmt)

    trans = with_source(
        subparsers.add_parser("transpile", help="generate target code"),
        dictionary=True,
    )
    trans.add_argument("--target", choices=list(TARGETS), required=True)
    trans.add_argument("-o", "--output", default=None, help="directory to write into")
    trans.add_argument("--module", default=None, help="generated module name")
    trans.set_defaults(func=cmd_transpile)

    tok = with_source(subparsers.add_parser(
        "tokens", help="measure the encodings against real tokenizers"))
    tok.set_defaults(func=cmd_tokens)

    codes = subparsers.add_parser("codes", help="list every diagnostic code")
    codes.add_argument("--json", action="store_true")
    codes.set_defaults(func=cmd_codes)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except diag.CompileError as exc:
        # Anything the pipeline did not already turn into a result.
        print(diag.to_json(diag.build_response([exc.diagnostic])), file=sys.stderr)
        return EXIT_REJECTED


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
