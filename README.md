# StrictIR

AI 専用中間言語と、その検証コンパイラ・動的ビジュアライザ・トランスパイラ。

人間向けの可読性（改行・コメント・自然言語）をソースから完全に排除して
**1行の高密度記号ストリーム**として扱い、コンパイラ層の静的検証で
「仕様漏れ」「テスト未実装」「前提条件の矛盾」を落とす。

```
@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};@invariant User.status==DELETED=>Session.count==0;@matrix AuthMatrix{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY(ERR_SUSPENDED)};@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}
```

これがソースの最終形態であり、人間向けの文書は**リポジトリに保存せず**、
この構文木から都度レンダリングする。

## 使い方

```bash
pip install -e .

strictir check     examples/auth.sir                 # 検証のみ（終了コードで判定）
strictir build     examples/auth.sir --json          # 自己修正用 JSON レスポンス
strictir build     examples/auth.sir --emit compact  # 伝送用の圧縮表記
strictir view      examples/auth.sir                 # 日本語の要件定義書を動的生成
strictir diagram   examples/full.sir --kind state    # Mermaid 状態遷移図
strictir fmt       examples/auth.sir                 # 整形表示（書き戻さない）
strictir transpile examples/auth.sir --target rust -o out/
strictir tokens    examples/auth.sir                 # 表記ごとのトークン数を実測
strictir codes                                       # 診断コード一覧
```

依存は標準ライブラリのみ。`strictir tokens` の実トークン数のみ `tiktoken` を
任意依存として使う（無い場合は数値を出さず、その旨を告げる）。

終了コードは 0 = 合格、1 = 検証で棄却、2 = 使い方の誤り。

## 何を保証するか

コンパイラは構文チェッカではなくゲートキーパーとして動く。

| 検査 | 判定 | 要求 |
|---|---|---|
| 改行・コメント・非ASCII の混入 | **ERROR** | REQ-SYN-001/002/004 |
| マトリクスの未網羅パターン | **ERROR** | REQ-VAL-002 |
| 分岐数 > `#T` テスト数 | **ERROR** | REQ-VAL-003 |
| 不変条件を破るデータ操作 | **ERROR** | REQ-VAL-004 |
| 事前条件を満たさない呼び出し | **ERROR** | REQ-VAL-005 |
| TTL・タイムアウト未指定 | WARNING → 既定値を自動注入 | REQ-VAL-101 |
| フォールバック未指定 | WARNING → 標準ハンドラを自動注入 | REQ-VAL-102 |
| 辞書に未登録のキー | WARNING → 英語キーのまま描画 | REQ-VAL-103 |

エラー時は AI が最小トークンで自己修正できる形の JSON を返す。
主エラーはトップレベルに展開されるため、配列を辿らずに読める。

```json
{
  "status": "COMPILE_ERROR",
  "error_code": "MATRIX_INCOMPLETE",
  "target_symbol": "AuthMatrix",
  "details": {
    "missing_patterns": ["[CUSTOMER, SUSPENDED]"],
    "message": "The state pattern [CUSTOMER, SUSPENDED] is defined in @matrix but missing in function conditional branch."
  }
}
```

自動注入された既定値は `strictir build --emit strict` の出力に必ず現れる。
どこにも現れない既定値は、バグと区別できないため。

## 設計上の判断は実測に基づく

「トークン効率を上げる」方向の判断は推測ではなく、実トークナイザ
（`o200k_base` / `cl100k_base`）での計測で決めている。手順と全数値は
[`docs/TOKENS.md`](docs/TOKENS.md)、再実行は `python3 tools/measure_tokens.py`。

主な結果：

- **大文字をやめると 103→91 トークン（−12%）。** `SUSPENDED` は 3〜4 トークンに割れるが
  `suspended` は 2 トークンで済む。
- **キーワードの sigil 化で 91→81（原文比 −21%）。** `@invariant` は 3 トークン、`%` は 1。
- **識別子インターンは割に合わない。** 単体では縮むが、意味を復元する
  シンボル表を同梱すると原文より高くつく。不採用。
- **文字種を増やす方向は逆効果。** 非ASCII 演算子で +7〜18%、日本語識別子で
  +23〜60%。BPE は珍しいバイト列を安くせず、語彙にない文字はバイトに分解される。
  しかも比率がトークナイザ依存で移植性がない。

最後の点が、識別子を ASCII に限る REQ-SYN-004 の実質的な根拠になっている。
人間向けの名前は辞書層（`dict/dict.ja.json`）が提供するので、識別子に埋め込む
必要がない。

## 構成

```
src/strictir/
  lexer.py parser.py ast.py     字句・構文・構文木
  logic.py                      含意判定（REQ-VAL-004/005 の共通基盤）
  validator.py autofix.py       検証ゲートと自動補完
  diagnostics.py                診断コードと ch.6 レスポンス
  encode/                       strict / compact / pretty
  view/                         辞書・要件定義書・Mermaid
  transpile/                    Python / TypeScript / Rust
  compiler.py cli.py            パイプラインと CLI
docs/     REQUIREMENTS.md（要求の正） SPEC.md ENCODINGS.md TOKENS.md
examples/ 8章サンプルと、診断コード1つずつを踏む例
tools/    トークナイザ実測ハーネス
```

詳細は [`docs/SPEC.md`](docs/SPEC.md)（文法と検証仕様）と
[`docs/ENCODINGS.md`](docs/ENCODINGS.md)（表記層）を参照。

## 開発

```bash
pip install -e ".[test]"
python3 -m pytest
```

TypeScript と Rust のテストは、生成コードを実際に `tsc --strict` と `rustc` で
コンパイルし、生成されたテストを走らせる。文字列の一致だけを見ても、括弧の
過不足や列挙参照の誤りは通ってしまうため。ツールチェーンが無い環境では
自動的にスキップする。

`strictir tokens` に実数値を出させたい場合、ネットワークが遮断された環境では
tiktoken の語彙をキャッシュに用意する：

```bash
python3 tools/measure_tokens.py --seed-cache .tiktoken_cache
export TIKTOKEN_CACHE_DIR=$PWD/.tiktoken_cache
```

`.sir` ファイルは末尾改行なしで保存する必要がある（REQ-SYN-001）。
`.gitattributes` が `*.sir -text` を指定して Git の改行変換を封じている。
