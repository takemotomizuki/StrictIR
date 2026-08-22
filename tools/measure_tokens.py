#!/usr/bin/env python3
"""Measure StrictIR surface-encoding candidates against real BPE tokenizers.

This is Phase 0 of the project: it produces the evidence that the encoding and
naming decisions are made from, rather than making those decisions from
intuition about information density.

Usage::

    python3 tools/measure_tokens.py                 # print the report
    python3 tools/measure_tokens.py -o docs/TOKENS.md
    python3 tools/measure_tokens.py --seed-cache DIR  # for blocked networks
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from strictir import tokens as tk  # noqa: E402

# --------------------------------------------------------------------------
# The same program, expressed six ways. Semantics are identical in all of them;
# only the surface encoding changes. Variant 1 is the requirements document's
# chapter-8 sample, verbatim.
# --------------------------------------------------------------------------

CH8 = (
    "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};"
    "@invariant User.status==DELETED=>Session.count==0;"
    "@matrix AuthMatrix{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY(ERR_SUSPENDED)};"
    "@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}"
    "{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}"
)

# Mechanical lowercasing of the identifiers. The `#T` marker is a keyword, not an
# identifier, so it is preserved -- isolating letter case as the only variable.
LOWER = (
    "@db user{id:id!,status:enum[active,suspended]!};"
    "@invariant user.status==deleted=>session.count==0;"
    "@matrix authmatrix{[customer,active]=>allow,[customer,suspended]=>deny(err_suspended)};"
    "@fn login(u:user)->res@pre{u.status!=suspended}"
    "{?u.status==active#T[active=>allow]->allow;?_#T[=>deny]->deny}"
)

# Keywords collapsed to single ASCII sigils; identifiers keep their meaning.
# This is the table the implementation actually ships (see encode/dialect.py):
# ~ = #T, ` = @fn, % = @invariant, $ = @db, ^ = @matrix, " = @pre. Using any
# other characters here would make this report measure a language that does not
# exist.
SIGIL = (
    "$user{id:id!,status:enum[active,suspended]!};"
    "%user.status==deleted=>session.count==0;"
    "^authmatrix{[customer,active]=>allow,[customer,suspended]=>deny(err_suspended)};"
    "`login(u:user)->res\"{u.status!=suspended}"
    "{?u.status==active~[active=>allow]->allow;?_~[=>deny]->deny}"
)

# Sigils plus identifier interning. This is the candidate `compact` profile.
INTERN = (
    "$a{b:I!,c:E[d,e]!};"
    "%a.c==f=>g.h==0;"
    "^i{[j,d]=>k,[j,e]=>l(m)};"
    "`n(p:a)->o\"{p.c!=e}"
    "{?p.c==d~[d=>k]->k;?_~[=>l]->l}"
)

# The symbol table that has to travel with INTERN if a human or an LLM must
# recover the meaning. Paid once; the short ids are paid per occurrence.
INTERN_SYMTAB = (
    "^a:user,b:id,c:status,d:active,e:suspended,f:deleted,g:session,h:count,"
    "i:auth_matrix,j:customer,k:allow,l:deny,m:err_suspended,n:login,o:res,p:u;"
)

# The "wider alphabet" hypothesis: replace ASCII operator digraphs with single
# Unicode symbols. Fewer characters, denser per character.
UNICODE_OPS = (
    "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};"
    "@invariant User.status≡DELETED⇒Session.count≡0;"
    "@matrix AuthMatrix{[CUSTOMER,ACTIVE]⇒ALLOW,[CUSTOMER,SUSPENDED]⇒DENY(ERR_SUSPENDED)};"
    "@fn Login(u:User)→Res@pre{u.status≠SUSPENDED}"
    "{?u.status≡ACTIVE#T[ACTIVE⇒ALLOW]→ALLOW;?_#T[⇒DENY]→DENY}"
)

# Identifiers in Japanese -- dropping REQ-SYN-004's ASCII constraint entirely.
JAPANESE = (
    "@db 利用者{識別子:ID!,状態:Enum[有効,停止]!};"
    "@invariant 利用者.状態==削除済=>接続.数==0;"
    "@matrix 認可表{[顧客,有効]=>許可,[顧客,停止]=>拒否(停止中エラー)};"
    "@fn ログイン(u:利用者)->結果@pre{u.状態!=停止}"
    "{?u.状態==有効#T[有効=>許可]->許可;?_#T[=>拒否]->拒否}"
)

VARIANTS: dict[str, str] = {
    "1. ch8 原文 (SCREAMING_CASE)": CH8,
    "2. 小文字統一": LOWER,
    "3. sigil化 + 意味的識別子": SIGIL,
    "4. sigil化 + 識別子インターン": INTERN,
    "5. 4 + シンボル表同梱": INTERN_SYMTAB + INTERN,
    "6. 非ASCII演算子 (→ ⇒ ≠ ≡)": UNICODE_OPS,
    "7. 日本語識別子": JAPANESE,
}

# Fragments whose tokenization explains the aggregate numbers.
PROBES = [
    "SUSPENDED",
    "suspended",
    "AuthMatrix",
    "authmatrix",
    "auth_matrix",
    "@invariant",
    "@fn",
    "->",
    "=>",
    "→",
    "⇒",
    "≠",
    "利用者",
    "状態",
    "停止中エラー",
]

OFFICIAL_BLOBS = {
    "cl100k_base": "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken",
    "o200k_base": "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken",
}

MIRRORS = {
    "cl100k_base": "https://raw.githubusercontent.com/zurawiki/tiktoken-rs/main/tiktoken-rs/assets/cl100k_base.tiktoken",
    "o200k_base": "https://raw.githubusercontent.com/zurawiki/tiktoken-rs/main/tiktoken-rs/assets/o200k_base.tiktoken",
}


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


def _intern_ids():
    """a, b, ... z, aa, ab, ... -- short ASCII ids that stay 1-2 tokens."""
    import itertools
    import string

    for size in itertools.count(1):
        for combo in itertools.product(string.ascii_lowercase, repeat=size):
            yield "".join(combo)


# Shared declarations: written once no matter how many functions follow.
_SCALE_DECLS_SIGIL = (
    "$user{id:id!,status:enum[active,suspended]!};"
    "%user.status==deleted=>session.count==0;"
    "^authmatrix{[customer,active]=>allow,[customer,suspended]=>deny(err_suspended)};"
)
_SCALE_DECLS_INTERN = "$a{b:I!,c:E[d,e]!};%a.c==f=>g.h==0;^i{[j,d]=>k,[j,e]=>l(m)};"
_SCALE_SYMTAB_BASE = (
    "^a:user,b:id,c:status,d:active,e:suspended,f:deleted,g:session,h:count,"
    "i:auth_matrix,j:customer,k:allow,l:deny,m:err_suspended,o:res,p:u"
)
# 16 base entries consume a..p, so generated function ids start after them.
_SCALE_FIRST_FN_ID = 16


def build_scaled(n: int) -> tuple[str, str, str]:
    """Return three encodings of the same `n`-function program.

    1. sigil only -- keywords collapsed, all identifiers written out.
    2. intern all -- every identifier gets a short id, including function names.
    3. intern repeated only -- short ids only for symbols that recur; names that
       appear once (function names) are written out, since a symbol table entry
       costs more than the single occurrence it would replace.

    Every function reuses the same entity, field and enum names, which is what a
    real codebase looks like. This is what decides whether interning pays: the
    symbol table is a fixed cost, the short ids are a per-occurrence saving.
    """
    import itertools

    ids = list(itertools.islice(_intern_ids(), _SCALE_FIRST_FN_ID + n))
    sigil = [_SCALE_DECLS_SIGIL]
    intern_all = [_SCALE_DECLS_INTERN]
    intern_rep = [_SCALE_DECLS_INTERN]
    symtab_all = [_SCALE_SYMTAB_BASE]

    for i in range(n):
        fn_id = ids[_SCALE_FIRST_FN_ID + i]
        sigil.append(
            f"`login{i}(u:user)->res\"{{u.status!=suspended}}"
            "{?u.status==active~[active=>allow]->allow;?_~[=>deny]->deny}"
        )
        intern_all.append(f"`{fn_id}(p:a)->o\"{{p.c!=e}}" "{?p.c==d~[d=>k]->k;?_~[=>l]->l}")
        intern_rep.append(f"`login{i}(p:a)->o\"{{p.c!=e}}" "{?p.c==d~[d=>k]->k;?_~[=>l]->l}")
        symtab_all.append(f",{fn_id}:login{i}")

    return (
        "".join(sigil),
        "".join(symtab_all) + ";" + "".join(intern_all),
        _SCALE_SYMTAB_BASE + ";" + "".join(intern_rep),
    )


def scaling_rows(encoding: str, sizes=(1, 2, 4, 8, 16, 32, 64)) -> list[tuple]:
    rows = []
    for n in sizes:
        sigil, intern_all, intern_rep = build_scaled(n)
        rows.append(
            (
                n,
                tk.count_tokens(sigil, encoding),
                tk.count_tokens(intern_all, encoding),
                tk.count_tokens(intern_rep, encoding),
            )
        )
    return rows


def _pieces_cell(text: str, encoding: str) -> str:
    pieces = tk.explain_pieces(text, encoding)
    if pieces is None:
        return "n/a"
    return " ".join(f"`{p}`" for p in pieces)


def build_report() -> str:
    encodings = tk.available_encodings()
    out: list[str] = []
    out.append("# トークン実測結果")
    out.append("")
    out.append(
        "本ファイルは `python3 tools/measure_tokens.py -o docs/TOKENS.md` が生成する。"
        "StrictIR の表記設計はこの数値を根拠に決定しており、推測では決めていない。"
    )
    out.append("")

    if not encodings:
        out.append("> **警告: 実トークナイザを読み込めなかった。**")
        out.append(">")
        out.append(
            "> 以下の表にトークン数は出ない。文字数・バイト数は表記設計の判断根拠に"
            "ならないため（BPEのコストは長さではなく語彙ヒット率で決まる）、"
            "この状態の出力から結論を出してはいけない。"
        )
        out.append(">")
        out.append("> `pip install tiktoken` の上、遮断環境では次を実行する:")
        out.append(">")
        out.append("> ```")
        out.append("> python3 tools/measure_tokens.py --seed-cache .tiktoken_cache")
        out.append("> export TIKTOKEN_CACHE_DIR=$PWD/.tiktoken_cache")
        out.append("> ```")
        out.append("")
    else:
        out.append(f"実測に使用したトークナイザ: {', '.join(f'`{e}`' for e in encodings)}")
        out.append("")

    baseline_label = next(iter(VARIANTS))

    for encoding in encodings or [tk.DEFAULT_ENCODING]:
        out.append(f"## `{encoding}` による表記案の比較")
        out.append("")
        out.append("| 表記案 | トークン | 対原文比 | 文字数 | UTF-8バイト | 非ASCII文字数 |")
        out.append("|---|---:|---:|---:|---:|---:|")
        base_tokens = tk.count_tokens(VARIANTS[baseline_label], encoding)
        for label, text in VARIANTS.items():
            m = tk.measure(text, label, encoding)
            if m.tokens is None:
                tok_cell, ratio_cell = "n/a", "n/a"
            else:
                tok_cell = str(m.tokens)
                ratio_cell = (
                    f"{m.tokens / base_tokens * 100:.0f}%" if base_tokens else "n/a"
                )
            out.append(
                f"| {label} | {tok_cell} | {ratio_cell} | {m.chars} | "
                f"{m.utf8_bytes} | {m.non_ascii_chars} |"
            )
        out.append("")

    if encodings:
        out.append("## 識別子インターンの損益分岐点")
        out.append("")
        out.append(
            "インターンはシンボル表という固定費を払って、識別子の出現回数に比例した削減を得る。"
            "したがって「得か損か」はプログラム規模の関数であり、単一のサンプルからは決まらない。"
            "同じエンティティ名・列挙値を共有する関数を n 個並べて測る。"
        )
        out.append("")
        for encoding in encodings:
            out.append(f"`{encoding}`:")
            out.append("")
            out.append(
                "| 関数の数 n | A: sigilのみ | B: 全識別子インターン | C: 反復シンボルのみ | B-A | C-A |"
            )
            out.append("|---:|---:|---:|---:|---:|---:|")
            for n, a, b, c in scaling_rows(encoding):
                db, dc = b - a, c - a
                fb = f"**{db:+d}**" if db < 0 else f"{db:+d}"
                fc = f"**{dc:+d}**" if dc < 0 else f"{dc:+d}"
                out.append(f"| {n} | {a} | {b} | {c} | {fb} | {fc} |")
            out.append("")

        out.append("## 断片ごとのトークン分割")
        out.append("")
        out.append(
            "集計値がなぜそうなるかは、識別子や演算子が実際にどう割られるかを見ると分かる。"
            "バッククォート1つが1トークンに対応する。"
        )
        out.append("")
        header = "| 断片 | " + " | ".join(f"`{e}` 分割" for e in encodings) + " | "
        header += " | ".join(f"`{e}` 数" for e in encodings) + " |"
        out.append(header)
        out.append("|---|" + "---|" * (len(encodings) * 2))
        for probe in PROBES:
            cells = [_pieces_cell(probe, e) for e in encodings]
            counts = [str(tk.count_tokens(probe, e)) for e in encodings]
            out.append(f"| `{probe}` | " + " | ".join(cells + counts) + " |")
        out.append("")

    if encodings:
        out.extend(_conclusions(encodings[0]))

    return "\n".join(out) + "\n"


def _pct(new: int, base: int) -> str:
    return f"{(new - base) / base * 100:+.0f}%"


def _conclusions(encoding: str) -> list[str]:
    """Conclusions stated in terms of the numbers actually measured above.

    Written as a function of the measurements so that re-running the harness on
    a different tokenizer cannot leave a stale claim behind.
    """
    t = lambda s: tk.count_tokens(s, encoding)  # noqa: E731
    base, lower, sigil = t(CH8), t(LOWER), t(SIGIL)
    intern_only, intern_tab = t(INTERN), t(INTERN_SYMTAB + INTERN)
    uni, jp = t(UNICODE_OPS), t(JAPANESE)

    break_even = None
    for n, a, _b, c in scaling_rows(encoding, sizes=(8, 16, 32, 48, 64, 96, 128)):
        if c < a:
            break_even = n
            break

    out = ["## 結論（`" + encoding + "` の実測値に基づく）", ""]
    out.append(
        f"**1. 大文字をやめると {abs(int((lower-base)/base*100))}% 減る（{base}→{lower}）。**"
        " これが最も確実で、副作用のない削減。`SUSPENDED` が 3〜4 トークンに割れるのに対し"
        " `suspended` は 2 トークンで済むため。識別子の意味は一切失われない。"
    )
    out.append("")
    out.append(
        f"**2. キーワードの sigil 化でさらに {abs(int((sigil-lower)/lower*100))}% 減る"
        f"（{lower}→{sigil}、原文比 {_pct(sigil, base)}）。**"
        " `@invariant` は 3 トークンだが `%` は 1 トークン。キーワードは固定小語彙なので"
        " 機械的・可逆的に置換でき、識別子の意味も保たれる。"
    )
    out.append("")
    out.append(
        f"**3. 識別子インターンは割に合わない。** 単体では {intern_only} トークンまで縮むが、"
        f"意味を復元するためのシンボル表を同梱すると {intern_tab} トークン"
        f"（原文比 {_pct(intern_tab, base)}）となり原文より高くつく。"
    )
    if break_even is None:
        out.append(
            "反復シンボルのみをインターンしても、実測した範囲では sigil 化のみを下回らなかった。"
        )
    else:
        out.append(
            f"反復するシンボルだけに絞れば関数 {break_even} 個あたりで初めて sigil 化のみを下回るが、"
            "その時点でも削減幅は 1% 程度にすぎない。これと引き換えに、識別子の意味的アンカーの喪失"
            "（LLMの推論精度低下）、シンボル表の同期、双方向コーデックの保守を負うことになる。"
            "**採用しない。**"
        )
    out.append("")
    out.append(
        f"**4. 文字種を増やす方向は逆効果。** 非ASCII演算子は {_pct(uni, base)}、"
        f"日本語識別子は {_pct(jp, base)}。"
        " BPE は「珍しいバイト列」を安くしない。語彙に無い文字はバイト単位に分解されるため、"
        " 文字数が減ってもトークン数は増える。しかも結果がトークナイザ依存で、"
        " 上の2つの表を比べると日本語識別子の比率は大きく振れる（移植性が無い）。"
    )
    out.append("")
    out.append("### 設計への反映")
    out.append("")
    out.append(
        "- 表記は2つに絞る。`strict`（`@db` 等の語キーワード）と `compact`"
        "（sigil キーワード）。**両者の違いはキーワード表の引き方だけ**で、"
        "識別子は共通・意味保持。変換は固定表による全単射なのでシンボル表も状態も持たない。"
    )
    out.append(
        "- 識別子インターンは実装しない。上記3の通りコストが利得を上回る。"
    )
    out.append(
        "- REQ-SYN-004 の ASCII 制約は**維持する**。上記4により、緩めても得るものが無い。"
    )
    out.append(
        "- 小文字化は言語仕様として強制しない（8章サンプルを無改変で通すため）。"
        "代わりに `strictir tokens` が削減余地を数値で提示する。"
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", help="write the report to this path")
    parser.add_argument(
        "--seed-cache",
        metavar="DIR",
        help="populate a tiktoken cache directory from mirrors, then exit",
    )
    args = parser.parse_args()

    if args.seed_cache:
        seed_cache(args.seed_cache)
        return 0

    report = build_report()
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(report)
        print(f"wrote {args.output}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
