# StrictIR 仕様

判定表の言語である。1つの判定を1回だけ書き、実装は生成せず、書いた表をそのまま
解釈する。検査器は「全組合せが決まっていること」を構文木の性質として保証する。

この文書は**リポジトリで作業する人間と AI**のためのものである。StrictIR を
*書く*ためには `docs/AI_REFERENCE.md`（`strictir reference` の出力）
だけで足りる。

## 1. 物理的制約

要件 REQ-SYN-001/002/004 は、字句解析より前の前置検査として実装されている
（`crates/strictir-core/src/lexer.rs` の `check_physical_constraints`）。
要件が「違反時は処理を実行せず即座に拒否」と定めているためで、
**構文が正しくても改行が1つあれば何も起きない。**

| 規則 | 内容 | 診断 |
|---|---|---|
| REQ-SYN-001 | 改行を含まない。ファイル末尾も含む | `NEWLINE_NOT_ALLOWED` |
| REQ-SYN-002 | コメントは存在しない。`//` `/*` `*/` `--` `#` は常に誤り | `COMMENT_NOT_ALLOWED` |
| REQ-SYN-004 | ASCII のみ | `NON_ASCII_CHARACTER` |

`.sir` ファイルは**末尾に改行を持たない**。これはディスク上のバイトの性質であり、
字句解析器だけの話ではない。`printf '%s'` で書き、`echo` は使わない。
`.gitattributes` が `*.sir -text` を指定しているので Git は改行を足さない。
`--allow-trailing-newline` は他のツールが足した1つを許すための逃げ道であり、
既定では拒否する。

## 2. 文法

```text
program = { decl }
decl    = db | fn | must
db      = "@db" IDENT "{" [ field { "," field } ] "}" [ ";" ]
field   = IDENT ":" type
type    = "Enum" "[" IDENT { "," IDENT } "]" [ "!" ] | IDENT [ "!" ]
fn      = "@fn" IDENT "(" [ param { "," param } ] ")" "->" IDENT
          "@table" "(" axis { "," axis } ")" "{" row { "," row } "}" [ ";" ]
param   = IDENT ":" IDENT
axis    = expr
row     = "[" cell { "," cell } "]" "=>" outcome
cell    = "*" | IDENT
outcome = IDENT [ "(" IDENT ")" ]
must    = "@must" IDENT "{" claim { "," claim } "}" [ ";" ]
claim   = expr "=>" [ "!" ] outcome

expr    = or
or      = and { "||" and }
and     = cmp { "&&" cmp }
cmp     = unary [ ( "==" | "!=" | "<" | "<=" | ">" | ">=" ) unary ]
unary   = "!" unary | primary
primary = NUMBER | "(" expr ")" | IDENT { "." IDENT }
```

組み込み型は `ID` `Int` `Str` `Bool` `Time` `Enum[...]`。`!` は必須を意味する。

式言語は**述語軸を書くためだけに存在する**。汎用の計算は入れない。
入れれば軸のドメインが有限でなくなり、網羅性の判定が決定不能になる。
同じ理由で**無制限ループは今後も言語に入れない**。

### 例

```
@db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,DELETED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,DELETED]=>DENY(ERR_DELETED),[*,ACTIVE]=>ALLOW}
```

`examples/login.sir` がこの1行そのものである。

## 3. 軸とドメイン

軸は式であり、そのドメインが有限でなければならない。

| 軸の種類 | 例 | ドメイン |
|---|---|---|
| 列挙型フィールド | `u.status` | `@db` の宣言値（`ACTIVE,SUSPENDED,DELETED`） |
| Bool フィールド | `o.paid` | `false,true` |
| 述語 | `o.total>o.limit` | `false,true` |

`Int` や `Str` のフィールドを**そのまま**軸にすることはできない
（`AXIS_NOT_FINITE`）。比較して述語にすれば軸になる。
`examples/order.sir` が `o.paid`（Bool）・`o.total>o.limit`（述語）・
`o.region`（列挙）の3軸を使っている。

## 4. 解決規則：最も具体的な行が勝つ

行の**具体度**はワイルドカードでないセルの数である。ある組合せに複数の行が
一致したとき、具体度が最大の行が勝つ。**行の順序は意味を持たない。**

先勝ちを採らなかったのは順序依存が危険だからである。`[ADMIN,*]=>ALLOW` と
`[*,SUSPENDED]=>DENY` は、並べ替えるだけで (ADMIN, SUSPENDED) の答えが
ALLOW から DENY に変わる。同じ表が2つの意味を持つ記法は、AI に書かせるにも
人間が読むにも成立しない。

最具体勝ちなら、この衝突は**検出可能な誤り**になる。具体度が同じ行が異なる
結論を出す組合せがあれば `AMBIGUOUS_TABLE_ROW` で棄却し、著者に明示的な行を
求める。上の例なら `[ADMIN,SUSPENDED]=>ALLOW` を書かせる。

## 5. 検査

`check` は構文木の性質を検査する。表の軸のドメインの直積を総当たりする。

1. **網羅**（`MATRIX_INCOMPLETE`）— 全組合せがいずれかの行に覆われること。
   欠けている組合せは `missing_patterns` として返す。
2. **総取り禁止**（`CATCH_ALL_NOT_ALLOWED`）— 全セルがワイルドカードの行
   （`[*,*]`、他言語の `else` / `default` にあたる）を認めない。下記 §5.1。
3. **曖昧**（`AMBIGUOUS_TABLE_ROW`）— 上記 §4。
4. **到達不能行**（`WARN_DEAD_ROW`、警告）— より具体的な行に完全に覆われていて
   決して適用されない行。誤りではないが、著者の意図と食い違っている徴候である。
5. **参照解決**（`UNKNOWN_FIELD` / `UNDECLARED_ENUM_VALUE` / `UNKNOWN_TYPE`）—
   宣言されていないフィールド・列挙値・型を拒否する。
   列挙値の綴り誤りは、黙って通せば「決して一致しない行」になる。
6. **規模**（`TABLE_TOO_LARGE`）— 直積が 65,536 を超える表は検査せず拒否する。
   読める大きさをとうに超えている。
7. **制約**（`INVARIANT_VIOLATED` / `VACUOUS_CONSTRAINT` /
   `CONSTRAINT_NOT_CHECKABLE`）— 下記 §5.2。

### 5.1 総取り禁止が置いている前提

規則1（網羅）は表が閉じていることを保証し、規則2（総取り禁止）は**その保証が
将来も鳴り続けること**を保証する。両者は別の目的を持つので、前提も別に書く。

総取り禁止は次の4点を前提にしている。前提が成り立たない設定では、この規則は
正当化されない。

1. **軸のドメインは `@db` の宣言から決まり、あとで増える。**
   `Enum[ACTIVE,SUSPENDED]` に `DELETED` が足される。状態・権限・種別は、
   実際の開発では増える方が普通である。
2. **値が増えたとき、既存の判定が正しいままとは限らない。**
   新しい値をどの既存の場合と同じ扱いにするかは、増やした者にしか決められない。
   言語が選べる既定の答えは存在しない。
3. **したがって検査器の仕事は「決まっていない組合せがある」と言うことである。**
   `MATRIX_INCOMPLETE` は、この言語が提供する保証そのものである。
4. **総取りが1行あると、3 は原理的に発生しなくなる。**
   どの組合せも覆われているので、未被覆は永久に検出されない。

帰結として、`@db` に値を1つ足したときの挙動が分かれる。

| 総取り | 値を足したとき |
|---|---|
| 有り | 検査は通る。新しい値は既定値へ黙って落ちる |
| 無し | `MATRIX_INCOMPLETE` で落ち、扱いを決めるまで通らない |

**禁止しているのは、この差を消してしまう書き方だけである。** ワイルドカード
自体は禁止していない。`[ADMIN,*]` は許され、`[*,SUSPENDED]` も許される。
落ちてほしい軸を各値について覆い、どうでもよい軸を `*` にする——要求はそれだけ
である。値段は `docs/TOKENS.md` にあり、8×8 の表で 105 対 148 トークン
（Python+テスト比 0.10x 対 0.15x）である。詳細な導入は
[`docs/GUIDE.md` §4](GUIDE.md#4-総取り--を禁じている理由)。

### 5.2 制約（`@must`）— 人間が書く側

§5 の1〜6は、**すべて表を表自身と照合している**。全組合せが決まっていること、
行が食い違わないこと、名前が宣言されていること——どれも「その判定が
望まれたものか」は何も言わない。表を AI が書くなら、検査器が照合している
相手は AI が書いたものだけになる。

`@must` はその欠けている側である。**表が満たすべき性質を人間が書き、
検査器が全組合せについて証明する。**

```
@must Login{u.status==SUSPENDED=>!ALLOW,u.role==ADMIN=>ALLOW};
```

- 条件（`=>` の左）は**その表の軸だけ**を読む式である。列挙軸は値との
  `==` / `!=`、述語軸はそのまま真偽値として使える。軸でないものを読むと
  `CONSTRAINT_NOT_CHECKABLE`——組合せから決まらないものを黙って飛ばすと、
  制約が何も守っていない状態になるため。
- 結論（`=>` の右）は結果の**パターン**である。`!` を付けると禁止を意味する。
  **詳細を省けば「どの詳細でもよい」**（行のセルの `*` と同じ）、
  書けばその詳細だけに一致する。下記 §5.3。
- 条件が成り立つ全組合せについて、勝った行の結果を照合する。反すれば
  `INVARIANT_VIOLATED` で、**どの組合せがどう決まったか**を返す。

**空振りする制約はエラーである**（`VACUOUS_CONSTRAINT`）。
条件がどの組合せでも成り立たない場合（値の綴り誤りを含む）と、
禁止した結果をどの行も出さない場合の両方を指す。守っていない見張りは、
守っている見張りと見分けが付かない——これは制約という機能の最悪の失敗形なので、
警告ではなくエラーにしてある。

**AI は `@must` を書き換えて通してはならない。** 直すのは表の側である。
`INVARIANT_VIOLATED` の `fix` にもそう書いてある。

### 5.3 結果 = 名前 + 詳細、そして2つの別々の問い

**結果は名前と詳細（省略可）からなり、詳細は結果の一部である。**
`SHIP(JP_COURIER)` と `SHIP(US_COURIER)` は違う結果である——実行時に返る
文字列が違う以上、そうでなければ「どちらを返すか」を言語が答えられない。

この定義の上で、検査器は**2つの別の問い**を聞く。**混ぜてはならない。**

| 問い | 誰が聞くか | 比較 | `SHIP(A)` と `SHIP(B)` |
|---|---|---|---|
| **同一性** — この2行は違う出力を指示しているか | 曖昧検査 | 全文 | **違う**（同具体度なら `AMBIGUOUS_TABLE_ROW`） |
| **充足** — この出力は言われた性質を持つか | `@must` | パターン | `=>SHIP` は**両方に一致**、`=>SHIP(A)` は片方だけ |

同一性を充足で書くと、食い違う2行を通してしまい、返る文字列が決まらなくなる。
充足を同一性で書くと、人間がエラーコードを全部知っている必要が出て、
「人間は制約、AI は表」の分担が壊れる。実装では
`Claim::matches`（充足）と `Outcome::text` の比較（同一性）に分けてあり、
`tools/mutants.sh` が両者を取り違える変異を検出する。

## 6. 評価

検査を通った表だけが評価できる（CLI は拒否された表を評価しない）。
評価は最具体勝ちの表引きで、述語軸はランタイムが式を評価する。
つまり**ホストは軸の値ではなくフィールドの値を渡す**。
`o.total>o.limit` を軸に持つ表を呼ぶには `o.total` と `o.limit` を渡す。
比較の意味をホスト側に再実装させないための選択である。

全域であり、停止性は構造的に保証される。

## 7. 診断と自己修正

失敗は要件 §6.1 の JSON で返る。主エラーをトップレベルへ引き上げ、
各コードに `fix`（修正指針）を持たせる。コード名だけでは何を変えればよいか
分からず、読み手が参照文書を持っているとは限らないためである。

```json
{"status":"COMPILE_ERROR","error_code":"MATRIX_INCOMPLETE","target_symbol":"Login",
 "details":{"missing_patterns":["[DELETED]"]},"fix":"Add a row covering each combination in 'missing_patterns'."}
```

**診断コードの登録簿は `crates/strictir-core/src/diag.rs` の `ALL` である。**
下の表はそこから写したもので、`crates/strictir-core/tests/docs.rs` が両者の
一致を検査する。コードを足すなら `fix` も足す。

| コード | 種別 | 意味 |
|---|---|---|
| `NEWLINE_NOT_ALLOWED` | エラー | 改行がある |
| `COMMENT_NOT_ALLOWED` | エラー | コメント記法がある |
| `NON_ASCII_CHARACTER` | エラー | 非ASCII文字がある |
| `INVALID_CHARACTER` | エラー | 語彙に無い文字がある |
| `UNEXPECTED_TOKEN` | エラー | その位置に置けない字句 |
| `UNEXPECTED_EOF` | エラー | 閉じられていない構文がある |
| `DUPLICATE_SYMBOL` | エラー | 同名の宣言が二度ある |
| `UNKNOWN_FIELD` | エラー | 宣言されていないフィールド |
| `UNDECLARED_ENUM_VALUE` | エラー | 列挙に無い値 |
| `UNKNOWN_TYPE` | エラー | 組み込みでも宣言済みでもない型 |
| `MATRIX_INCOMPLETE` | エラー | 決まっていない組合せがある |
| `AMBIGUOUS_TABLE_ROW` | エラー | 同具体度の行が食い違う |
| `CATCH_ALL_NOT_ALLOWED` | エラー | 全セルがワイルドカードの行がある |
| `WARN_DEAD_ROW` | 警告 | 決して適用されない行がある |
| `TABLE_ARITY_MISMATCH` | エラー | 行のセル数が軸の数と違う |
| `TABLE_TOO_LARGE` | エラー | 直積が検査可能な範囲を超えた |
| `AXIS_NOT_FINITE` | エラー | 軸のドメインが有限でない |
| `INVARIANT_VIOLATED` | エラー | 表の判定が `@must` に反している |
| `VACUOUS_CONSTRAINT` | エラー | `@must` が空振りしていて何も守っていない |
| `CONSTRAINT_NOT_CHECKABLE` | エラー | `@must` が軸でないものを読んでいる |
| `UNKNOWN_FUNCTION` | エラー | その名前の表は宣言されていない（評価時） |
| `MISSING_BINDING` | エラー | 軸が読む値が渡されていない（評価時） |

## 8. 表示は表示であって原本ではない

`strictir fmt` は正準の1行を標準出力に、整形した見やすい形を標準エラーに出す。
**整形した形は妥当な StrictIR ではない**（改行を含む）。ファイルへ書き戻さない。
`strictir expand` は疎な表を全組合せに展開して見せる。どちらも構文木からの
描画であり、リポジトリに保存する第二の原本ではない（REQ-VIEW-003）。
