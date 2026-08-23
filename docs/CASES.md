# StrictIR が何を通し、何を落とすか

**この文書は要求であり、テストである。** 散文の仕様とテストコードを別々に
持つと、AI が両方を書いた時点で照合相手がいなくなる（テスト = 実装）。
だからここに1件ずつ書き、`crates/strictir-core/tests/cases.rs` が
**実際のコンパイラに通して**見出しの期待値と突き合わせる。ハーネスに判断は
無い。読んだままが実行される。

書き方は1件につき3行:

- `### 何を要求しているか — ` + 期待値（バッククォート）
- ` ```sir ` のブロックに**プログラムそのもの**
- 期待値は次の3種類だけ
  - **診断コード名** — その診断が出ること（エラーなら棄却、警告なら受理）
  - **`OK`** — 何も出ずに受理されること
  - **`Fn(k=v,...) = X`** — 受理された上で、そう評価すると `X` になること。
    `X` は結果か診断コード名。`strictir eval` にそのまま打てる形

**追加も削除も、この文書を編集することで行う。** 診断コードを足して
ここに例を書かなければ、テストが落ちる。

## まだ実装していない受領要求

`docs/REQUIREMENTS.md` は受け取った要求で、こちらが実装に合わせて書き換える
ことはしない。現時点で実装が持っていないのは次の13件で、ハーネスがこの一覧と
実装を突き合わせる。**黙って落とすことはできない。**

```unimplemented
REQ-TRP-001 REQ-TRP-002 REQ-TRP-003
REQ-VAL-001 REQ-VAL-003 REQ-VAL-005
REQ-VAL-101 REQ-VAL-102 REQ-VAL-103
REQ-VIEW-001 REQ-VIEW-002 REQ-VIEW-003
```

REQ-VAL-004（不変条件）は `@must` として実装したので、この一覧から外れている。
一覧を手で書き換えても、実装と食い違えばハーネスが落とす。

---

## 物理的な形（REQ-SYN-001/002/004）

### 改行があれば、構文が正しくても処理しない — `NEWLINE_NOT_ALLOWED`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};
@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}
```

### コメント記法は存在しない — `COMMENT_NOT_ALLOWED`

```sir
@db User{id:ID!};// the user table
```

### 非ASCII文字は通さない — `NON_ASCII_CHARACTER`

```sir
@db 利用者{id:ID!};
```

### 語彙に無い文字は通さない — `INVALID_CHARACTER`

```sir
@db User{id:ID!};?
```

### 置けない位置の字句は通さない — `UNEXPECTED_TOKEN`

```sir
@db {id:ID!};
```

### 閉じていない構文は通さない — `UNEXPECTED_EOF`

```sir
@db User{id:ID!
```

## 宣言（REQ-SYN-003）

### 同じ名前を二度宣言できない — `DUPLICATE_SYMBOL`

```sir
@db User{id:ID!};@db User{name:Str!};
```

### 宣言していないフィールドは軸にできない — `UNKNOWN_FIELD`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.state){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}
```

### 列挙に無い値は書けない — `UNDECLARED_ENUM_VALUE`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPEND]=>DENY}
```

### 組み込みでも宣言済みでもない型は使えない — `UNKNOWN_TYPE`

```sir
@db User{status:Colour!};@fn Login(u:User)->Res@table(u.status){[A]=>ALLOW}
```

## 表の検査（REQ-VAL-002）

### 決めていない組合せが1つでもあれば通さない — `MATRIX_INCOMPLETE`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}
```

### 同じ具体度の行が食い違えば通さない — `AMBIGUOUS_TABLE_ROW`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}
```

### 詳細だけが違う結果も、同具体度で並べば食い違いである — `AMBIGUOUS_TABLE_ROW`

```sir
@db O{a:Enum[X,Y]!,b:Enum[P,Q]!};@fn F(o:O)->R@table(o.a,o.b){[X,*]=>SHIP(A),[*,P]=>SHIP(B),[*,Q]=>SHIP(A)}
```

### 総取りの行は通さない — `CATCH_ALL_NOT_ALLOWED`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[*,*]=>ALLOW}
```

### より具体的な行に完全に覆われた行は警告する — `WARN_DEAD_ROW`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,ACTIVE]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED)}
```

### 行のセル数は軸の数と一致していなければならない — `TABLE_ARITY_MISMATCH`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN]=>ALLOW,[*,*]=>DENY}
```

### 読める大きさを超えた表は検査せず拒否する — `TABLE_TOO_LARGE`

```sir
@db U{a:Enum[V0,V1,V2,V3,V4,V5]!,b:Enum[V0,V1,V2,V3,V4,V5]!,c:Enum[V0,V1,V2,V3,V4,V5]!,d:Enum[V0,V1,V2,V3,V4,V5]!,e:Enum[V0,V1,V2,V3,V4,V5]!,f:Enum[V0,V1,V2,V3,V4,V5]!,g:Enum[V0,V1,V2,V3,V4,V5]!};@fn F(u:U)->R@table(u.a,u.b,u.c,u.d,u.e,u.f,u.g){[*,*,*,*,*,*,V0]=>OK}
```

### 値が有限でないものは軸にできない — `AXIS_NOT_FINITE`

```sir
@db User{name:Str!};@fn Login(u:User)->Res@table(u.name){[bob]=>ALLOW}
```

## 人間が書く制約（REQ-VAL-004）

### 制約に反する表は、他が完璧でも通さない — `INVARIANT_VIOLATED`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}@must Login{u.status==SUSPENDED=>!ALLOW};
```

### 制約を満たす表は通る — `OK`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}@must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};
```

### 制約は最初の組合せだけでなく全組合せで成り立つこと — `INVARIANT_VIOLATED`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}@must Login{u.role==ADMIN=>DENY};
```

### 結果の詳細は比較しない（`DENY` は `DENY(ERR_SUSPENDED)` に一致する） — `OK`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}@must Login{u.status==SUSPENDED=>DENY};
```

### 1つの `@must` に複数の主張を書ける — `OK`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}@must Login{u.role==ADMIN=>ALLOW,u.status==ACTIVE=>ALLOW};
```

### どの組合せでも成り立たない制約は、守っていないので通さない — `VACUOUS_CONSTRAINT`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}@must Login{u.status==ACTIVE&&u.status==SUSPENDED=>DENY};
```

### 値の綴りを誤った制約は、満たされているのではなく空振りである — `VACUOUS_CONSTRAINT`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}@must Login{u.status==SUSPEND=>!ALLOW};
```

### どの行も出さない結果を禁じても、守るものが無い — `VACUOUS_CONSTRAINT`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}@must Login{u.status==SUSPENDED=>!DENIED};
```

### 詳細まで書いた制約は、詳細が違えば落とす — `INVARIANT_VIOLATED`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED),[DELETED]=>DENY(ERR_DELETED)}@must Login{u.status!=ACTIVE=>DENY(ERR_SUSPENDED)};
```

### 名前だけの禁止は、どの詳細でも禁じる — `INVARIANT_VIOLATED`

```sir
@db Order{paid:Bool!,region:Enum[JP,US]!};@fn Ship(o:Order)->Res@table(o.paid,o.region){[false,*]=>HOLD(ERR_UNPAID),[true,JP]=>SHIP(JP_COURIER),[true,US]=>SHIP(US_COURIER)}@must Ship{o.region==JP=>!SHIP};
```

### 詳細まで書いた禁止は、その詳細だけを禁じる — `OK`

```sir
@db Order{paid:Bool!,region:Enum[JP,US]!};@fn Ship(o:Order)->Res@table(o.paid,o.region){[false,*]=>HOLD(ERR_UNPAID),[true,JP]=>SHIP(JP_COURIER),[true,US]=>SHIP(US_COURIER)}@must Ship{o.region==JP=>!SHIP(US_COURIER)};
```

### 詳細まで書いた要求は、その詳細で満たされる — `OK`

```sir
@db Order{paid:Bool!,region:Enum[JP,US]!};@fn Ship(o:Order)->Res@table(o.paid,o.region){[false,*]=>HOLD(ERR_UNPAID),[true,JP]=>SHIP(JP_COURIER),[true,US]=>SHIP(US_COURIER)}@must Ship{o.paid&&o.region==JP=>SHIP(JP_COURIER)};
```

### 禁じた結果が到達不能な行にしかなければ、守るものが無い — `VACUOUS_CONSTRAINT`

```sir
@db U{a:Enum[X,Y]!,b:Enum[P,Q]!};@fn F(u:U)->R@table(u.a,u.b){[X,*]=>BAD,[X,P]=>OK,[X,Q]=>OK,[Y,*]=>OK}@must F{u.a==X=>!BAD};
```

### 軸でないものを読む制約は、判定できないと言う — `CONSTRAINT_NOT_CHECKABLE`

```sir
@db User{role:Enum[GUEST,ADMIN]!,name:Str!};@fn Login(u:User)->Res@table(u.role){[GUEST]=>ALLOW,[ADMIN]=>ALLOW}@must Login{u.name==bob=>DENY};
```

### 存在しない表への制約は通さない — `UNKNOWN_FUNCTION`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}@must Logout{u.status==SUSPENDED=>DENY};
```

### 述語も制約の条件に使える — `OK`

```sir
@db Order{total:Int!,limit:Int!};@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>REVIEW,[false]=>SHIP}@must Ship{o.total>o.limit=>!SHIP};
```

### 述語の制約に反する表は通さない — `INVARIANT_VIOLATED`

```sir
@db Order{total:Int!,limit:Int!};@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>SHIP,[false]=>SHIP}@must Ship{o.total>o.limit=>!SHIP};
```

### 列挙が増えて AI が誤った行で埋めたとき、制約が止める — `INVARIANT_VIOLATED`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED),[DELETED]=>ALLOW}@must Login{u.status!=ACTIVE=>!ALLOW};
```

### 同じ穴を正しく埋めれば通る — `OK`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED),[DELETED]=>DENY(ERR_DELETED)}@must Login{u.status!=ACTIVE=>!ALLOW};
```

## 評価

### 最も具体的な行が勝つ — `Login(u.role=ADMIN,u.status=SUSPENDED) = ALLOW`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}
```

### 広い行は具体的な行に負ける — `Login(u.role=GUEST,u.status=SUSPENDED) = DENY(ERR_SUSPENDED)`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}
```

### 行の順序を入れ替えても答えは変わらない — `Login(u.role=ADMIN,u.status=SUSPENDED) = ALLOW`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[*,ACTIVE]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[ADMIN,SUSPENDED]=>ALLOW,[ADMIN,*]=>ALLOW}
```

### 述語はランタイムが評価する（渡すのはフィールドの値） — `Ship(o.total=500,o.limit=100) = REVIEW`

```sir
@db Order{total:Int!,limit:Int!};@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>REVIEW,[false]=>SHIP}
```

### 同じ表でも値が変われば結果が変わる — `Ship(o.total=10,o.limit=100) = SHIP`

```sir
@db Order{total:Int!,limit:Int!};@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>REVIEW,[false]=>SHIP}
```

### 渡されていない値は推測しない — `Login(u.role=ADMIN) = MISSING_BINDING`

```sir
@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.role,u.status){[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}
```

### 宣言されていない表は呼べない — `Logout(u.status=ACTIVE) = UNKNOWN_FUNCTION`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY}
```

## 受理される形

### 軸1つ、全部の値を書いた表 — `OK`

```sir
@db User{status:Enum[ACTIVE,SUSPENDED]!};@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}
```

### 軸を持たない `@db` だけの宣言 — `OK`

```sir
@db User{id:ID!,name:Str,age:Int!,active:Bool!,seen:Time!};
```

### 3軸（Bool・述語・列挙）の混在 — `OK`

```sir
@db Order{total:Int!,limit:Int!,paid:Bool!,region:Enum[JP,US]!};@fn Ship(o:Order)->Res@table(o.paid,o.total>o.limit,o.region){[false,*,*]=>HOLD(ERR_UNPAID),[true,true,*]=>REVIEW(ERR_OVER_LIMIT),[true,false,JP]=>SHIP(JP_COURIER),[true,false,US]=>SHIP(US_COURIER)}
```
