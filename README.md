# StrictIR

**AI にロジックを書かせると、条件の組合せをときどき1つ書き漏らす。
それを機械的に防ぐための言語。**

ログインの可否、料金の区分、配送できるかどうか、状態遷移を許すかどうか——
**条件が揃うと結論が決まる**種類の処理を、`if` の連なりではなく**1枚の表**
として書く。コンパイラが条件の全組合せを数え上げ、**決めていない組合せが
1つでも残っていれば通さない**。

書いた表はそのまま実行できる。実装を生成しないので、実装と仕様がずれることが
起きない。

## 何が変わるか

「停止中のユーザーは拒否、それ以外は許可」を Python で書くと、こうなる。

```python
def login(status: str) -> str:
    if status == "SUSPENDED":
        return "DENY(ERR_SUSPENDED)"
    return "ALLOW"
```

半年後、`status` に `DELETED` が増えたとする。**この関数は何も言わずに
`DELETED` を許可し続ける。** テストも、その組合せを書いていなければ通る。
気づくのは事故が起きたときである。

同じ判定を StrictIR で書くと、こう。

```
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}
```

`Enum` に `DELETED` を足すと、**その場で落ちる**。

```
$ strictir check policy.sir
error:50: MATRIX_INCOMPLETE: 1 combination(s) of axis values are not covered by any row, starting with [DELETED].
  fix: Add a row covering each combination in 'missing_patterns'.
```

`[DELETED]=>...` を書くまで通らない。**これがこの言語の存在理由である。**
残りは全部その周辺の話にすぎない。

条件が2つ以上になると `*`（その列はどれでもよい）で畳める。9通りの判定が
6行で書けて、しかも9通り全部が決まっていることは保証される。

```
$ strictir expand examples/login.sir
Login:
u.role  u.status   Res
------  ---------  -------------------
GUEST   ACTIVE     ALLOW
GUEST   SUSPENDED  DENY(ERR_SUSPENDED)
GUEST   DELETED    DENY(ERR_DELETED)
STAFF   ACTIVE     ALLOW
STAFF   SUSPENDED  DENY(ERR_SUSPENDED)
STAFF   DELETED    DENY(ERR_DELETED)
ADMIN   ACTIVE     ALLOW
ADMIN   SUSPENDED  ALLOW
ADMIN   DELETED    ALLOW
```

## 向いているもの・向いていないもの

| | |
|---|---|
| **向いている** | 条件の組合せで結論が決まる判定。権限、料金区分、配送可否、状態遷移の許可、フィーチャーフラグの分岐 |
| **向いていない** | ループ、計算、IO、状態の更新。**言語に無い**。組合せを数え上げられなくなるので、今後も入れない |

つまりアプリ全体を書く言語ではない。**判定だけを切り出して置く場所**である。
残りは今まで通り Python や TypeScript で書き、そこから表を呼ぶ。

---

## セットアップ

必要なのは **Rust 1.75 以上**（[rustup](https://rustup.rs/)）だけ。
実行時の依存は libc のみで、ランタイムのインストールは要らない。

```bash
git clone https://github.com/takemotomizuki/StrictIR
cd StrictIR
cargo install --path crates/strictir-cli     # strictir が PATH に入る
```

`cargo install` を使いたくなければ `cargo build --release` でもよい
（`target/release/strictir` にできる。単一バイナリなのでコピーするだけで動く）。

動くことを確かめる。

```bash
strictir --help
strictir check examples/login.sir
# => OK: examples/login.sir accepted (1 table(s))

strictir eval examples/login.sir Login u.role=GUEST u.status=SUSPENDED
# => DENY(ERR_SUSPENDED)
```

自分のプロジェクトから使う方法は3通りある。

| 使い方 | 手順 |
|---|---|
| **CLI だけ**<br>（CI で `.sir` を検査する） | 上のインストールだけ。`strictir check policy.sir` を CI に足す。棄却は終了コード1 |
| **Python から呼ぶ** | `cargo build --release -p strictir-ffi` → `target/release/libstrictir.so` を ctypes で読む。動く例は [`examples/embed/python/embed.py`](examples/embed/python/embed.py)（そのまま実行できる） |
| **Node / ブラウザから呼ぶ** | `rustup target add wasm32-unknown-unknown` → `cargo build --release -p strictir-wasm --target wasm32-unknown-unknown` → 90KB の `.wasm` ができる。動く例は [`examples/embed/node/embed.mjs`](examples/embed/node/embed.mjs)。npm 依存もネイティブモジュールも要らない |

```python
# examples/embed/python/embed.py より
login = Policy(lib, open("examples/login.sir").read())
login.decide("Login", **{"u.role": "ADMIN", "u.status": "SUSPENDED"})   # => "ALLOW"
```

C ABI の関数一覧と所有権の規約は [GUIDE §7](docs/GUIDE.md#7-埋め込む) にある。

## 誰が何を書くか

表は AI が書く。**制約は人間が書く。**

```
@must Login{u.status!=ACTIVE&&u.role!=ADMIN=>DENY};   ← 人間（1行）
@fn Login(u:User)->Res@table(u.role,u.status){...}    ← AI（何行でも）
```

これが要る理由は、検査だけでは足りないところがあるからである。列挙型に
`DELETED` が増えると `MATRIX_INCOMPLETE` が鳴り、AI が行を足す。**その行に
AI が `ALLOW` と書いても、検査は通る。** 検査器は穴の場所を指すが、
埋め方については何も言わない——照合する相手が AI の書いた表しか無いため。

`@must` は照合する相手を人間側に作る。「ACTIVE でない利用者を管理者以外に
許可しない」と1行書いておけば、AI がどう埋めても全組合せについて検証され、
反すればその組合せを名指しで落ちる。64通りの表でも人間が書くのは1行でよい。

**AI は `@must` を書き換えて通してはならない**（参照文書にもそう書いてある）。
直すのは表の側である。詳しくは [GUIDE §5](docs/GUIDE.md#5-人間が書く側-must)。

## AI に書かせる

この言語は AI に書かせる前提で作ってある。手順は4つ。

**1. 参照文書をプロンプトに入れる。** 421トークンで、これだけで書けるように
してある（言語仕様全体を読ませる必要はない）。

```bash
strictir reference          # docs/AI_REFERENCE.md と同じ内容
```

**2. 表を書かせる。** 「この判定を StrictIR の表で書いて」と頼む。

**3. 検査する。**

```bash
strictir check policy.sir --json
```

**4. 落ちたら、返ってきた JSON をそのままモデルに返す。**

```json
{"status":"COMPILE_ERROR","error_code":"MATRIX_INCOMPLETE","target_symbol":"Login",
 "details":{"missing_patterns":["[DELETED]"],"axes":["u.status"]},
 "fix":"Add a row covering each combination in 'missing_patterns'."}
```

何が足りないか（`missing_patterns`）と何をすればよいか（`fix`）が入っているので、
参照文書を送り直さなくても直せる。人間が間に入って翻訳する必要もない。

## 検査で落ちるもの

- **決めていない組合せがある。** 列挙型に値を1つ足したら、その値を扱う行を
  書くまで通らない。上で見たもの。
- **既定値（`[*,*]` の総取り）を置くこと。** 1行で全部を覆えてしまうと、
  上の検査が二度と鳴らなくなる。前提と代わりの書き方は
  [GUIDE §4](docs/GUIDE.md#4-総取り--を禁じている理由)。
- **行の順序で意味が変わる書き方。** 最も具体的な行が勝つので並べ替えは無害。
  代わりに、決着の付かない重なりがエラーになる。
- **宣言していないフィールド名・列挙値。** 綴り誤りは「決して一致しない行」に
  なるので通さない。

ついでに、AI に書かせるコストも下がる。同じ判定を書くのに、8×8 の規模で
Python + テストの **0.15 倍**のトークンで済む（実測。`docs/TOKENS.md`）。
ただしそれは副産物で、目的は上の4つである。

## 次に読むもの

| | |
|---|---|
| [`docs/GUIDE.md`](docs/GUIDE.md) | 使い方と、そう作った理由。**人間向け。まずここ** |
| [`docs/CASES.md`](docs/CASES.md) | 何を通し何を落とすかの全ケース。**要求であり、テストそのもの** |
| [`docs/SPEC.md`](docs/SPEC.md) | 文法・検査規則・診断コード一覧 |
| [`docs/AI_REFERENCE.md`](docs/AI_REFERENCE.md) | AI に渡す421トークン（`strictir reference` の出力） |
| [`docs/TOKENS.md`](docs/TOKENS.md) | トークン実測値。設計判断の根拠（生成物） |
| [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) | 受領した要求。実装はこれに合わせる |

## 開発

```bash
cargo test --workspace
cargo clippy --all-targets -- -D warnings
cargo fmt --all -- --check
python3 tools/measure_tokens.py --check-budget    # 参照文書は450トークン以下
bash tools/mutants.sh                             # テストが本当に噛むか
```

構成は `crates/`（core・cli・ffi・wasm）と `docs/`・`examples/`・
`tools/measure_tokens.py`（トークン実測。開発道具であり製品ではない）。
リポジトリで作業するときの決まりは [CLAUDE.md](CLAUDE.md) に書いてある。

`.sir` は**末尾改行なしで保存する**。`printf '%s'` で書き、`echo` は使わない
（`.gitattributes` が `*.sir -text` を指定している）。
