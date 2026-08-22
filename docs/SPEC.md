# StrictIR 言語仕様

`REQUIREMENTS.md` を実装可能な粒度まで具体化したもの。要求そのものは
`REQUIREMENTS.md` を正とし、本ファイルはその実現方法を定める。

## 1. 字句仕様

### 1.1 物理制約

| 制約 | 規則 | 診断コード |
|---|---|---|
| REQ-SYN-001 | `\n` `\r` `\v` `\f` を1文字でも含んではならない | `NEWLINE_NOT_ALLOWED` |
| REQ-SYN-002 | `//` `/*` `*/` `--`、および `#T` 以外の `#` を含んではならない | `COMMENT_NOT_ALLOWED` |
| REQ-SYN-004 | すべての文字が U+0000〜U+007F の範囲内であること | `NON_ASCII_CHARACTER` |

改行検査は**他のいかなる処理よりも先**に行う。REQ-SYN-001 が
「コンパイラは処理を実行せず即座に」と規定しているため、字句解析中の
一規則ではなく前置パスとして実装している。したがって改行とコメントを
同時に含むソースは、必ず改行の方が報告される。

`--allow-trailing-newline` を明示した場合に限り、ソース末尾の LF（直前の CR を含む）
1個のみを除去してから検査する。2個以上は常にエラー。

### 1.2 トークン

```
IDENT     := [A-Za-z_][A-Za-z0-9_]*
NUMBER    := [0-9]+
DURATION  := [0-9]+ [smhd]          -- 直後が識別子構成文字でない場合のみ
STRING    := "'" [ASCII 以外を含まない、'を含まない]* "'"
DIRECTIVE := "@" IDENT
TEST      := "#T"
PUNCT     := "->" | "=>" | "==" | "!=" | "<=" | ">=" | "&&" | "||" | "+=" | "-="
           | "{" | "}" | "[" | "]" | "(" | ")" | ";" | "," | ":" | "?" | "!"
           | "=" | "<" | ">" | "." | "+" | "-" | "*" | "@"
```

`PUNCT` は最長一致。`->` が `-` と `>` に割れることはない。
空白（半角スペース・水平タブ）はトークン区切りとしてのみ意味を持ち、
それ以外の位置では無視される。

`#` は `#T` の形でのみ許される。テストアサーション記号とコメント記号が
衝突するため、字句解析器はこの1組だけを例外として扱う。

## 2. 構文仕様（EBNF）

```ebnf
program     = { decl } ;
decl        = db | invariant | matrix | state | fn ;

db          = "@db" IDENT "{" [ field { "," field } ] "}" [ ";" ] ;
field       = IDENT ":" type ;
type        = IDENT [ "[" [ IDENT { "," IDENT } ] "]" ] [ "!" ] ;

invariant   = "@invariant" expr [ ";" ] ;

matrix      = "@matrix" IDENT [ "@axes" identlist ]
              "{" [ row { "," row } ] "}" [ ";" ] ;
row         = "[" [ IDENT { "," IDENT } ] "]" "=>" outcome ;
outcome     = IDENT [ "(" [ IDENT ] ")" ] ;
identlist   = "(" [ IDENT { "," IDENT } ] ")" ;

state       = "@state" IDENT "{" [ trans { "," trans } ] "}"
              [ "@ttl" "(" DURATION ")" ] [ ";" ] ;
trans       = IDENT "->" IDENT [ "@on" "(" IDENT ")" ] ;

fn          = "@fn" IDENT params "->" type { modifier } block ;
params      = "(" [ param { "," param } ] ")" ;
param       = IDENT ":" type ;
modifier    = "@pre" "{" expr "}" | "@post" "{" expr "}"
            | "@fallback" block | "@matrix" identlist
            | "@ext" | "@timeout" "(" DURATION ")" ;

block       = "{" { [ ";" ] stmt } [ ";" ] "}" ;
stmt        = branch | block | guard | simple ;
guard       = "@guard" "{" expr "}" ;
branch      = "?" ( expr | "_" ) { test } "->" action ;
test        = "#T" "[" [ IDENT { "," IDENT } ] [ "=>" [ outcome ] ] "]" ;
action      = block | simple { "," simple } ;
simple      = outcome | assign | expr ;
assign      = name ( "=" | "+=" | "-=" ) expr ;

expr        = implication ;
implication = or [ "=>" implication ] ;              (* 右結合 *)
or          = and { "||" and } ;
and         = comparison { "&&" comparison } ;
comparison  = additive [ ( "==" | "!=" | "<" | "<=" | ">" | ">=" ) additive ] ;
additive    = unary { ( "+" | "-" ) unary } ;
unary       = ( "!" | "-" ) unary | primary ;
primary     = NUMBER | DURATION | STRING | "_" | "(" expr ")"
            | IDENT "(" [ expr { "," expr } ] ")"
            | IDENT { "." IDENT } ;
```

### 2.1 結果（outcome）と呼び出し（call）の曖昧性

`DENY(ERR_SUSPENDED)` と `notify(user)` は構文的に区別できない。解決策として、
構文解析器はトークン列を事前走査して `@fn` の宣言名を集め、**宣言された関数名なら
呼び出し、そうでなければ結果**と解釈する。事前走査であるため前方参照は問題なく、
宣言順に依存しない。

### 2.2 `#T` と `->` が式を終端させる理由

`#T` と `->` はいずれも式の演算子ではない。したがって
`?u.status==ACTIVE#T[...]->ALLOW` の条件式は先読みなしで
`u.status==ACTIVE` の直後に自然に終わる。

## 3. 検証仕様

### 3.1 マトリクス網羅（REQ-VAL-002）

`@matrix` の各行は軸値のタプルである。ある分岐がある行を**担当する**とは：

1. 分岐条件から肯定アトム（`f==V`）と否定アトム（`f!=V`）を抽出する。
   `#T[...]` のパターンと `@cover` があればそれも肯定アトムに加える。
2. 肯定アトムの値がすべて行のタプルに含まれ、かつ否定アトムの値が
   ひとつも行のタプルに含まれないとき、その分岐は行にマッチする。
3. マッチする分岐のうち**記述順で最初のもの**が、その行を担当する。
   `?_`（デフォルト分岐）は常にマッチする。

どの分岐にもマッチしない行があれば `MATRIX_INCOMPLETE`。分岐の結果が計算式で
静的に決まらない場合は `WARN_MATRIX_OUTCOME_UNVERIFIED` として続行する。

結果の突き合わせは、**矛盾と欠落を区別する**：

| 状況 | 判定 | 理由 |
|---|---|---|
| 結果名が違う（`ALLOW` vs `DENY`） | `MATRIX_OUTCOME_MISMATCH` | 仕様と実装の矛盾 |
| ペイロードが違う（`DENY(ERR_A)` vs `DENY(ERR_B)`） | `MATRIX_OUTCOME_MISMATCH` | 同上 |
| ペイロードが無い（`DENY(ERR_A)` vs `DENY`） | `WARN_MATRIX_PAYLOAD_OMITTED` | 宣言された結果には到達しており、欠けているのは詳細のみ |

8章のサンプルは最後の行に該当する（マトリクスは `DENY(ERR_SUSPENDED)` を宣言するが
関数は素の `DENY` を返す）。実装の不足を報告しつつビルドは通す、という判定にしている。

マトリクスと関数の対応は、`@matrix(Name)` による明示指定を優先し、
無指定なら「分岐がそのマトリクスの列挙値を参照している関数」に暗黙で紐付く。
どの関数にも紐付かないマトリクスは `MATRIX_UNBOUND`。

### 3.2 テスト強制（REQ-VAL-003）

関数ごとに分岐 `?` の数と `#T[...]` の数を比較し、テストが不足していれば
`TEST_ASSERTION_MISMATCH`。`#T` の期待結果が分岐の実際の結果と異なる場合は
`TEST_EXPECTATION_MISMATCH`。

### 3.3 不変条件（REQ-VAL-004）

関数本体の実行経路を列挙し、経路上の代入を畳んで事後状態を構築する。
不変条件 `P => Q` について、**P が真になる経路で Q が確立されない**場合に
`INVARIANT_VIOLATION`。代入を1つも含まない経路は対象外（「データ操作」が
存在しないため）。

### 3.4 事前条件（REQ-VAL-005）

呼び出し地点までの経路条件と抽象状態を既知集合とし、実引数を代入した
呼び出し先の `@pre` が含意されるかを判定する。成立しなければ
`PRE_CONDITION_UNSATISFIED`。

含意判定は、パスごとに「取りうる値の集合」を求めて行う。列挙型では
`status!=SUSPENDED` は `status==ACTIVE`（2値の場合）を含意し、
`status==ACTIVE` は `status!=SUSPENDED` を含意する。整数は区間包含で判定する。

## 4. 表記プロファイル

`ENCODINGS.md` を参照。`strict`（語キーワード）と `compact`（sigil キーワード）は
固定表による全単射であり、同一の AST を表す。

## 5. 診断コード一覧

`src/strictir/diagnostics.py` の `CODES` が正であり、本表との一致は
`tests/test_diagnostics.py` が検証する。

| コード | 種別 | 要求 |
|---|---|---|
| `NEWLINE_NOT_ALLOWED` | ERROR | REQ-SYN-001 |
| `COMMENT_NOT_ALLOWED` | ERROR | REQ-SYN-002 |
| `NON_ASCII_CHARACTER` | ERROR | REQ-SYN-004 |
| `INVALID_CHARACTER` | ERROR | REQ-SYN-003 |
| `UNEXPECTED_TOKEN` | ERROR | REQ-SYN-003 |
| `UNEXPECTED_EOF` | ERROR | REQ-SYN-003 |
| `DUPLICATE_SYMBOL` | ERROR | REQ-SYN-003 |
| `UNKNOWN_SYMBOL` | ERROR | REQ-SYN-003 |
| `MATRIX_INCOMPLETE` | ERROR | REQ-VAL-002 |
| `MATRIX_OUTCOME_MISMATCH` | ERROR | REQ-VAL-002 |
| `MATRIX_UNBOUND` | ERROR | REQ-VAL-002 |
| `TEST_ASSERTION_MISMATCH` | ERROR | REQ-VAL-003 |
| `TEST_EXPECTATION_MISMATCH` | ERROR | REQ-VAL-003 |
| `INVARIANT_VIOLATION` | ERROR | REQ-VAL-004 |
| `PRE_CONDITION_UNSATISFIED` | ERROR | REQ-VAL-005 |
| `WARN_MISSING_TTL` | WARNING | REQ-VAL-101 |
| `WARN_MISSING_FALLBACK` | WARNING | REQ-VAL-102 |
| `WARN_DICT_MISSING` | WARNING | REQ-VAL-103 |
| `WARN_MATRIX_OUTCOME_UNVERIFIED` | WARNING | REQ-VAL-002 |
| `WARN_MATRIX_PAYLOAD_OMITTED` | WARNING | REQ-VAL-002 |
