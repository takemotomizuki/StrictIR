# StrictIR

判定表の言語である。1つの判定を1回だけ書き、実装は生成せず、書いた表を
そのまま解釈する。検査器が「全組合せが決まっていること」を保証する。

```
@db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW}
```

これが `examples/login.sir` の全内容である。1行・コメント無し・ASCII のみ。

## 何のためにあるか

**AI のトークンを抑えつつ安全に開発する**ための言語である。この2つは普通は
両立しない。安全にすると書く量が増え、書く量を減らすと保証が消える。

StrictIR はその衝突を、**同じ判定を二度書かせない**ことで解く。普通の
コードベースでは、判定は実装に一度書かれ、テストにもう一度書かれる。
StrictIR では表が判定そのものであり、網羅性は検査器が構文木から証明するので、
実装もテストも成果物として存在しない。

数字は `docs/TOKENS.md` にあり、すべて `tools/measure_tokens.py` が
実トークナイザで再生成する（`o200k_base` / `cl100k_base`）。

| 軸 | 疎な表 | Python+テスト | 比 |
|---|---:|---:|---|
| 2×2 | 73 | 215 | 0.34x |
| 4×4 | 97 | 385 | 0.25x |
| 8×8 | 148 | 1013 | **0.15x** |

## 使い方

```bash
cargo build --release          # 依存ゼロ、単一バイナリ

strictir check     examples/login.sir            # 検査（終了コードで判定）
strictir check     examples/login.sir --json     # 自己修正用 JSON
strictir eval      examples/login.sir Login u.role=ADMIN u.status=SUSPENDED
strictir expand    examples/order.sir            # 全組合せに展開して見る
strictir fmt       examples/login.sir            # 正準形（書き戻さない）
strictir reference                               # AI に渡す参照文書
```

終了コードは 0 = 受理、1 = 棄却、2 = 使い方の誤り。

## 何を保証するか

検査は構文木の性質であり、軸のドメインの直積を総当たりする。

| 検査 | 判定 |
|---|---|
| 改行・コメント・非ASCII の混入 | **ERROR**（字句解析より前に拒否） |
| 決まっていない組合せ | **ERROR** `MATRIX_INCOMPLETE`（`missing_patterns` 付き） |
| 総取り `[*,*]` | **ERROR** `CATCH_ALL_NOT_ALLOWED` |
| 同具体度の行が食い違う | **ERROR** `AMBIGUOUS_TABLE_ROW` |
| 決して適用されない行 | WARNING `WARN_DEAD_ROW` |
| 未宣言のフィールド・列挙値・型 | **ERROR** |

**解決は最具体勝ちで、行の順序は意味を持たない。** 先勝ちだと
`[ADMIN,*]=>ALLOW` と `[*,SUSPENDED]=>DENY` を並べ替えるだけで
(ADMIN, SUSPENDED) の答えが変わる。同じ表が2つの意味を持つ記法は、
AI に書かせるにも人間が読むにも成立しない。

**総取りを禁じているのは意図的である。** 既定値を1つ置けば表は短くなるが、
「SUSPENDED を考えたか」を誰も問われなくなる。その規則の価格は測ってあり、
Python 比では誤差の範囲である（`docs/TOKENS.md`）。

失敗は要件 §6.1 の JSON で返る。主エラーはトップレベルにあり、各コードは
`fix` を持つ。コード名だけでは何を変えればよいか分からないため。

```json
{"status":"COMPILE_ERROR","error_code":"MATRIX_INCOMPLETE","target_symbol":"Login",
 "details":{"missing_patterns":["[DELETED]"]},"fix":"Add a row covering each combination in 'missing_patterns'."}
```

## 埋め込む

CLI からしか使えないなら、それは言語ではなく CLI である。同じ判定を
ホスト側の言語から呼べる。

```python
# examples/embed/python/embed.py — ctypes で C ABI を叩く
login = Policy(lib, open("examples/login.sir").read())
login.decide("Login", **{"u.role": "ADMIN", "u.status": "SUSPENDED"})  # => "ALLOW"
```

```js
// examples/embed/node/embed.mjs — WASM。npm 依存もネイティブモジュールも無し
const login = sir.policy(await readFile("examples/login.sir", "utf8"));
sir.decide(login, "Login", { "u.role": "GUEST", "u.status": "SUSPENDED" });
// => "DENY(ERR_SUSPENDED)"
```

**ホストは軸の値ではなくフィールドの値を渡す。** `o.total>o.limit` の比較は
ランタイムが行う。ホスト側で再実装すれば、そこが仕様と食い違う場所になる。

拒否は同じ §6.1 JSON で返るので、書いた AI にそのまま返せる。

| 成果物 | 大きさ | 用途 |
|---|---:|---|
| `target/release/strictir` | 395 KB | 単一バイナリ。libc 以外の依存無し |
| `libstrictir.so` (`strictir-ffi`) | 417 KB | C ABI。Python・Node・Go・Ruby から |
| `strictir_wasm.wasm` | 90 KB | ブラウザ・エッジ・Node |

C ABI は `crates/strictir-ffi/include/strictir.h` の5関数だけで、所有権の規約は
そこに書いてある。境界では unwind を捕まえる（panic がホストへ抜けるのは
未定義動作であり、呼び出し元を落とす判定エンジンは埋め込めない）。

## 言語の表面積は予算である

AI は StrictIR を書くために参照文書を文脈へ入れる必要がある。Python には
それが要らない。**その文書は全利用者が払う固定費**であり、大きくすると
「この言語を使う価値が出るまでに何件の規則が要るか」が全員分上がる。

参照文書は **350トークン以下**に保つ。超過は `--check-budget` が CI で落とす。
機能追加は、この予算を誰かの代わりに使う行為である。

```bash
python3 tools/measure_tokens.py --check-budget
```

## 構成

```
crates/strictir-core/   字句・構文・検査・評価・診断・参照文書。依存ゼロ
crates/strictir-cli/    単一バイナリ `strictir`
crates/strictir-ffi/    C ABI（cdylib）と include/strictir.h
crates/strictir-wasm/   wasm32-unknown-unknown 向け。wasm-bindgen 不使用
docs/REQUIREMENTS.md    受領した要求（正。実装をこちらに合わせる）
docs/SPEC.md            文法と検査の仕様
docs/AI_REFERENCE.md    AI が読む参照文書（`strictir reference` の出力）
docs/TOKENS.md          実測結果（生成物）
examples/               受理される例と、診断コード1つずつを踏む例
examples/embed/         Python（ctypes）と Node（WASM）からの呼び出し
tools/measure_tokens.py トークン実測。開発道具であり製品ではない
```

## 開発

```bash
cargo test --workspace
cargo clippy --all-targets -- -D warnings
cargo fmt --all -- --check
```

トークン実測にはネットワークが要る。遮断された環境では語彙を先に用意する：

```bash
python3 tools/measure_tokens.py --seed-cache .tiktoken_cache
export TIKTOKEN_CACHE_DIR=$PWD/.tiktoken_cache
python3 tools/measure_tokens.py -o docs/TOKENS.md
```

`.sir` は**末尾改行なし**で保存する（REQ-SYN-001）。`printf '%s'` で書き、
`echo` は使わない。`.gitattributes` が `*.sir -text` を指定している。
