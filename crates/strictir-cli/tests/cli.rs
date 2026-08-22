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
    assert!(
        json.contains(r#""error_code":"MATRIX_INCOMPLETE""#),
        "{json}"
    );
    assert!(
        json.contains(r#""missing_patterns":["[B, X]","[B, Y]"]"#),
        "{json}"
    );
    assert!(json.contains(r#""fix":"#), "{json}");
}

#[test]
fn a_usage_error_is_distinguishable_from_a_rejection() {
    assert_eq!(code(&run(&["bogus"])), 2);
    assert_eq!(code(&run(&[])), 2);
}

#[test]
fn asking_for_help_is_not_a_usage_error() {
    // The README's setup steps run this. A first command that prints to stderr
    // and exits non-zero reads as "the install is broken", and in a script it
    // is broken -- `set -e` stops there.
    for flag in ["--help", "-h"] {
        let out = run(&[flag]);
        assert_eq!(code(&out), 0, "{flag} should succeed");
        assert!(stdout(&out).contains("USAGE:"), "{flag} should use stdout");
        assert!(String::from_utf8_lossy(&out.stderr).is_empty());
    }
}

#[test]
fn a_trailing_newline_is_rejected_unless_allowed() {
    let path = source_file("newline", "@db U{a:ID!};\n");
    assert_eq!(code(&run(&["check", path.to_str().unwrap()])), 1);
    assert_eq!(
        code(&run(&[
            "check",
            path.to_str().unwrap(),
            "--allow-trailing-newline"
        ])),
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
    assert!(
        rows.contains(&"GUEST SUSPENDED DENY(ERR_SUSPENDED)".to_string()),
        "{text}"
    );
    assert!(rows.contains(&"ADMIN ACTIVE ALLOW".to_string()), "{text}");
    assert!(
        rows.contains(&"ADMIN SUSPENDED ALLOW".to_string()),
        "{text}"
    );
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
fn the_reference_is_obtainable_from_the_binary() {
    // A model needs this document in context to write the language at all, so
    // it has to come out of the tool the model already has, not out of a repo.
    let out = run(&["reference"]);
    assert_eq!(code(&out), 0);
    let text = stdout(&out);
    assert!(text.starts_with("# StrictIR"), "{text}");
    assert!(text.contains("@table"), "{text}");
    assert_eq!(text, strictir_core::reference::CORE);
}

#[test]
fn the_reference_matches_the_generated_document() {
    // docs/AI_REFERENCE.md is `strictir reference` redirected into a file. If
    // the two drift, a model reading the repo learns a language the binary
    // does not check.
    let repo = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(std::path::Path::parent)
        .expect("workspace root");
    let doc = std::fs::read_to_string(repo.join("docs/AI_REFERENCE.md"))
        .expect("docs/AI_REFERENCE.md exists");
    assert_eq!(
        doc,
        strictir_core::reference::CORE,
        "regenerate it: strictir reference > docs/AI_REFERENCE.md"
    );
}

#[test]
fn the_guide_shows_what_the_tool_prints() {
    // docs/GUIDE.md teaches by pasting real output, which is the one way that
    // kind of document rots: the tool changes a column or a message, and the
    // guide keeps teaching last month's behaviour to someone who trusts it.
    let repo = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(std::path::Path::parent)
        .expect("workspace root");
    let guide = std::fs::read_to_string(repo.join("docs/GUIDE.md")).expect("docs/GUIDE.md exists");

    let example = |name: &str| {
        repo.join("examples")
            .join(name)
            .to_str()
            .unwrap()
            .to_string()
    };

    // The expanded table, pasted whole.
    let expanded = run(&["expand", &example("login.sir")]);
    assert_eq!(code(&expanded), 0);
    let table = stdout(&expanded);
    assert!(
        guide.contains(table.trim_end()),
        "docs/GUIDE.md no longer shows what `expand examples/login.sir` prints:\n{table}"
    );

    // The diagnostics the guide's argument is built on. Each is what the reader
    // is told to expect, so each has to be what the checker actually says.
    for (file, code_name) in [
        ("err_matrix_incomplete.sir", "MATRIX_INCOMPLETE"),
        ("err_catch_all.sir", "CATCH_ALL_NOT_ALLOWED"),
        ("err_ambiguous.sir", "AMBIGUOUS_TABLE_ROW"),
    ] {
        let out = run(&["check", &example(file)]);
        assert_eq!(code(&out), 1);
        // The message line, without the file-position prefix the guide omits.
        let stderr = String::from_utf8_lossy(&out.stderr).to_string();
        let line = stderr
            .lines()
            .find(|l| l.contains(code_name))
            .unwrap_or_else(|| panic!("{file} no longer reports {code_name}: {stderr}"));
        let message = line
            .split_once(&format!("{code_name}: "))
            .expect("a message follows the code")
            .1;
        assert!(
            guide.contains(message),
            "docs/GUIDE.md quotes a {code_name} message the checker no longer prints.\n\
             now: {message}"
        );
    }
}

#[test]
fn every_example_says_what_it_is_meant_to_say() {
    // An example that stopped compiling teaches the wrong language to whoever
    // reads it next, and nothing else in the suite looks at these files.
    let repo = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(std::path::Path::parent)
        .expect("workspace root");
    let dir = repo.join("examples");
    let mut seen = 0;
    for entry in std::fs::read_dir(&dir).expect("examples/ exists") {
        let path = entry.expect("entry").path();
        if path.extension().and_then(|e| e.to_str()) != Some("sir") {
            continue;
        }
        seen += 1;
        let name = path.file_name().unwrap().to_string_lossy().to_string();
        let bytes = std::fs::read(&path).expect("read example");
        // REQ-SYN-001 is a property of the bytes on disk, not just of the lexer.
        if !name.starts_with("err_newline") {
            assert!(!bytes.ends_with(b"\n"), "{name} ends with a newline");
        }
        let out = run(&["check", path.to_str().unwrap(), "--json"]);
        let expect_rejection = name.starts_with("err_");
        assert_eq!(
            code(&out) == 1,
            expect_rejection,
            "{name}: {}{}",
            stdout(&out),
            String::from_utf8_lossy(&out.stderr)
        );
        if expect_rejection {
            // The file name names the diagnostic it is an example of.
            let expected = name
                .trim_start_matches("err_")
                .trim_end_matches(".sir")
                .to_uppercase();
            assert!(
                stdout(&out).contains(&expected),
                "{name} should report {expected}: {}",
                stdout(&out)
            );
        }
    }
    assert!(seen >= 4, "examples/ has {seen} .sir files");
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
