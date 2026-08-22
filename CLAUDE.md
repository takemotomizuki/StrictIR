# CLAUDE.md

Guidance for agents working in this repository.

## What this is

StrictIR: a single-line intermediate language for AI-to-AI transmission,
plus a verifying compiler, an on-demand view engine and transpilers to Python,
TypeScript and Rust.

**To write StrictIR itself, read `docs/AI_REFERENCE.md`** — it is generated,
English, and meant to be pasted into a prompt. The documents below are for
working *on* this repository.

| file | role |
|---|---|
| `docs/REQUIREMENTS.md` | The received requirements. **Authoritative.** Do not edit to match the implementation; change the implementation instead. |
| `docs/SPEC.md` | Grammar and validation semantics |
| `docs/ENCODINGS.md` | The two surface encodings |
| `docs/TOKENS.md` | Measured token costs — generated |
| `docs/AI_REFERENCE.md` | Reference for models writing StrictIR — generated |

## Rules that bite

**`.sir` files must not end with a newline.** REQ-SYN-001 forbids newlines
anywhere, and that is a property of the bytes on disk, not just of the lexer.
Write them with `printf '%s'`, never `echo`. `.gitattributes` sets `*.sir -text`
so Git will not reintroduce one.

**Generated files are generated.** Do not hand-edit `docs/TOKENS.md` or
`docs/AI_REFERENCE.md`:

```bash
python3 tools/measure_tokens.py -o docs/TOKENS.md
python3 tools/gen_ai_reference.py -o docs/AI_REFERENCE.md
```

**Diagnostic codes live in one place.** `src/strictir/diagnostics.py` `CODES` is
the registry; `docs/SPEC.md` and `docs/AI_REFERENCE.md` derive from it, and tests
fail if they drift. Adding a code means adding its `fix` text too — the ch.6
protocol is what a model repairs its own output from.

**The AST is the single source of truth.** Encodings are codecs over it and
validation is a property of it. A change that makes one encoding parse
differently from the other is a bug, and `tests/test_encodings.py` will say so.

## Tests

```bash
python3 -m pytest                              # everything
STRICTIR_REQUIRE_TOOLCHAINS=1 python3 -m pytest  # what CI runs
```

Toolchain-dependent tests (tsc, rustc, node) skip when the tool is absent. That
is convenient locally and dangerous in CI, because a skipped test looks exactly
like a passing one — so CI sets `STRICTIR_REQUIRE_TOOLCHAINS=1`, which turns those
skips into failures. If you add a test that needs an external tool, gate it with
`requires_toolchain()` from `tests/conftest.py` rather than a bare `skipif`.

The transpiler tests compile their output with the real toolchains and run the
generated tests. Assertions on generated *text* are weak: a stray brace passes
every string check and fails `tsc`. Prefer compiling.

For real token counts where the vocabulary host is blocked:

```bash
python3 tools/measure_tokens.py --seed-cache .tiktoken_cache
export TIKTOKEN_CACHE_DIR=$PWD/.tiktoken_cache
```

## Design decisions that are settled, and why

These were decided by measurement (`docs/TOKENS.md`). Reopen them with numbers,
not intuition.

- **Identifiers stay ASCII.** Japanese identifiers cost +23% to +60% depending on
  the tokenizer. BPE does not make rare byte sequences cheap.
- **No identifier interning.** It looks like −29% until the symbol table needed
  to recover meaning travels with it, which puts it at +19%.
- **Two encodings, not three.** They differ only by a keyword table, so the codec
  is stateless and bijective.
- **Prettified output is deliberately not valid StrictIR.** It contains newlines.
  It is a view, never written back to a file.
