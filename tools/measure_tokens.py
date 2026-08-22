#!/usr/bin/env python3
"""Measure what StrictIR costs, against real BPE tokenizers.

StrictIR exists to make a decision cheaper to state safely than to implement.
That is a quantitative claim, so it is measured here rather than argued, and
every design decision in `docs/` points at a number this script produced.

The tool is Python because tiktoken is Python. It is a development instrument,
not part of the product: the language ships as a single Rust binary with no
dependencies, and nothing in `crates/` imports anything from here.

Usage::

    python3 tools/measure_tokens.py                    # print the report
    python3 tools/measure_tokens.py -o docs/TOKENS.md
    python3 tools/measure_tokens.py --check-budget     # the reference budget
    python3 tools/measure_tokens.py --self-test        # what the report assumes
    python3 tools/measure_tokens.py --seed-cache DIR   # for blocked networks

Design rule: never fabricate a token count. Counts come from a real BPE encoder
or not at all. A bytes-per-token heuristic would bake the conclusion into the
instrument, which is exactly wrong for the non-ASCII questions below.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The reference document is a fixed cost every user of the language pays, so it
# is capped. Raised from 350 to 450 when `@must` was added: the constraint layer
# is what a model cannot satisfy by construction, and safety was chosen over the
# smaller document deliberately. See crates/strictir-core/src/reference.rs.
REFERENCE_BUDGET_TOKENS = 450

# --------------------------------------------------------------------------
# Tokenizer access
# --------------------------------------------------------------------------

# o200k_base backs the GPT-4o generation and has far better CJK coverage than
# cl100k_base. Measuring both shows how much a conclusion depends on the
# tokenizer, which is itself a result worth having.
PREFERRED_ENCODINGS = ("o200k_base", "cl100k_base")
DEFAULT_ENCODING = "o200k_base"

_ENCODER_CACHE: dict[str, object] = {}

OFFICIAL_BLOBS = {
    "cl100k_base": "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken",
    "o200k_base": "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken",
}

MIRRORS = {
    "cl100k_base": "https://raw.githubusercontent.com/zurawiki/tiktoken-rs/main/tiktoken-rs/assets/cl100k_base.tiktoken",
    "o200k_base": "https://raw.githubusercontent.com/zurawiki/tiktoken-rs/main/tiktoken-rs/assets/o200k_base.tiktoken",
}


def load_encoder(name: str):
    """Return a tiktoken encoder, or None when it cannot be loaded.

    Both failure modes are expected and non-fatal: tiktoken may not be
    installed, or it may be installed but unable to fetch its vocabulary.
    """
    if name in _ENCODER_CACHE:
        return _ENCODER_CACHE[name]
    try:
        import tiktoken
    except ImportError:
        _ENCODER_CACHE[name] = None
        return None
    try:
        encoder = tiktoken.get_encoding(name)
    except Exception:
        # Network blocked, unknown name, corrupt cache -- all the same to us.
        encoder = None
    _ENCODER_CACHE[name] = encoder
    return encoder


def available_encodings() -> list[str]:
    return [n for n in PREFERRED_ENCODINGS if load_encoder(n) is not None]


def count_tokens(text: str, encoding: str = DEFAULT_ENCODING) -> int | None:
    encoder = load_encoder(encoding)
    if encoder is None:
        return None
    return len(encoder.encode(text))


def pieces(text: str, encoding: str = DEFAULT_ENCODING) -> list[str] | None:
    """The exact token strings the encoder produces.

    This is what makes token cost legible: it shows *where* a name is being
    shattered, which is what actually drives the naming rules.
    """
    encoder = load_encoder(encoding)
    if encoder is None:
        return None
    return [
        encoder.decode_single_token_bytes(t).decode("utf-8", errors="replace")
        for t in encoder.encode(text)
    ]


def seed_cache(cache_dir: str) -> None:
    """Populate a tiktoken cache directory from mirrors.

    For networks where the official vocabulary host is blocked. tiktoken keys
    its cache by the SHA-1 of the official URL, so we store mirrored bytes under
    that key and tiktoken then loads them without any network access.
    """
    os.makedirs(cache_dir, exist_ok=True)
    for name, official in OFFICIAL_BLOBS.items():
        key = hashlib.sha1(official.encode()).hexdigest()
        dest = os.path.join(cache_dir, key)
        if os.path.exists(dest):
            print(f"{name}: cached already ({dest})")
            continue
        data = urllib.request.urlopen(MIRRORS[name], timeout=180).read()
        with open(dest, "wb") as handle:
            handle.write(data)
        print(f"{name}: {len(data)} bytes -> {dest}")
    print(f"\nNow export TIKTOKEN_CACHE_DIR={cache_dir}")


# --------------------------------------------------------------------------
# The compiler, as the report's own fact-checker
# --------------------------------------------------------------------------


def strictir_binary() -> str:
    """Path to a `strictir` built from the working tree.

    Built rather than found: a stale binary left over from an earlier checkout
    would report an earlier language, and the whole point of running the
    compiler here is that the report describes what actually ships.
    """
    if shutil.which("cargo") is not None:
        subprocess.run(["cargo", "build", "-q", "-p", "strictir-cli"], cwd=ROOT, check=True)
        return os.path.join(ROOT, "target", "debug", "strictir")
    for profile in ("release", "debug"):
        path = os.path.join(ROOT, "target", profile, "strictir")
        if os.path.exists(path):
            return path
    raise RuntimeError("no strictir binary and no cargo to build one")


def accepts(source: str) -> bool:
    """Does the real compiler accept this program?

    Measuring a notation the compiler would reject produces a number that
    describes nothing, so every generated program below is run through it.
    """
    binary = strictir_binary()
    path = os.path.join(ROOT, "target", ".measure.sir")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(source)  # no trailing newline: REQ-SYN-001
    result = subprocess.run(
        [binary, "check", path], capture_output=True, text=True
    )
    return result.returncode == 0


def reference_text() -> str:
    return subprocess.run(
        [strictir_binary(), "reference"], capture_output=True, text=True, check=True
    ).stdout


# --------------------------------------------------------------------------
# Section 1: the settled encoding decisions, re-measured on the table language
# --------------------------------------------------------------------------
#
# These questions were first settled against an earlier notation that no longer
# exists. Keeping the old numbers would mean documenting a language nobody can
# write, so they are asked again here of the language that ships. The sample is
# examples/login.sir verbatim; --self-test checks that it still is.

BASELINE = (
    "@db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};"
    "@fn Login(u:User)->Res@table(u.role,u.status)"
    "{[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,"
    "[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW}"
)

# Case is the only variable: same identifiers, same structure.
LOWER = BASELINE.lower()

# Keywords collapsed to single ASCII sigils. The language does not ship this;
# it is measured to show what the second encoding would have bought.
SIGIL = (
    "$User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};"
    "`Login(u:User)->Res~(u.role,u.status)"
    "{[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,"
    "[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW}"
)

# Every identifier replaced by a short id. Cheap until you need the meaning back.
INTERN = (
    "@db a{b:Enum[c,d,e]!,f:Enum[g,h,i]!};"
    "@fn j(k:a)->l@table(k.b,k.f)"
    "{[e,*]=>m,[e,h]=>m,[e,i]=>m,[*,h]=>n(o),[*,i]=>n(p),[*,g]=>m}"
)

# The symbol table that has to travel with INTERN for any of it to mean anything.
INTERN_WITH_SYMTAB = (
    "a:User,b:role,c:GUEST,d:STAFF,e:ADMIN,f:status,g:ACTIVE,h:SUSPENDED,"
    "i:DELETED,j:Login,k:u,l:Res,m:ALLOW,n:DENY,o:ERR_SUSPENDED,p:ERR_DELETED;"
) + INTERN

# Non-ASCII operators: fewer characters, more tokens.
NON_ASCII_OPS = (
    "@db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};"
    "@fn Login(u:User)→Res@table(u.role,u.status)"
    "{[ADMIN,*]⇒ALLOW,[ADMIN,SUSPENDED]⇒ALLOW,[ADMIN,DELETED]⇒ALLOW,"
    "[*,SUSPENDED]⇒DENY(ERR_SUSPENDED),[*,DELETED]⇒DENY(ERR_DELETED),[*,ACTIVE]⇒ALLOW}"
)

JAPANESE = (
    "@db 利用者{役割:Enum[来客,職員,管理者]!,状態:Enum[有効,停止,削除]!};"
    "@fn 認証(u:利用者)->結果@table(u.役割,u.状態)"
    "{[管理者,*]=>許可,[管理者,停止]=>許可,[管理者,削除]=>許可,"
    "[*,停止]=>拒否(停止中エラー),[*,削除]=>拒否(削除済エラー),[*,有効]=>許可}"
)

VARIANTS = {
    "1. 実装が受理する形（そのまま）": BASELINE,
    "2. 小文字統一": LOWER,
    "3. キーワードを sigil に": SIGIL,
    "4. 識別子インターン": INTERN,
    "5. 4 + シンボル表同梱": INTERN_WITH_SYMTAB,
    "6. 非ASCII演算子 (→ ⇒)": NON_ASCII_OPS,
    "7. 日本語識別子": JAPANESE,
}

SHATTER_SAMPLES = ["User", "利用者", "status", "状態", "ERR_SUSPENDED", "停止中エラー"]

# --------------------------------------------------------------------------
# Section 2: what a decision costs, as the number of cases grows
# --------------------------------------------------------------------------
#
# One policy, expressed four ways, over two axes of n values each:
#
#   ADMIN may act whatever its status; anyone else is denied while SUSPENDED
#   and allowed otherwise.
#
# The four notations decide identically. What differs is how much of the
# decision the author has to write down, and that is the whole question.

ROLES = ["ADMIN", "GUEST", "MEMBER", "STAFF", "OWNER", "AUDITOR", "SUPPORT", "PARTNER"]
STATUSES = [
    "SUSPENDED",
    "ACTIVE",
    "PENDING",
    "TRIAL",
    "LOCKED",
    "EXPIRED",
    "ARCHIVED",
    "DORMANT",
]


def policy(role: str, status: str) -> str:
    if role == "ADMIN":
        return "ALLOW"
    if status == "SUSPENDED":
        return "DENY(ERR_SUSPENDED)"
    return "ALLOW"


def _decls(n: int) -> str:
    roles = ",".join(ROLES[:n])
    statuses = ",".join(STATUSES[:n])
    return f"@db User{{role:Enum[{roles}]!,status:Enum[{statuses}]!}};"


def _table(n: int, rows: list[str]) -> str:
    return (
        _decls(n)
        + "@fn Login(u:User)->Res@table(u.role,u.status){"
        + ",".join(rows)
        + "}"
    )


def sir_exhaustive(n: int) -> str:
    """One row per combination. No wildcards, so no specificity to reason about."""
    rows = [
        f"[{role},{status}]=>{policy(role, status)}"
        for role in ROLES[:n]
        for status in STATUSES[:n]
    ]
    return _table(n, rows)


def sir_wildcard(n: int) -> str:
    """The notation as it ships: wildcards, but no catch-all.

    `[ADMIN,SUSPENDED]` has to be written even though `[ADMIN,*]` already says
    ALLOW: without it that combination matches `[ADMIN,*]` and `[*,SUSPENDED]`
    equally, which the checker calls ambiguous. Cheap notation is not allowed
    to be quietly order-dependent.
    """
    rows = ["[ADMIN,*]=>ALLOW", "[ADMIN,SUSPENDED]=>ALLOW", "[*,SUSPENDED]=>DENY(ERR_SUSPENDED)"]
    rows += [f"[*,{status}]=>ALLOW" for status in STATUSES[1:n]]
    return _table(n, rows)


def sir_catch_all(n: int) -> str:
    """What a catch-all would save -- if the checker allowed one, which it does not.

    Measured to price the safety rule rather than assume it is free.
    """
    rows = [
        "[ADMIN,*]=>ALLOW",
        "[ADMIN,SUSPENDED]=>ALLOW",
        "[*,SUSPENDED]=>DENY(ERR_SUSPENDED)",
        "[*,*]=>ALLOW",
    ]
    return _table(n, rows)


def python_impl(n: int) -> str:
    """The same policy in plain Python."""
    roles = ", ".join(f'"{r}"' for r in ROLES[:n])
    statuses = ", ".join(f'"{s}"' for s in STATUSES[:n])
    return f'''ROLES = ({roles})
STATUSES = ({statuses})


def login(role: str, status: str) -> str:
    if role == "ADMIN":
        return "ALLOW"
    if status == "SUSPENDED":
        return "DENY(ERR_SUSPENDED)"
    return "ALLOW"
'''


def python_tests(n: int) -> str:
    """The tests that buy what the checker gives for free.

    StrictIR rejects a table that leaves a combination undecided, so coverage is
    a property of the program. In Python it is a property of the test suite, and
    only if the suite also checks that its own case list is complete -- which is
    why that check is here. Leaving it out would measure a weaker guarantee.
    """
    cases = "\n".join(
        f'    ("{role}", "{status}", "{policy(role, status)}"),'
        for role in ROLES[:n]
        for status in STATUSES[:n]
    )
    return f'''import pytest

from policy import ROLES, STATUSES, login

CASES = [
{cases}
]


@pytest.mark.parametrize("role,status,want", CASES)
def test_login(role, status, want):
    assert login(role, status) == want


def test_the_cases_cover_every_combination():
    assert {{(r, s) for r, s, _ in CASES}} == {{(r, s) for r in ROLES for s in STATUSES}}
'''


SIZES = (2, 4, 6, 8)

# A "simple rule" for the break-even table: one axis, two values, no wildcard.
SIMPLE_SIR = (
    "@db User{status:Enum[ACTIVE,SUSPENDED]!};"
    "@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}"
)

SIMPLE_PYTHON = '''STATUSES = ("ACTIVE", "SUSPENDED")


def login(status: str) -> str:
    if status == "ACTIVE":
        return "ALLOW"
    return "DENY(ERR_SUSPENDED)"

import pytest

from policy import STATUSES, login

CASES = [
    ("ACTIVE", "ALLOW"),
    ("SUSPENDED", "DENY(ERR_SUSPENDED)"),
]


@pytest.mark.parametrize("status,want", CASES)
def test_login(status, want):
    assert login(status) == want


def test_the_cases_cover_every_combination():
    assert {s for s, _ in CASES} == set(STATUSES)
'''


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------


def _pct(new: int, base: int) -> str:
    return f"{round(100 * new / base)}%" if base else "n/a"


def _ratio(new: int, base: int) -> str:
    return f"{new / base:.2f}x" if base else "n/a"


def _cell(value) -> str:
    return "n/a" if value is None else str(value)


def section_variants(out: list[str], encoding: str) -> None:
    out.append(f"## 表記案の比較（`{encoding}`）")
    out.append("")
    out.append(
        "同じ判定を7通りに書いた。意味は全て同じで、変えたのは表記だけである。"
        "1 が実装の受理する形で、`examples/login.sir` と同一。"
    )
    out.append("")
    out.append("| 表記案 | トークン | 対1比 | 文字数 | UTF-8バイト | 非ASCII |")
    out.append("|---|---:|---:|---:|---:|---:|")
    base = count_tokens(BASELINE, encoding)
    for label, text in VARIANTS.items():
        tokens = count_tokens(text, encoding)
        out.append(
            f"| {label} | {_cell(tokens)} | "
            f"{_pct(tokens, base) if tokens and base else 'n/a'} | "
            f"{len(text)} | {len(text.encode('utf-8'))} | "
            f"{sum(1 for ch in text if ord(ch) > 0x7F)} |"
        )
    out.append("")


def section_shatter(out: list[str], encoding: str) -> None:
    out.append(f"### 識別子がどこで砕けるか（`{encoding}`）")
    out.append("")
    out.append(
        "非ASCII識別子が高いのは文字数ではなくトークン化の問題である。"
        "BPE は稀なバイト列を安くしない。"
    )
    out.append("")
    out.append("| 識別子 | トークン | 分割 |")
    out.append("|---|---:|---|")
    for sample in SHATTER_SAMPLES:
        parts = pieces(sample, encoding)
        shown = " ".join(f"`{p}`" for p in parts) if parts else "n/a"
        out.append(f"| `{sample}` | {_cell(count_tokens(sample, encoding))} | {shown} |")
    out.append("")


def scaling_rows(encoding: str) -> list[tuple]:
    rows = []
    for n in SIZES:
        sir_w = count_tokens(sir_wildcard(n), encoding)
        rows.append(
            (
                n,
                n * n,
                count_tokens(sir_exhaustive(n), encoding),
                sir_w,
                count_tokens(sir_catch_all(n), encoding),
                count_tokens(python_impl(n) + python_tests(n), encoding),
            )
        )
    return rows


def section_scaling(out: list[str], encoding: str) -> None:
    out.append(f"## 判定の数が増えたときの費用（`{encoding}`）")
    out.append("")
    out.append(
        "1つの方針を4通りに書き、軸の値の数 n を増やして測る。方針は"
        "「ADMIN は状態によらず許可、それ以外は SUSPENDED なら拒否」で、"
        "4通りとも同じ判定を下す。違うのは、著者がどれだけ書き下すかだけである。"
    )
    out.append("")
    out.append(
        "Python 側にテストを含めるのは、StrictIR が検査器で無料に与える"
        "「全組合せが決まっていること」を Python では試験で買うしかないためである。"
        "case 表自体の網羅性を確かめる試験まで含めて、はじめて同じ保証になる。"
    )
    out.append("")
    out.append(
        "| 軸 | 組合せ | 網羅列挙 | **疎な表（実装）** | 総取り（棄却される） | Python+テスト | 実装/Python |"
    )
    out.append("|---|---:|---:|---:|---:|---:|---:|")
    rows = scaling_rows(encoding)
    for n, combos, exhaustive, wildcard, catch_all, python in rows:
        ratio = _ratio(wildcard, python) if wildcard and python else "n/a"
        out.append(
            f"| {n}×{n} | {combos} | {_cell(exhaustive)} | **{_cell(wildcard)}** | "
            f"{_cell(catch_all)} | {_cell(python)} | **{ratio}** |"
        )
    out.append("")

    _, _, _, wildcard8, catch_all8, python8 = rows[-1]
    out.append(
        "**「総取り」の列は、実際には書けない表の値段である。** `[*,*]`（全セルが"
        "ワイルドカードの行、他言語の `else` にあたる）を1行置けば表は短くなるが、"
        "検査器はそれを棄却する（`CATCH_ALL_NOT_ALLOWED`）。"
    )
    out.append("")
    out.append(
        "禁じている理由は「既定値は行儀が悪い」ではなく、**列挙型に値が増えた"
        "ときの挙動**である。総取りが無ければ、`@db` に値を1つ足した瞬間に"
        "`MATRIX_INCOMPLETE` で落ち、その値の扱いを決めるまで通らない。"
        "総取りが1行あると、どの組合せも覆われているので、その検査は永久に"
        "鳴らない。前提と代わりの書き方は `docs/GUIDE.md` §4 にある。"
    )
    out.append("")
    if None not in (wildcard8, catch_all8, python8):
        out.append(
            f"この列との差がその規則の値段である。8×8 で "
            f"{catch_all8} 対 {wildcard8} トークン（差 {wildcard8 - catch_all8}）、"
            f"Python+テスト比では {_ratio(catch_all8, python8)} 対 "
            f"{_ratio(wildcard8, python8)}。**どちらも一桁小さい。**"
            "安全とトークンのトレードオフは、この規模ではほぼ消えている。"
        )
        out.append("")


def section_breakeven(out: list[str], encoding: str, reference: str) -> None:
    fixed = count_tokens(reference, encoding)
    out.append(f"## 参照文書の損益分岐（`{encoding}`）")
    out.append("")
    out.append(
        "AI は StrictIR を書くために参照文書を文脈へ入れる必要がある。"
        "Python にはそれが要らない。**言語の表面積は全利用者が払う固定費**であり、"
        "規則を何件書けばそれを回収できるかが、言語を使う価値の下限を決める。"
    )
    out.append("")
    out.append(f"固定費（`strictir reference` の実測）: **{_cell(fixed)} トークン**")
    out.append("")
    out.append("| 規則の種類 | StrictIR | Python+テスト | 1件あたりの削減 | 損益分岐 |")
    out.append("|---|---:|---:|---:|---:|")

    kinds = [("単純規則（1軸2値）", SIMPLE_SIR, SIMPLE_PYTHON)]
    for n in SIZES:
        kinds.append((f"{n}×{n} 表", sir_wildcard(n), python_impl(n) + python_tests(n)))

    for label, sir, python in kinds:
        s = count_tokens(sir, encoding)
        p = count_tokens(python, encoding)
        if s is None or p is None or p <= s:
            out.append(f"| {label} | {_cell(s)} | {_cell(p)} | n/a | n/a |")
            continue
        saving = p - s
        breakeven = fixed / saving if fixed else None
        out.append(
            f"| {label} | {s} | {p} | {saving} | "
            f"{'n/a' if breakeven is None else f'{breakeven:.1f}件'} |"
        )
    out.append("")
    out.append(
        "**機能を1つ足すたびに参照文書が太り、全利用者の損益分岐が上がる。**"
        "だから言語仕様は予算として扱い、"
        f"参照文書は {REFERENCE_BUDGET_TOKENS} トークンを上限に"
        "`--check-budget` で機械的に検査する。"
    )
    out.append("")


def section_harness(out: list[str], encoding: str) -> None:
    out.append(f"## ハーネスとの比較（`{encoding}`）")
    out.append("")
    out.append(
        "同じ安全性を「実装を残したまま外から検査する道具（ハーネス）」で得る案を"
        "測る。ハーネスは仕様を成果物として1つ増やす方式なので、実装は消えない。"
    )
    out.append("")
    out.append("| | 実装 | 仕様 | 試験 | 合計 |")
    out.append("|---|---:|---:|---:|---:|")
    n = 4
    impl = count_tokens(python_impl(n), encoding)
    tests = count_tokens(python_tests(n), encoding)
    spec = count_tokens(sir_wildcard(n), encoding)
    if None in (impl, tests, spec):
        out.append("| （トークナイザ無し） | n/a | n/a | n/a | n/a |")
        out.append("")
        return
    out.append(f"| 素の Python + テスト | {impl} | — | {tests} | **{impl + tests}** |")
    out.append(f"| ハーネス（実装と仕様が併存） | {impl} | {spec} | — | **{impl + spec}** |")
    out.append(f"| 言語（実装が存在しない） | — | {spec} | — | **{spec}** |")
    out.append("")
    out.append(
        f"ハーネスは試験を仕様に置き換えるので、素の Python + テストより安い"
        f"（{impl + tests} → {impl + spec}）。だが実装は残る。"
        f"言語にすると実装が成果物から消え、さらに {impl + spec} → {spec}、"
        f"ハーネスの {_ratio(spec, impl + spec)} になる。"
    )
    out.append("")
    out.append(
        f"**削減の内訳がこの決定の理由である。** 実装は同じ判定の二度目の記述であり、"
        f"仕様と食い違いうる唯一の場所でもある。ハーネスはそれを検査する道具を足す方式"
        f"（成果物 {impl} + {spec} トークン）で、言語はそれを存在させない方式"
        f"（{spec} トークン）である。安全性はどちらでも買えるが、"
        f"**残りの {impl} トークンは実装を消したときにだけ消える。**"
    )
    out.append("")


def build_report() -> str:
    encodings = available_encodings()
    out: list[str] = []
    out.append("# トークン実測結果")
    out.append("")
    out.append(
        "本ファイルは `python3 tools/measure_tokens.py -o docs/TOKENS.md` が生成する。"
        "手で編集しない。StrictIR の設計はここの数値を根拠に決まっており、"
        "設計を変えたければ数値で反証する。"
    )
    out.append("")

    if not encodings:
        out.append("> **警告: 実トークナイザを読み込めなかった。**")
        out.append(">")
        out.append(
            "> トークン数は出ない。近似で埋めることはしない —— "
            "バイト数からの推定は、まさに判断が必要な非ASCIIの事例で外れるためである。"
        )
        out.append(">")
        out.append("> `python3 tools/measure_tokens.py --seed-cache .tiktoken_cache`")
        out.append("")
        encodings = [DEFAULT_ENCODING]
    else:
        out.append(f"使用したトークナイザ: {', '.join(f'`{e}`' for e in encodings)}")
        out.append("")

    reference = reference_text()

    for encoding in encodings:
        section_variants(out, encoding)
    section_shatter(out, DEFAULT_ENCODING)
    for encoding in encodings:
        section_scaling(out, encoding)
    section_breakeven(out, DEFAULT_ENCODING, reference)
    section_harness(out, DEFAULT_ENCODING)

    section_conclusions(out, encodings)
    return "\n".join(out) + "\n"


def section_conclusions(out: list[str], encodings: list[str]) -> None:
    """The settled decisions, with the numbers filled in from this run.

    Written from the measurements rather than from memory: a conclusion that
    outlived its evidence is the failure mode this whole file exists to prevent.
    """
    out.append("## 決着した設計判断")
    out.append("")

    def spread(text: str) -> str:
        parts = []
        for encoding in encodings:
            base = count_tokens(BASELINE, encoding)
            other = count_tokens(text, encoding)
            if base and other:
                parts.append(f"`{encoding}` で {(other - base) / base:+.0%}")
        return "、".join(parts) if parts else "n/a"

    out.append(
        f"- **識別子は ASCII のまま。** 日本語識別子は文字数では短い（274 → 170）が、"
        f"トークンでは高い（{spread(JAPANESE)}）。BPE は稀なバイト列を安くしない。"
    )
    out.append(
        f"- **識別子のインターンはしない。** 単体では安い（{spread(INTERN)}）が、"
        f"意味を復元するシンボル表を同梱すると逆転する（{spread(INTERN_WITH_SYMTAB)}）。"
    )
    out.append(
        f"- **キーワードの sigil 化は採用しない。** 削減が {spread(SIGIL)} と小さく、"
        "参照文書に第二の対応表を載せる固定費（全利用者が払う）に見合わない。"
        "第二の表記を持たないので、`.sir` は1つの読み方しかない。"
    )
    out.append(
        f"- **非ASCII演算子も採用しない。** 文字は減るがトークンは増える（{spread(NON_ASCII_OPS)}）。"
    )
    out.append(
        "- **総取り `[*,*]` は禁止。** 既定値を1行置くと、列挙型に値が増えても"
        "`MATRIX_INCOMPLETE` が鳴らなくなる。上の表のとおり、そのために払う"
        "トークンは Python 比では誤差の範囲である。"
    )
    out.append("")


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------


def check_budget() -> int:
    """Fail when the reference document is over budget.

    The Rust side checks bytes so it can run without a tokenizer; this is the
    authoritative check, and CI runs it.
    """
    text = reference_text()
    failed = False
    for encoding in available_encodings():
        tokens = count_tokens(text, encoding)
        status = "OK " if tokens <= REFERENCE_BUDGET_TOKENS else "OVER"
        print(f"{status} {encoding}: {tokens} / {REFERENCE_BUDGET_TOKENS} tokens")
        if tokens > REFERENCE_BUDGET_TOKENS:
            failed = True
    if not available_encodings():
        print("no tokenizer available; cannot check the budget", file=sys.stderr)
        return 1
    if failed:
        print(
            "\nThe reference document is over budget. Every token here raises the\n"
            "break-even point for every user of the language, so this is a decision\n"
            "to make deliberately -- shrink the document, or drop a feature.",
            file=sys.stderr,
        )
        return 1
    return 0


def self_test() -> int:
    """The assumptions the report rests on, checked rather than trusted."""
    failures: list[str] = []

    example = os.path.join(ROOT, "examples", "login.sir")
    with open(example, encoding="utf-8") as handle:
        on_disk = handle.read()
    if on_disk != BASELINE:
        failures.append(
            f"the baseline sample is not {example}; the report would measure a "
            "notation that does not ship"
        )

    for n in SIZES:
        for name, source in (
            ("exhaustive", sir_exhaustive(n)),
            ("wildcard", sir_wildcard(n)),
        ):
            if not accepts(source):
                failures.append(f"{name} n={n} is rejected by the compiler")
        if accepts(sir_catch_all(n)):
            failures.append(
                f"catch-all n={n} was accepted; the report claims it is rejected"
            )
    if not accepts(SIMPLE_SIR):
        failures.append("the simple-rule sample is rejected by the compiler")
    if not accepts(BASELINE):
        failures.append("the baseline sample is rejected by the compiler")

    for label, text in VARIANTS.items():
        if "\n" in text:
            failures.append(f"variant {label!r} contains a newline")

    for message in failures:
        print(f"FAIL: {message}", file=sys.stderr)
    if failures:
        return 1
    print(f"OK: {len(SIZES) * 2 + 2} generated programs behave as the report claims")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", help="write the report to this file")
    parser.add_argument("--seed-cache", metavar="DIR", help="populate a tiktoken cache")
    parser.add_argument(
        "--check-budget",
        action="store_true",
        help=f"fail when the reference document exceeds {REFERENCE_BUDGET_TOKENS} tokens",
    )
    parser.add_argument(
        "--self-test", action="store_true", help="check what the report assumes"
    )
    args = parser.parse_args()

    if args.seed_cache:
        seed_cache(args.seed_cache)
        return 0
    if args.check_budget:
        return check_budget()
    if args.self_test:
        return self_test()

    report = build_report()
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(report)
        print(f"wrote {args.output}")
    else:
        print(report, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
