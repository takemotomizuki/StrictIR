//! End-to-end tests over the real binary.
//!
//! The exit code is the part of the interface a pipeline depends on, and it is
//! the part unit tests cannot reach, so these run the compiled binary.

use std::io::Write;
use std::process::{Command, Output};

const BIN: &str = env!("CARGO_BIN_EXE_strictir");

const LOGIN: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}";

/// Write a source file with no trailing newline, as REQ-SYN-001 requires.
fn source_file(name: &str, contents: &str) -> std::path::PathBuf {
    let path = std::env::temp_dir().join(format!("strictir-test-{name}.sir"));
    let mut file = std::fs::File::create(&path).expect("create");
    file.write_all(contents.as_bytes()).expect("write");
    path
}

fn run(args: &[&str]) -> Output {
    Command::new(BIN).args(args).output().expect("run strictir")
}

fn stdout(output: &Output) -> String {
    String::from_utf8_lossy(&output.stdout).to_string()
}

fn code(output: &Output) -> i32 {
    output.status.code().unwrap_or(-1)
}

#[test]
fn a_valid_table_is_accepted() {
    let path = source_file("valid", LOGIN);
    let out = run(&["check", path.to_str().unwrap()]);
    assert_eq!(code(&out), 0, "{}", String::from_utf8_lossy(&out.stderr));
}

#[test]
fn an_incomplete_table_is_rejected() {
    let path = source_file(
        "incomplete",
        "@db U{r:Enum[A,B]!,s:Enum[X,Y]!};@fn F(u:U)->R@table(u.r,u.s){[A,*]=>OK}",
    );
    let out = run(&["check", path.to_str().unwrap(), "--json"]);
    assert_eq!(code(&out), 1);
    let json = stdout(&out);
    assert!(json.contains(r#""error_code":"MATRIX_INCOMPLETE""#), "{json}");
    assert!(json.contains(r#""missing_patterns":["[B, X]","[B, Y]"]"#), "{json}");
    assert!(json.contains(r#""fix":"#), "{json}");
}

#[test]
fn a_usage_error_is_distinguishable_from_a_rejection() {
    assert_eq!(code(&run(&["bogus"])), 2);
    assert_eq!(code(&run(&[])), 2);
}

#[test]
fn a_trailing_newline_is_rejected_unless_allowed() {
    let path = source_file("newline", "@db U{a:ID!};\n");
    assert_eq!(code(&run(&["check", path.to_str().unwrap()])), 1);
    assert_eq!(
        code(&run(&["check", path.to_str().unwrap(), "--allow-trailing-newline"])),
        0
    );
}

#[test]
fn evaluation_picks_the_most_specific_row() {
    let path = source_file("eval", LOGIN);
    let file = path.to_str().unwrap();
    let admin = run(&["eval", file, "Login", "u.role=ADMIN", "u.status=SUSPENDED"]);
    assert_eq!(stdout(&admin).trim(), "ALLOW");
    let guest = run(&["eval", file, "Login", "u.role=GUEST", "u.status=SUSPENDED"]);
    assert_eq!(stdout(&guest).trim(), "DENY(ERR_SUSPENDED)");
}

#[test]
fn evaluation_refuses_a_rejected_program() {
    let path = source_file(
        "eval-rejected",
        "@db U{r:Enum[A,B]!};@fn F(u:U)->R@table(u.r){[A]=>OK}",
    );
    let out = run(&["eval", path.to_str().unwrap(), "F", "u.r=A"]);
    assert_eq!(code(&out), 1, "a rejected table must not evaluate");
}

#[test]
fn expand_recovers_the_exhaustive_table() {
    let path = source_file("expand", LOGIN);
    let out = run(&["expand", path.to_str().unwrap()]);
    assert_eq!(code(&out), 0);
    let text = stdout(&out);
    let rows: Vec<String> = text
        .lines()
        .map(|l| l.split_whitespace().collect::<Vec<_>>().join(" "))
        .collect();
    // Four sparse rows describe four combinations; all of them are shown.
    assert!(rows.contains(&"GUEST ACTIVE ALLOW".to_string()), "{text}");
    assert!(rows.contains(&"GUEST SUSPENDED DENY(ERR_SUSPENDED)".to_string()), "{text}");
    assert!(rows.contains(&"ADMIN ACTIVE ALLOW".to_string()), "{text}");
    assert!(rows.contains(&"ADMIN SUSPENDED ALLOW".to_string()), "{text}");
}

#[test]
fn fmt_prints_canonical_source_on_stdout() {
    let path = source_file("fmt", "@db U { x : ID ! } ;");
    let out = run(&["fmt", path.to_str().unwrap()]);
    assert_eq!(stdout(&out).trim(), "@db U{x:ID!};");
}

#[test]
fn fmt_does_not_rewrite_the_file() {
    // REQ-VIEW-003: the prettified form is display only.
    let original = "@db U { x : ID ! } ;";
    let path = source_file("fmt-readonly", original);
    run(&["fmt", path.to_str().unwrap()]);
    assert_eq!(std::fs::read_to_string(&path).unwrap(), original);
}

#[test]
fn json_output_carries_the_canonical_source_on_success() {
    let path = source_file("json-ok", LOGIN);
    let out = run(&["check", path.to_str().unwrap(), "--json"]);
    let json = stdout(&out);
    assert!(json.contains(r#""status":"OK""#), "{json}");
    assert!(json.contains(r#""source":"@db User{"#), "{json}");
}

#[test]
fn a_catch_all_row_is_reported_with_its_remedy() {
    let path = source_file(
        "catchall",
        "@db U{r:Enum[A,B]!,s:Enum[X,Y]!};@fn F(u:U)->R@table(u.r,u.s){[*,*]=>OK}",
    );
    let out = run(&["check", path.to_str().unwrap(), "--json"]);
    assert_eq!(code(&out), 1);
    assert!(stdout(&out).contains("CATCH_ALL_NOT_ALLOWED"));
}

#[test]
fn ambiguity_between_equally_specific_rows_is_reported() {
    let path = source_file(
        "ambiguous",
        "@db U{r:Enum[A,B]!,s:Enum[X,Y]!};\
@fn F(u:U)->R@table(u.r,u.s){[A,*]=>OK,[*,X]=>NG,[*,Y]=>OK}",
    );
    let out = run(&["check", path.to_str().unwrap(), "--json"]);
    assert_eq!(code(&out), 1);
    assert!(stdout(&out).contains("AMBIGUOUS_TABLE_ROW"));
}
