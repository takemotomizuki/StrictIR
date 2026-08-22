# StrictIR

条件と結論の表を書くと、そのまま動く言語。実装もテストも書かない。
**書き忘れた場合があると、コンパイラが落として教える。**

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

この9通りを決めているファイルの中身は、これで全部である。
`*` は「その列はどれでもよい」という意味で、9通りが6行に畳まれている。

```
@db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW}
```

AI に書かせて安全に開発するための言語である。読みやすさは人間の側の道具
（上の `expand` のような表示）に寄せ、ソースは1行・コメント無し・ASCII のみに
固定してある。

## 使い始める

```bash
cargo build --release            # 依存ゼロ、単一バイナリ

strictir check  examples/login.sir                       # 検査
strictir eval   examples/login.sir Login u.role=GUEST u.status=SUSPENDED
                                                         # => DENY(ERR_SUSPENDED)
strictir expand examples/login.sir                       # 全組合せを見る
```

終了コードは 0 = 受理、1 = 棄却、2 = 使い方の誤り。

**5分の手触りは [`docs/GUIDE.md`](docs/GUIDE.md) にある**（表を書く → 落ちる →
直す → 動く）。

## 落としてくれるもの

- **決めていない組合せがある。** 列挙型に値を1つ足すと、その値を扱う行を
  書くまで通らない。これがこの言語の中心にある保証である。
- **既定値（総取り `[*,*]`）を置くこと。** 1行で全部を覆えてしまうと、上の
  検査が二度と鳴らなくなる。禁止の前提と代わりの書き方は
  [GUIDE §4](docs/GUIDE.md#4-総取り--を禁じている理由)。
- **行の順序で意味が変わる書き方。** 最も具体的な行が勝つので並べ替えは
  無害で、代わりに決着の付かない衝突がエラーになる。
- **宣言していないフィールド名・列挙値。** 綴り誤りは「決して一致しない行」
  になるので、通さない。

落ちたときは、直し方を含む JSON が返る。書いた AI にそのまま渡せる。

```json
{"status":"COMPILE_ERROR","error_code":"MATRIX_INCOMPLETE","target_symbol":"Login",
 "details":{"missing_patterns":["[DELETED]"]},"fix":"Add a row covering each combination in 'missing_patterns'."}
```

## 文書

| | |
|---|---|
| [`docs/GUIDE.md`](docs/GUIDE.md) | 使い方と、そう作った理由。人間向け。まずここ |
| [`docs/SPEC.md`](docs/SPEC.md) | 文法・検査規則・診断コード一覧 |
| [`docs/AI_REFERENCE.md`](docs/AI_REFERENCE.md) | AI に渡す333トークン（`strictir reference` の出力） |
| [`docs/TOKENS.md`](docs/TOKENS.md) | トークン実測値。設計判断の根拠（生成物） |
| [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) | 受領した要求。実装はこれに合わせる |

ホストへの埋め込み（C ABI / WASM）は [GUIDE §6](docs/GUIDE.md#6-埋め込む)、
`examples/embed/` に Python と Node の動く例がある。

## 開発

```bash
cargo test --workspace
cargo clippy --all-targets -- -D warnings
cargo fmt --all -- --check
python3 tools/measure_tokens.py --check-budget    # 参照文書は350トークン以下
```

構成は `crates/`（core・cli・ffi・wasm）と `docs/`・`examples/`・
`tools/measure_tokens.py`（トークン実測。開発道具であり製品ではない）。
詳しくは [CLAUDE.md](CLAUDE.md)。

`.sir` は**末尾改行なし**で保存する。`printf '%s'` で書き、`echo` は使わない
（`.gitattributes` が `*.sir -text` を指定している）。
