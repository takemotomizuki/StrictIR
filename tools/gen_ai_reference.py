#!/usr/bin/env python3
"""Generate `docs/AI_REFERENCE.md`, the reference a model reads to write StrictIR.

The human documentation (README, SPEC, ENCODINGS) is Japanese prose meant to be
read once. This is a different artifact: it is written to be pasted into a
prompt, so it is English -- `docs/TOKENS.md` measured that English costs fewer
tokens -- and it is terse rather than discursive.

Two parts are generated rather than written:

* the diagnostic table, from `diagnostics.CODES`
* every worked example, which is compiled before being emitted

Both exist because drift is not hypothetical here: SPEC.md fell out of sync with
the registry during development, and only a test caught it. A reference the
model trusts must not be able to describe a compiler that does not exist.

Usage::

    python3 tools/gen_ai_reference.py -o docs/AI_REFERENCE.md
    python3 tools/gen_ai_reference.py --check     # fail if the file is stale
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from strictir import diagnostics as diag  # noqa: E402
from strictir import tokens as tk  # noqa: E402
from strictir.compiler import compile_source  # noqa: E402
from strictir.encode import render_compact  # noqa: E402
from strictir.encode.dialect import SIGIL_TO_KEYWORD  # noqa: E402

# --------------------------------------------------------------------------
# Worked examples. Each is compiled during generation; a program that does not
# behave as claimed here stops the build rather than reaching a reader.
# --------------------------------------------------------------------------

EXAMPLES: list[tuple[str, str, str]] = [
    (
        "Minimal function",
        "Every branch needs a #T assertion, and `?_` is the default branch.",
        "@fn Ping()->Res{?_#T[=>OK]->OK}",
    ),
    (
        "Entity, contract and matrix",
        "A matrix row is covered by the first branch whose constraints fit it.",
        "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};"
        "@matrix AuthMatrix{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY(ERR_SUSPENDED)};"
        "@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}"
        "{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}",
    ),
    (
        "Invariant and the write that satisfies it",
        "A path making the premise true must also establish the conclusion.",
        "@db User{status:Enum[ACTIVE,DELETED]!};"
        "@invariant User.status==DELETED=>Session.count==0;"
        "@fn Purge(u:User)->Res{?_#T[=>OK]->u.status=DELETED,Session.count=0,OK}",
    ),
    (
        "Establishing a callee's precondition",
        "The guard must imply the @pre; enum domains are used to decide that.",
        "@db User{status:Enum[ACTIVE,SUSPENDED]!};"
        "@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}{?_#T[=>OK]->OK}"
        "@fn Handle(u:User)->Res"
        "{?u.status==ACTIVE#T[=>OK]->Login(u);?_#T[=>NG]->NG}",
    ),
    (
        "Multi-cell branch",
        "Separate #T assertions let one branch cover several matrix rows.",
        "@db User{role:Enum[CUSTOMER,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};"
        "@matrix M{[ADMIN,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,"
        "[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY};"
        "@fn F(u:User)->R@matrix(M)"
        "{?u.role==ADMIN#T[ADMIN,ACTIVE=>ALLOW]#T[ADMIN,SUSPENDED=>ALLOW]->ALLOW;"
        "?u.status==ACTIVE#T[CUSTOMER,ACTIVE=>ALLOW]->ALLOW;"
        "?_#T[CUSTOMER,SUSPENDED=>DENY]->DENY}",
    ),
]

# Programs that must be rejected, shown with the code they produce. Verified at
# generation time in both directions: it must fail, and with this exact code.
REJECTED: list[tuple[str, str]] = [
    ("@fn F()->R{?a==1#T[=>OK]->OK;?_->NG}", "TEST_ASSERTION_MISMATCH"),
    (
        "@db User{status:Enum[ACTIVE,SUSPENDED]!};"
        "@matrix M{[C,ACTIVE]=>ALLOW,[C,SUSPENDED]=>DENY};"
        "@fn F(u:User)->R{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW}",
        "MATRIX_INCOMPLETE",
    ),
    (
        "@db User{status:Enum[ACTIVE,DELETED]!};"
        "@invariant User.status==DELETED=>Session.count==0;"
        "@fn Purge(u:User)->R{?_#T[=>OK]->u.status=DELETED,OK}",
        "INVARIANT_VIOLATION",
    ),
    (
        "@db User{status:Enum[ACTIVE,SUSPENDED]!};"
        "@fn Login(u:User)->R@pre{u.status!=SUSPENDED}{?_#T[=>OK]->OK}"
        "@fn Handle(u:User)->R{?_#T[=>OK]->Login(u)}",
        "PRE_CONDITION_UNSATISFIED",
    ),
]

GRAMMAR = """\
program     = { decl }
decl        = db | invariant | matrix | state | fn

db          = "@db" NAME "{" [ field { "," field } ] "}" ";"
field       = NAME ":" type
type        = NAME [ "[" NAME { "," NAME } "]" ] [ "!" ]      ; "!" = required

invariant   = "@invariant" expr ";"                            ; usually P "=>" Q

matrix      = "@matrix" NAME [ "@axes" "(" NAME { "," NAME } ")" ]
              "{" row { "," row } "}" ";"
row         = "[" NAME { "," NAME } "]" "=>" outcome
outcome     = NAME [ "(" NAME ")" ]                            ; DENY(ERR_X)

state       = "@state" NAME "{" trans { "," trans } "}" [ "@ttl" "(" DUR ")" ] ";"
trans       = NAME "->" NAME [ "@on" "(" NAME ")" ]

fn          = "@fn" NAME "(" [ param { "," param } ] ")" "->" type { mod } block
param       = NAME ":" type
mod         = "@pre" "{" expr "}" | "@post" "{" expr "}" | "@fallback" block
            | "@matrix" "(" NAME { "," NAME } ")" | "@ext" | "@timeout" "(" DUR ")"

block       = "{" [ stmt { ";" stmt } ] "}"
stmt        = branch | "@guard" "{" expr "}" | assign | call | outcome
branch      = "?" ( expr | "_" ) { test } "->" action
test        = "#T" "[" [ NAME { "," NAME } ] "=>" [ outcome ] "]"
action      = block | stmt { "," stmt }                        ; last stmt is the result
assign      = path ( "=" | "+=" | "-=" ) expr

expr        = implication
implication = or [ "=>" implication ]                          ; right associative
or          = and { "||" and }
and         = cmp { "&&" cmp }
cmp         = add [ ( "==" | "!=" | "<" | "<=" | ">" | ">=" ) add ]
add         = unary { ( "+" | "-" ) unary }
unary       = ( "!" | "-" ) unary | primary
primary     = INT | DUR | "'" STR "'" | "_" | "(" expr ")"
            | NAME "(" [ expr { "," expr } ] ")" | path
path        = NAME { "." NAME }

NAME        = [A-Za-z_][A-Za-z0-9_]*
DUR         = [0-9]+ [smhd]                                    ; 30m, 5s
"""

HARD_RULES = """\
1. ONE LINE. No `\\n`, `\\r`, `\\v` or `\\f` anywhere, including at end of file.
2. NO COMMENTS. `//`, `/*`, `*/`, `--` and a bare `#` are all errors. `#T` is the
   test marker and is the only legal use of `#`.
3. ASCII ONLY. Readable names live in `dict.<lang>.json`, never in identifiers.
4. EVERY BRANCH NEEDS A TEST. `?` count must not exceed `#T[...]` count.
5. EVERY MATRIX ROW NEEDS A BRANCH. Uncovered rows reject the build.
6. A WRITE THAT TRIGGERS AN INVARIANT MUST SATISFY IT on the same path.
7. A CALL MUST ESTABLISH THE CALLEE'S @pre before reaching it.
"""


def _fence(text: str) -> str:
    return "```\n" + text.rstrip() + "\n```"


def _verify_examples() -> None:
    for title, _, source in EXAMPLES:
        result = compile_source(source)
        if not result.ok:
            codes = [e.code for e in result.errors]
            raise SystemExit(
                f"example {title!r} does not compile: {codes}\n  {source}"
            )
    for source, expected in REJECTED:
        result = compile_source(source)
        if result.ok:
            raise SystemExit(f"rejected example unexpectedly compiled: {source}")
        actual = [e.code for e in result.errors]
        if expected not in actual:
            raise SystemExit(
                f"rejected example gave {actual}, expected {expected}:\n  {source}"
            )


def build() -> str:
    _verify_examples()
    out: list[str] = []

    out.append("# StrictIR reference for models")
    out.append("")
    out.append(
        "Generated by `tools/gen_ai_reference.py`. The diagnostic table comes from "
        "the compiler's own registry and every example below is compiled during "
        "generation, so this file cannot describe a compiler that does not exist."
    )
    out.append("")
    out.append(
        "StrictIR is a single-line intermediate language. A compiler validates "
        "specification completeness -- matrix coverage, test presence, invariants "
        "and call contracts -- and refuses to build otherwise. Write StrictIR; the "
        "compiler tells you precisely what is missing."
    )
    out.append("")

    out.append("## Hard rules")
    out.append("")
    out.append(HARD_RULES.rstrip())
    out.append("")

    out.append("## Grammar")
    out.append("")
    out.append(_fence(GRAMMAR))
    out.append("")

    out.append("## Keyword spellings")
    out.append("")
    out.append(
        "Two encodings denote the same program. Write `strict`; `compact` is for "
        "storage and transport and costs about 21% fewer tokens. The lexer accepts "
        "both, so they may be mixed."
    )
    out.append("")
    out.append("| strict | compact |")
    out.append("|---|---|")
    for sigil, keyword in SIGIL_TO_KEYWORD.items():
        out.append(f"| `{keyword}` | `{sigil}` |")
    out.append("")
    out.append(
        "Every other keyword (`@state`, `@post`, `@fallback`, `@ext`, `@timeout`, "
        "`@ttl`, `@on`, `@axes`, `@guard`) is spelled the same in both."
    )
    out.append("")

    out.append("## Examples")
    out.append("")
    for title, note, source in EXAMPLES:
        out.append(f"**{title}.** {note}")
        out.append("")
        out.append(_fence(source))
        out.append("")
    out.append("The same program in `compact`:")
    out.append("")
    out.append(_fence(render_compact(compile_source(EXAMPLES[1][2]).program)))
    out.append("")

    out.append("## Rejected programs")
    out.append("")
    out.append("Each of these fails with the code shown.")
    out.append("")
    for source, code in REJECTED:
        out.append(f"`{code}`")
        out.append("")
        out.append(_fence(source))
        out.append("")

    out.append("## Self-correction protocol")
    out.append("")
    out.append(
        "On failure the compiler emits the primary error at the top level, so it "
        "can be acted on without walking a list. `fix` states the remedy; "
        "`details` carries the specifics."
    )
    out.append("")
    out.append(_fence(
        '{"status":"COMPILE_ERROR","error_code":"MATRIX_INCOMPLETE",\n'
        ' "target_symbol":"AuthMatrix",\n'
        ' "details":{"missing_patterns":["[CUSTOMER, SUSPENDED]"],"message":"..."},\n'
        ' "fix":"Add a branch covering each pattern in \'missing_patterns\', ...",\n'
        ' "errors":[...],"warnings":[...],"source":"<canonical stream>"}'
    ))
    out.append("")
    out.append(
        "`source` is the canonical program including anything the compiler "
        "injected, so it is what to amend. `status` is `OK` when only warnings "
        "remain; warnings never block a build."
    )
    out.append("")

    out.append("## Diagnostics")
    out.append("")
    out.append("| code | when | fix |")
    out.append("|---|---|---|")
    for code, spec in diag.CODES.items():
        out.append(f"| `{code}` | {spec.summary} | {spec.fix} |")
    out.append("")

    out.append("## Commands")
    out.append("")
    out.append(_fence(
        "strictir check FILE --json          # validate, exit 1 if rejected\n"
        "strictir build FILE --json          # validate and return the canonical source\n"
        "strictir build FILE --emit compact  # transport encoding\n"
        "strictir transpile FILE --target python|typescript|rust -o DIR"
    ))

    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", default=None)
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero if the output file is missing or stale",
    )
    parser.add_argument("--measure", action="store_true", help="report token cost")
    args = parser.parse_args()

    content = build()

    if args.measure:
        for encoding in tk.available_encodings() or []:
            measured = tk.measure(content, "AI_REFERENCE.md", encoding)
            print(f"{encoding}: {measured.tokens} tokens, {measured.chars} chars")
        if not tk.available_encodings():
            print("no tokenizer available; token cost not reported", file=sys.stderr)
        return 0

    if args.check:
        target = args.output or os.path.join(
            os.path.dirname(__file__), "..", "docs", "AI_REFERENCE.md"
        )
        if not os.path.exists(target):
            print(f"{target} does not exist", file=sys.stderr)
            return 1
        current = open(target, encoding="utf-8").read()
        if current != content:
            print(f"{target} is stale; regenerate it", file=sys.stderr)
            return 1
        print(f"{target} is up to date")
        return 0

    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(content)
        print(f"wrote {args.output}")
    else:
        print(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
