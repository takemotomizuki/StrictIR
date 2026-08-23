# StrictIR ガイド

使い方と、そう作った理由。上から順に読める。
言語を*書く*だけなら `docs/AI_REFERENCE.md`（421トークン）で足りる。

---

## 1. 5分触る

インストールは README の[セットアップ](../README.md#セットアップ)を済ませて
おくこと（`cargo install --path crates/strictir-cli` の1行）。

ログインの可否を決める表を書く。`.sir` は**1行**で、**末尾に改行を置かない**
（`echo` ではなく `printf '%s'` を使う）。

```bash
printf '%s' '@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}' > policy.sir
strictir check policy.sir
```

落ちる。

```
error:50: MATRIX_INCOMPLETE: 1 combination(s) of axis values are not covered by any row, starting with [DELETED].
  fix: Add a row covering each combination in 'missing_patterns'.
```

`status` は3つの値を取ると宣言したのに、決めたのは2つ分だけである。
`DELETED` のときどうするかを誰も書いていない。**これがこの言語の全部**で、
残りはその周辺である。行を足す。

```bash
printf '%s' '@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED),[DELETED]=>DENY(ERR_DELETED)}' > policy.sir
strictir check policy.sir
```

```
OK: policy.sir accepted (1 table(s))
```

通ったので、実行できる。

```bash
strictir eval policy.sir Login u.status=DELETED
# => DENY(ERR_DELETED)
```

実装は書いていない。テストも書いていない。**表がそのまま動いている。**

---

## 2. 用語

`strictir expand` は表を全組合せに展開して見せる。用語はこの絵で説明する。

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

| 用語 | 意味 |
|---|---|
| **軸** | 判定が見るもの。上の `u.role` と `u.status`。`@table(...)` に並べる |
| **ドメイン** | その軸が取りうる値の全部。`@db` の `Enum[...]` 宣言から決まる |
| **組合せ** | 各軸から1つずつ値を取ったもの。上の表の1行（9通り） |
| **行** | ソースに書く規則。`[ADMIN,*]=>ALLOW` |
| **セル** | 行の中の1マス。軸の値そのものか、`*` |
| **`*`** | その軸の**どの値でもよい**。ワイルドカード |
| **具体度** | 行のうち `*` でないセルの数。`[ADMIN,SUSPENDED]` は2、`[ADMIN,*]` は1 |

上の9行を出したソースは、たった6行の規則である。

```
[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,
[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW
```

軸が増えても書く量は**軸の値の数の和**に比例する。組合せの数（積）ではない。
これが `*` を置いている理由である。

---

## 3. 行の順序は意味を持たない

複数の行が同じ組合せに一致したとき、**具体度が最大の行が勝つ**。
(ADMIN, SUSPENDED) は `[ADMIN,*]`（具体度1）と `[*,SUSPENDED]`（具体度1）と
`[ADMIN,SUSPENDED]`（具体度2）に一致し、最後が勝つ。

先勝ちにしなかったのは、それが**並べ替えで意味が変わる**からである。

```
{[ADMIN,*]=>ALLOW, [*,SUSPENDED]=>DENY}   先勝ちなら (ADMIN,SUSPENDED) は ALLOW
{[*,SUSPENDED]=>DENY, [ADMIN,*]=>ALLOW}   先勝ちなら (ADMIN,SUSPENDED) は DENY
```

同じ規則の集合が、並び順だけで2つの意味を持つ。整形ツールが行を並べ替えた、
AI が生成し直したときに順番が変わった——それだけで権限判定が反転する記法は、
人にも AI にも渡せない。

最具体勝ちなら順序は無意味になり、代わりに**衝突が検出できる**ようになる。
この2行を含む表（`examples/err_ambiguous.sir`）は、具体度が並んで決着が
付かないので落ちる。

```
$ strictir check examples/err_ambiguous.sir
error:66: AMBIGUOUS_TABLE_ROW: [ADMIN, SUSPENDED] is matched by equally specific rows giving ALLOW and DENY(ERR_SUSPENDED). Add an explicit row for it.
  fix: Add an explicit row for the overlapping combination.
```

直し方は「どちらが勝つか」を明示的に書くこと——`[ADMIN,SUSPENDED]=>ALLOW`。
`examples/login.sir` にこの行があるのはそのためである。

---

## 4. 総取り `[*,*]` を禁じている理由

これは StrictIR で唯一「短く書けるのに禁止されている」書き方なので、
前提から書く。

### 総取りとは

**全セルが `*` の行**のこと。どの組合せにも一致するので、他の言語の
`else` / `default` / `_ =>` にあたる。

```
@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[*,*]=>DENY}
                                                              ^^^^^ これ
```

書けば表は短くなる。実測で、8×8 の表が 148 → 105 トークンになる。
それでも検査器は棄却する。

```
error:112: CATCH_ALL_NOT_ALLOWED: Row [*, *] matches everything. Cover each axis value explicitly instead, so that every case is one someone decided.
  fix: State coverage per axis instead of a blanket default.
```

### 前提

この禁止は、次の4つを前提にしている。前提が成り立たないなら、禁止も成り立たない。

1. **軸のドメインは `@db` の宣言から決まり、あとで増える。**
   `Enum[ACTIVE,SUSPENDED]` に `DELETED` が足される。実際の開発では、
   状態も権限も種別も、あとから増える方が普通である。
2. **値が増えたとき、既存の判定が正しいままとは限らない。**
   `DELETED` を `SUSPENDED` と同じ扱いにしてよいかは、増やした人にしか
   決められない。既定の答えは存在しない。
3. **だから検査器の仕事は「決まっていない組合せがある」と言うことである。**
   `MATRIX_INCOMPLETE` は、この言語が提供する保証そのものである。
4. **総取りが1行あると、3 は永久に沈黙する。**
   どの組合せも「覆われている」ので、未被覆は原理的に発生しない。

### 何が起きるか

前提を1と4だけ取り出すと、こうなる。**`@db` に `DELETED` を足した瞬間に
分岐する。**

| 総取り | `DELETED` を足したとき |
|---|---|
| 有り | 検査は通る。`DELETED` は既定値へ黙って落ちる。誰も気づかない |
| 無し | `MATRIX_INCOMPLETE` で落ちる。`DELETED` をどう扱うか決めるまで通らない |

§1 で見た `MATRIX_INCOMPLETE` は、まさにこの「値が増えた」状況だった。
**総取りを1行足すだけで、あのエラーは二度と出なくなる。** 禁止しているのは
この一点のためであり、「既定値は行儀が悪い」という趣味の話ではない。

### では何を書くか

軸ごとに覆う。`*` は禁止していない——禁止しているのは、**全部の軸を同時に**
`*` で覆うことだけである。

```
✗  [ADMIN,*]=>ALLOW,[*,*]=>DENY(ERR_SUSPENDED)

✓  [ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,
   [*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW
```

`✓` の側も `u.role` については `*` で済ませている。増えるのは
「`u.status` の各値について1行」だけで、`u.role` に値が増えても書き足す必要はない。
一方で `u.status` に値が増えれば、そこで必ず落ちる。**落としたい軸は覆い、
どうでもいい軸は `*` にする**——総取り禁止が要求しているのはそれだけである。

### 値段

「安全のためだから我慢しろ」ではなく、実測で比べる（`docs/TOKENS.md`）。

| | 8×8 の表 | Python+テスト比 |
|---|---:|---|
| 総取りを使う（棄却される） | 105 トークン | 0.10x |
| 軸ごとに覆う（実装） | **148 トークン** | **0.15x** |

差は43トークン。**どちらも Python + テストの一桁下**である。
安全とトークンのトレードオフは、この規模ではほぼ消えている。
だから安い方ではなく、落ちる方を選んでいる。

---

## 5. 人間が書く側（`@must`）

§4 までの検査には、共通する限界が1つある。**照合している相手が、表を書いた
本人だけ**である。全組合せが決まっていること、行が食い違わないこと、名前が
宣言されていること——どれも表の内部の性質で、「その判定が望まれたものか」は
何も言っていない。

表を AI が書くなら、これは実害になる。§1 で見た流れをもう一度たどる。

1. `@db` に `DELETED` が増える
2. `MATRIX_INCOMPLETE` が鳴る ✓
3. AI が `[DELETED]=>...` を書き足す
4. **その行が `ALLOW` でも、検査は通る** ✗

検査器は穴の場所を指したが、埋め方については何も持っていない。

### 書き方

```
@must Login{u.status!=ACTIVE=>!ALLOW};
```

「ACTIVE でない利用者に ALLOW を出してはならない」。`=>` の左が条件、
右が要求する結果で、`!` を付けると禁止になる。検査器はこれを**全組合せに
ついて**確かめる。

上の 4 で AI が `ALLOW` と書けば、こう落ちる。

```
$ strictir check policy.sir
error:167: INVARIANT_VIOLATED: [DELETED] decides ALLOW, but @must Login says it must not be ALLOW.
  fix: Change the row for the reported combination. Never weaken the @must to fit the table.
```

**人間が書くのは1行**で、表が64通りに増えても1行のままである。
一方で表は AI が何行書いてもよい。これが役割分担になる。

| | 書く人 | 量 |
|---|---|---|
| `@must` | 人間 | 判定の性質だけ。数行 |
| `@fn ... @table` | AI | 全組合せを覆う表 |
| 照合 | 検査器 | 直積の総当たり |

### 決まりごと

- **条件はその表の軸しか読めない。** 軸でないフィールドを読むと
  `CONSTRAINT_NOT_CHECKABLE` で落ちる。組合せから決まらないものを黙って
  飛ばすと、守っていない制約ができてしまうため。
- **結果側は粒度を選べる。** `=>DENY` は詳細を問わず、`=>DENY(ERR_SUSPENDED)`
  はその詳細だけに一致する。次節。
- **AI は `@must` を書き換えて通してはならない。** 参照文書にもそう書いてあり、
  `fix` にも書いてある。直すのは表の側である。

### 詳細を押さえたいとき

結果は**名前と詳細**からなる。`SHIP(JP_COURIER)` の `SHIP` が名前で、
`JP_COURIER` が詳細である。制約では、押さえたい粒度を選べる。

```
@must Ship{o.region==JP=>SHIP};              業者は問わない。発送すればよい
@must Ship{o.region==JP=>SHIP(JP_COURIER)};  業者まで指定する
@must Ship{o.paid==false=>!SHIP};            未払いなら、どの業者でも発送しない
```

**詳細を省くと「どの詳細でもよい」**という意味になる。行のセルに書く `*` と
同じ考え方なので、新しい規則を覚える必要はない。省かなければ、その詳細だけに
一致する。

### 詳細・結果名・軸のどれで書くか

同じ判定が3通りに書ける。**どれが正しいかは要件による**ので、選ぶ基準を書く。

```
[true,false,JP]=>SHIP(JP_COURIER)     業者を詳細に入れる
[true,false,JP]=>SHIP_JP              結果名を分ける
軸に o.courier を足して =>SHIP        業者を軸にする
```

| 書き方 | 選ぶとき |
|---|---|
| **詳細** `SHIP(JP_COURIER)` | 判定は同じ（発送する）で、**付随する値**が違うだけ。ホストはその値を使うが、判定自体はそこで分岐しない |
| **結果名を分ける** `SHIP_JP` | **別の判定**として扱いたい。表を読んだとき2つの結論に見えてほしい |
| **軸にする** `o.courier` | その値が**判定の入力**である。業者ごとに条件が違う、あるいは業者が増えたときに気づきたい |

**決め手は最後の行にある。値が増えたときに落ちるのは、軸にしたものだけである。**

`Enum` に値を足せば `MATRIX_INCOMPLETE` が鳴る。詳細や結果名を増やしても、
誰も何も言わない。だから「業者が今後増える」なら軸にすべきで、
「今の2社で固定、増えるときは仕様ごと見直す」なら詳細でよい。
`examples/order.sir` は後者の想定で書いてある。

### 空振りする制約はエラーである

`@must` の最悪の失敗は「守っているつもりで何も守っていない」ことなので、
**条件がどの組合せでも成り立たない制約はエラー**にしてある。

```
@must Login{u.status==SUSPEND=>!ALLOW};    ← SUSPENDED の綴り誤り
```

```
error:127: VACUOUS_CONSTRAINT: @must Login claims u.status==SUSPEND=>!ALLOW, which cannot fail: no combination of the axes satisfies its condition.
  fix: Check the spelling of the values and the outcome; a guard that cannot fire is not a guard.
```

綴りを間違えた制約は、**満たされている**のではなく**空振りしている**。
どの行も出さない結果を禁じた場合（`=>!DENIED` と書いたが行は `DENY`）も同じ
扱いになる。守っていない見張りは、守っている見張りと見分けが付かない。

---

## 6. 述語軸

軸は列挙型のフィールドだけではない。**true/false に決まる式**も軸にできる。

```
$ strictir expand examples/order.sir
Ship:
o.paid  o.total>o.limit  o.region  Res
------  ---------------  --------  ----------------------
false   false            JP        HOLD(ERR_UNPAID)
false   false            US        HOLD(ERR_UNPAID)
false   true             JP        HOLD(ERR_UNPAID)
false   true             US        HOLD(ERR_UNPAID)
true    false            JP        SHIP(JP_COURIER)
true    false            US        SHIP(US_COURIER)
true    true             JP        REVIEW(ERR_OVER_LIMIT)
true    true             US        REVIEW(ERR_OVER_LIMIT)
```

真ん中の軸が `o.total>o.limit` で、ドメインは `{false, true}` である。
`Int` のフィールドをそのまま軸にはできない（値が有限でないので、
全組合せを数え上げられない）。比較して true/false にすれば軸になる。

**比較を行うのはランタイムであって、呼び出し側ではない。**

```bash
strictir eval examples/order.sir Ship o.paid=true o.total=500 o.limit=100 o.region=JP
# => REVIEW(ERR_OVER_LIMIT)
```

渡しているのは `o.total` と `o.limit` であって、`o.total>o.limit` の**答えでは
ない**。呼び出し側が比較すると、そこが仕様と食い違いうる場所になる——
`>=` と `>` を間違えた実装が1つあれば、表が正しくても判定は間違う。

---

## 7. 埋め込む

CLI からしか使えないなら、それは言語ではなく CLI である。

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

どちらも同じ `.sir` を読み、同じ答えを返す。拒否されたときは同じ JSON が返る
ので、その表を書いた AI にそのまま渡せる。

| 成果物 | 大きさ | 用途 |
|---|---:|---|
| `target/release/strictir` | 395 KB | 単一バイナリ。libc 以外の依存無し |
| `libstrictir.so`（`strictir-ffi`） | 417 KB | C ABI。Python・Node・Go・Ruby から |
| `strictir_wasm.wasm` | 90 KB | ブラウザ・エッジ・Node |

C ABI は `crates/strictir-ffi/include/strictir.h` の5関数だけで、所有権の規約も
そこに書いてある。境界では unwind を捕まえる（panic がホストへ抜けるのは
未定義動作であり、呼び出し元を落とす判定エンジンは埋め込めない）。

---

## 8. なぜ安いのか

同じ判定を、StrictIR と Python で書いて実トークナイザで測った
（`o200k_base`。全数値と再現手順は `docs/TOKENS.md`）。

| 軸 | 疎な表 | Python+テスト | 比 |
|---|---:|---:|---|
| 2×2 | 73 | 215 | 0.34x |
| 4×4 | 97 | 385 | 0.25x |
| 8×8 | 148 | 1013 | **0.15x** |

**なぜ Python 側にテストを含めるのか。** StrictIR が検査器で与えているのは
「全組合せが決まっている」という保証である。Python で同じ保証を得るには、
全組合せを列挙した試験を書き、さらに**その列挙自体が漏れていないこと**を
確かめる試験を書くしかない。実装だけと比べれば StrictIR の方が高くつくが、
それは保証の違う2つを比べていることになる。

削減の出どころは1つである。**同じ判定を二度書かないこと。** 普通の
コードベースでは、判定は実装に1回、テストにもう1回書かれる。StrictIR では
表が判定そのもので、網羅性は構文木の性質として証明されるので、
実装もテストも成果物として存在しない。

同じ理由で、「実装を残したまま外から検査する道具（ハーネス）」では
ここまで下がらない。実装が成果物に残るからである（`docs/TOKENS.md` の
ハーネス比較を参照）。

---

## 9. 言語の表面積は予算である

AI に StrictIR を書かせるには、参照文書を文脈に入れる必要がある。
Python にはそれが要らない。**その文書は全利用者が毎回払う固定費**である。

| 参照文書 | 損益分岐（4×4 の表なら） |
|---|---|
| 333トークン（現在） | 1.2件 |
| 2875トークン（機能を全部入れた旧設計） | 9.4件 |

機能を足すと参照文書が太り、「この言語を使う価値が出るまでに何件必要か」が
**全利用者の分だけ**上がる。だから仕様は予算として扱う。上限は350トークンで、
超過は CI が落とす。

```bash
python3 tools/measure_tokens.py --check-budget
```

新しい構文を足したくなったら、まずこの予算表を見ること。
足すこと自体は禁じていない——**黙って足せない**ようにしてあるだけである。

---

## 次に読むもの

- `docs/SPEC.md` — 文法、検査規則、診断コードの一覧
- `docs/TOKENS.md` — 実測値の全部（生成物）
- `docs/AI_REFERENCE.md` — AI に渡す333トークン（`strictir reference` の出力）
- `docs/REQUIREMENTS.md` — 受領した要求。実装はこれに合わせる
