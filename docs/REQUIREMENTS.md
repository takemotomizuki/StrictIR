# AI専用中間言語（AILang / StrictIR）開発・運用基盤 詳細要件定義書

> 本ファイルは受領した要件定義書の原文（正）である。実装上の解釈・拡張は
> `SPEC.md` / `ENCODINGS.md` 側に記述し、本ファイルは要求の出典として保つ。
>
> **名称について。** 本文書は言語を「AILang」と呼び、表題でのみ「AILang / StrictIR」と
> 併記している。実装側は **StrictIR に統一**した（パッケージ・CLI ともに `strictir`、
> ソース拡張子は `.sir`）。本文中の「AILang」はすべて StrictIR と同一の対象を指す。
> 受領時点の文言を保つため、本文は書き換えていない。

## 1. システム概要と目的

本システムは、AI（LLM）の性能向上時代を見据え、AI間のデータ通信・コード生成における
トークン効率と推論精度を極限まで高めることを目的とする。

人間向けの可読性（インデント・コメント・自然言語）をソースコードから完全に排除し、
**「超高密度記号ストリーム」** として管理する。同時に、コンパイラ層での静的検証によって
「仕様漏れ」「テスト未実装」「前提条件の矛盾」を物理的に 0% にする。

## 2. 言語仕様（AILang Syntax Rules）

### 2.1 物理構文制約（Strict Formatting）

- **REQ-SYN-001（改行の絶対禁止）**: ソースコード内に改行コード（`\n`, `\r\n`）が
  含まれていた場合、コンパイラは処理を実行せず即座に
  `SYNTAX_ERROR: NEWLINE_NOT_ALLOWED` を出力する。
- **REQ-SYN-002（コメントの非存在）**: 言語構文としてコメント用記号（`//`, `#`, `/* */` 等）を
  定義しない。コメント記号が存在した場合は構文エラーとする。
- **REQ-SYN-003（文節区切り）**: すべての文・宣言の終端は `;` または波括弧 `{}` によって解釈する。
- **REQ-SYN-004（言語依存性の排除）**: ソースコード内の識別子・列挙値・エンティティ名は、
  すべて半角英数字およびアスキー記号（ASCII）のみで構成する（マルチバイト文字の禁止）。

### 2.2 構成要素とキーワード

- **データモデル（`@db`）**: 永続化データ構造と型、不変条件（`@invariant`）の定義。
- **ユースケースマトリクス（`@matrix`）**: ロール・状態・アクション・結果の直交表定義。
- **契約宣言（`@pre`, `@post`）**: 関数の事前条件および事後保証の定義。
- **分岐とテスト（`?`, `#T`）**: 処理分岐ノードと、それに対応するテストアサーション。

## 3. コンパイラおよび検証ゲートキーパー要件

コンパイラは、コードの構文チェックだけでなく「仕様の完全性」を検証するゲートキーパーとして
機能する。判定ルールは **「厳格なエラー（Compile Error）」** と
**「自動補正を伴う警告（Warning & Auto-inject）」** に明確に分類する。

### 3.1 厳格コンパイルエラー項目（Strict Errors）

以下の条件に該当する場合、コンパイラはビルドを拒否し、AI向けに構造化 JSON エラーを出力する。

- **REQ-VAL-001（Syntax/Formatting Error）**: 改行コード、コメント、または
  マルチバイト文字が検出された場合。
- **REQ-VAL-002（Matrix Uncovered Error）**: `@matrix` で定義された状態と権限の
  全組み合わせパターンのうち、コード内の条件分岐（`?`）で回収されていないパターンが
  存在する場合（`MATRIX_INCOMPLETE`）。
- **REQ-VAL-003（Test Enforcement Error）**: コード内の条件分岐（`?`）の総数に対し、
  テストケースアサーション記号（`#T[...]`）の総数が不足している場合
  （`TEST_ASSERTION_MISMATCH`）。
- **REQ-VAL-004（Invariant Violation Error）**: `@db` に定義された不変条件
  （例: `User.status == DELETED => Session.count == 0`）を破るデータ操作が存在する場合
  （`INVARIANT_VIOLATION`）。
- **REQ-VAL-005（Contract Violation Error）**: 関数の呼び出し元で `@pre`（事前条件）を
  満たすチェックが行われていない場合（`PRE_CONDITION_UNSATISFIED`）。

### 3.2 警告および自動補完項目（Warnings & Auto-inject）

開発効率と AI の生成容易性を損なわないため、非クリティカルな項目はコンパイラが補完する。

- **REQ-VAL-101（TTL Auto-inject）**: 状態定義等で生存期間（TTL）が未定義の場合、
  警告（`WARN_MISSING_TTL`）を出力した上でシステム既定値（例: `ttl:30m`）を自動挿入する。
- **REQ-VAL-102（Fallback Auto-inject）**: 外部通信処理で `@fallback` が未記述の場合、
  警告を出力し汎用エラー返却処理を自動補完する。
- **REQ-VAL-103（Dictionary Missing Warning）**: 人間向け辞書に該当する英語キーが
  未登録の場合、表示（View）層において英語キーのままレンダリングを継続する。

## 4. 動的ビジュアライザ（Human View Engine）要件

本システムはドキュメントファイルを独立して保持・管理（リポジトリへ保存）しない。
すべて AILang の構文木（AST）から、リクエストに応じてオンデマンドで動的レンダリングする。

### 4.1 変換機能要求

- **REQ-VIEW-001（自然言語仕様書レンダリング）**: AILang の `@matrix` や `@pre` / `@post` を、
  外部辞書（`dict.ja.json`）と結合して即座に日本語の要件定義テーブル（HTML/Markdown）へ
  動的変換する。
- **REQ-VIEW-002（ダイアグラムレンダリング）**: 状態（`@state`）や依存関係を解析し、
  Mermaid 形式の状態遷移図やシーケンス図へ即時変換・画面表示する。
- **REQ-VIEW-003（ソースコード整形表示 - Prettify）**: エンジニアがデバッグ目的で
  AILang 自身を閲覧する場合に限り、`;` や `{}` を基準として適切な改行とインデントを付与して
  画面表示する（ファイルへは書き戻さない）。

## 5. ターゲットコード生成（Transpiler）要件

- **REQ-TRP-001（ターゲット言語出力）**: 検証を 100% 通過した AILang コードを、
  指定されたターゲット言語（Python, TypeScript, Rust 等）の構文へトランスパイルする。
- **REQ-TRP-002（契約の実行コード化）**: AILang 内の `@pre` / `@post` 条件は、
  ターゲット言語におけるランタイムアサーション（またはスキーマバリデーション）の
  コードとして自動出力する。
- **REQ-TRP-003（ドキュメントコメント展開）**: 人間向けビュー用の辞書データを参照し、
  トランスパイル後のコードに綺麗な JSDoc / Docstring コメントを自動挿入する。

## 6. AI自己修正プロトコル（Self-Correction Protocol）

コンパイルエラー発生時、AI が最小のトークンで修正コードを再出力できるよう、
エラーレスポンス構造を規定する。

### 6.1 エラー出力レスポンスフォーマット（JSON）

```json
{
  "status": "COMPILE_ERROR",
  "error_code": "MATRIX_INCOMPLETE",
  "target_symbol": "AuthMatrix",
  "details": {
    "missing_patterns": [
      "[CUSTOMER, SUSPENDED, LOGIN]"
    ],
    "message": "The state pattern [CUSTOMER, SUSPENDED] is defined in @matrix but missing in function conditional branch."
  }
}
```

## 7. コンパイラ判定サマリ

| 検査対象 | 判定結果 | コンパイラの動作 |
|---|---|---|
| 改行・コメントの混入 | **ERROR** | 即時ビルド拒否（`SYNTAX_ERROR`） |
| 要件マトリクスの未網羅 | **ERROR** | 即時ビルド拒否（`MATRIX_INCOMPLETE`） |
| 分岐数 ≠ テスト（`#T`）数 | **ERROR** | 即時ビルド拒否（`TEST_ASSERTION_MISMATCH`） |
| 事前条件/不変条件の破綻 | **ERROR** | 即時ビルド拒否（`INVARIANT_VIOLATION`） |
| TTL・タイムアウト未指定 | **WARNING** | システムデフォルト値を自動挿入して続行 |
| フォールバック処理未指定 | **WARNING** | 標準エラーハンドラを自動挿入して続行 |

## 8. AILang ソースデータ記述例（完全1行ストリーム）

AI間・コンパイラ間において保存・伝送される最終データ形態。

```
@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};@invariant User.status==DELETED=>Session.count==0;@matrix AuthMatrix{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY(ERR_SUSPENDED)};@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}
```
