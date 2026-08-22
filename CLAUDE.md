# CLAUDE.md

Guidance for agents working in this repository.

## What this is

StrictIR: a language of sparse decision tables, written once and interpreted
directly, with a checker that proves every combination of the axes is decided.
It ships as a single dependency-free Rust binary.

**To write StrictIR itself, read `docs/AI_REFERENCE.md`** — 421 tokens, and it
is the output of `strictir reference`. The documents below are for working *on*
this repository.

| file | role |
|---|---|
| `docs/REQUIREMENTS.md` | The received requirements. **Authoritative.** Do not edit to match the implementation; change the implementation instead. |
| `docs/CASES.md` | **What the language accepts and refuses — the requirement and the test suite in one file.** Behaviour changes go here |
| `docs/SPEC.md` | Grammar, resolution, checking, diagnostics |
| `docs/TOKENS.md` | Measured token costs — generated |
| `docs/AI_REFERENCE.md` | What a model reads to write StrictIR — generated |

## Rules that bite

**`.sir` files must not end with a newline.** REQ-SYN-001 forbids newlines
anywhere, and that is a property of the bytes on disk, not just of the lexer.
Write them with `printf '%s'`, never `echo`. `.gitattributes` sets `*.sir -text`
so Git will not reintroduce one.

**Generated files are generated.** Do not hand-edit them:

```bash
export TIKTOKEN_CACHE_DIR=$PWD/.tiktoken_cache   # see below
python3 tools/measure_tokens.py -o docs/TOKENS.md
strictir reference > docs/AI_REFERENCE.md
```

`crates/strictir-cli/tests/cli.rs` diffs `docs/AI_REFERENCE.md` against the
binary, so a stale copy fails the suite.

**The reference document is a budget, not an outcome.** A model must have it in
context to write the language at all, so it is a fixed cost every user pays, and
every feature added to the language raises the break-even point for all of them.
The ceiling is 450 tokens — raised from 350 when `@must` arrived, deliberately,
because the constraint layer is the only check a model cannot satisfy by
construction. `python3 tools/measure_tokens.py --check-budget` enforces it and
CI runs it. Adding a feature means spending someone else's
budget — decide it deliberately, with the numbers.

**Diagnostic codes live in one place.** `crates/strictir-core/src/diag.rs` `ALL`
is the registry; `docs/SPEC.md` derives from it and
`crates/strictir-core/tests/docs.rs` fails if they drift. Adding a code means
adding its `fix` text too — the ch.6 protocol is what a model repairs its own
output from, and a code name alone does not say what to change.

**The AST is the single source of truth.** Checking is a property of it, the
canonical text is a rendering of it, and the prettified and expanded views are
renderings too. None of them is a second original.

## Tests

```bash
cargo test --workspace
cargo clippy --all-targets -- -D warnings
cargo fmt --all -- --check
bash tools/mutants.sh                            # whether the tests bite
python3 tools/measure_tokens.py --self-test      # what the report assumes
python3 tools/measure_tokens.py --check-budget   # the reference budget
```

There are no toolchain-gated skips, and CI runs every one of the above as a
required job. A skipped test looks exactly like a passing one, which is how the
prototype shipped a brace-chain bug in two backends at once.

**Behaviour is specified in `docs/CASES.md`, not here.** A case is a program
plus the result it demands; `tests/cases.rs` runs each one through the real
checker. Write new behaviour there — a human can read a case and say whether
the demand is right, which is the only check that catches a misunderstanding
rather than a slip.

**Redundancy is worth keeping only when the two copies fail differently.**
Everything in this repository is written by the same author, so "there is a
test" does not mean "this is checked". What survives that:

- **A declaration against a computation.** A case states an input and the result
  it demands; the checker derives one. Either being wrong shows up.
- **An independent oracle.** `tests/properties.rs` decides sparse tables by
  most-specific-wins and compares against exhaustive expansion, which needs no
  specificity reasoning at all.
- **The author's intent.** `@must` in a `.sir` file; `docs/REQUIREMENTS.md` for
  this repository. Only these catch "built the wrong thing".

What does not survive: a Rust assertion naming the diagnostic that the code
beside it pushes. It fails in exactly the cases the code does, so it says
nothing — that is transcription, not a second opinion. Delete those rather than
maintain them.

`tools/mutants.sh` is how you find out which kind you wrote: it breaks the
compiler on purpose and requires the suite to notice. A surviving mutation means
the behaviour is untested — add the case to `docs/CASES.md`, not a test.

For real token counts where the vocabulary host is blocked:

```bash
python3 tools/measure_tokens.py --seed-cache .tiktoken_cache
export TIKTOKEN_CACHE_DIR=$PWD/.tiktoken_cache
```

## Design decisions that are settled, and why

Decided by measurement (`docs/TOKENS.md`). Reopen them with numbers, not
intuition.

- **One decision, written once.** The earlier design declared a matrix, rewrote
  it as branches, and restated it as test vectors — three copies, and 1.06x the
  cost of plain Python plus tests. The table is the decision.
- **Sparse rows with wildcards, no catch-all.** Cost tracks the sum of the axes
  rather than their product: 0.15x of Python plus tests at 8×8. A blanket
  `[*,*]` would be cheaper still (0.10x) and is rejected, because it silences
  `MATRIX_INCOMPLETE` permanently: with a default row, adding a value to an
  enum can never leave a combination uncovered, so the one check this language
  exists for stops firing exactly when it is needed. The premise that argument
  rests on is written down in `docs/SPEC.md` §5.1 and `docs/GUIDE.md` §4 — if
  you reopen this, argue with those four points, not with the token counts.
- **Most-specific-wins, order-independent.** First-match makes the same table
  mean two things when sorted. Collisions become `AMBIGUOUS_TABLE_ROW`.
- **Identifiers stay ASCII.** Japanese identifiers cost +20% to +59% depending
  on the tokenizer. BPE does not make rare byte sequences cheap.
- **No identifier interning, no sigil keywords, no second encoding.** Interning
  looks like −24% until the symbol table travels with it (+33%). Sigils save 2%
  and would put a second keyword table in everyone's context.
- **No unbounded loops, ever.** Totality is what keeps coverage decidable.
- **Prettified output is deliberately not valid StrictIR.** It contains
  newlines. It is a view, never written back to a file.
