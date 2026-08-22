//! Runs `docs/CASES.md`, which is both the requirement and the test.
//!
//! Redundancy is worth keeping only when the two copies fail differently. A
//! Rust test asserting the diagnostic name that the code it was written beside
//! pushes is not a second opinion; it is a transcription, and it stays green
//! when the understanding behind both is wrong. A case here is a different
//! kind of statement: the document *declares* an input and the result it
//! demands, and the checker *derives* one. Those disagree when either is
//! wrong, which is what a double check is for -- and unlike Rust, a human can
//! read the document and say whether the demand is the right one.
//!
//! So this file holds no judgement. It parses, runs, compares. Every decision
//! about what the language should do lives in `docs/CASES.md`, where it can be
//! read; adding one here would recreate the second copy that says nothing.

use std::path::{Path, PathBuf};

use strictir_core::check::check;
use strictir_core::diag;
use strictir_core::eval::{evaluate, Bindings, Value};
use strictir_core::parser::parse;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(Path::parent)
        .expect("workspace root")
        .to_path_buf()
}

/// One case: what it demands, the program, and where to find it again.
struct Case {
    title: String,
    expect: String,
    source: String,
}

/// The document, read the way it is written.
fn cases(text: &str) -> Vec<Case> {
    let mut cases = Vec::new();
    let mut lines = text.lines().peekable();
    while let Some(line) = lines.next() {
        let Some(heading) = line.strip_prefix("### ") else {
            continue;
        };
        // `### what it demands — `EXPECT``
        let Some((title, expect)) = heading.rsplit_once(" — ") else {
            panic!("case heading has no expectation after ' — ': {heading}");
        };
        let expect = expect.trim().trim_matches('`').to_string();

        let mut source = String::new();
        let mut inside = false;
        for line in lines.by_ref() {
            if line.trim_start().starts_with("```") {
                if inside {
                    break;
                }
                inside = true;
                continue;
            }
            if inside {
                if !source.is_empty() {
                    source.push('\n');
                }
                source.push_str(line);
            }
        }
        assert!(!source.is_empty(), "case {title:?} has no sir block");
        cases.push(Case {
            title: title.to_string(),
            expect,
            source,
        });
    }
    cases
}

/// A `Fn(k=v,...) = X` expectation, taken apart.
struct Evaluation {
    function: String,
    bindings: Vec<(String, String)>,
    want: String,
}

/// `Fn(k=v,...) = X` -- the shape `strictir eval` takes on the command line.
fn as_evaluation(expect: &str) -> Option<Evaluation> {
    let (call, want) = expect.split_once(" = ")?;
    let (name, rest) = call.split_once('(')?;
    let arguments = rest.strip_suffix(')')?;
    let bindings = if arguments.is_empty() {
        Vec::new()
    } else {
        arguments
            .split(',')
            .map(|pair| {
                let (key, value) = pair
                    .split_once('=')
                    .unwrap_or_else(|| panic!("{pair:?} is not key=value"));
                (key.trim().to_string(), value.trim().to_string())
            })
            .collect()
    };
    Some(Evaluation {
        function: name.to_string(),
        bindings,
        want: want.trim().to_string(),
    })
}

#[test]
fn every_case_behaves_as_the_document_demands() {
    let text = std::fs::read_to_string(repo().join("docs/CASES.md")).expect("docs/CASES.md");
    let cases = cases(&text);
    assert!(cases.len() >= 30, "only {} cases found", cases.len());

    for case in &cases {
        let context = format!("{}\n  {}", case.title, case.source);

        // An evaluation case has to be accepted first; a rejected program
        // never reaches a host.
        if let Some(evaluation) = as_evaluation(&case.expect) {
            let program = parse(&case.source, false)
                .unwrap_or_else(|e| panic!("{context}\n  did not parse: {}", e.message));
            let found = check(&program);
            assert!(
                !found.iter().any(strictir_core::Diagnostic::is_error),
                "{context}\n  was rejected before it could be evaluated: {:?}",
                found.iter().map(|d| d.code.name).collect::<Vec<_>>()
            );
            let mut supplied = Bindings::new();
            for (key, value) in &evaluation.bindings {
                supplied.set(key, Value::parse(value));
            }
            match evaluate(&program, &evaluation.function, &supplied) {
                Ok(outcome) => assert_eq!(outcome.text(), evaluation.want, "{context}"),
                Err(diagnostic) => {
                    assert_eq!(diagnostic.code.name, evaluation.want, "{context}")
                }
            }
            continue;
        }

        // Everything else is about what the checker says, and a program that
        // does not parse is a rejection with a code like any other.
        let reported: Vec<&'static str> = match parse(&case.source, false) {
            Ok(program) => check(&program).iter().map(|d| d.code.name).collect(),
            Err(diagnostic) => vec![diagnostic.code.name],
        };

        if case.expect == "OK" {
            assert!(
                reported.is_empty(),
                "{context}\n  should be accepted with nothing to say, got {reported:?}"
            );
            continue;
        }

        assert!(
            reported.contains(&case.expect.as_str()),
            "{context}\n  should report {}, got {reported:?}",
            case.expect
        );
    }
}

#[test]
fn every_diagnostic_has_a_case_showing_it() {
    // A code with no case is a failure nobody has ever seen the tool produce,
    // and its message and fix text are then unverified prose.
    let text = std::fs::read_to_string(repo().join("docs/CASES.md")).expect("docs/CASES.md");
    let demanded: Vec<String> = cases(&text)
        .into_iter()
        .map(|case| match as_evaluation(&case.expect) {
            Some(evaluation) => evaluation.want,
            None => case.expect,
        })
        .collect();

    let missing: Vec<&str> = diag::ALL
        .iter()
        .map(|code| code.name)
        .filter(|name| !demanded.iter().any(|d| d == name))
        .collect();
    assert!(
        missing.is_empty(),
        "docs/CASES.md shows no example of {missing:?}. Add one there rather \
         than a test here: a diagnostic nobody can see an example of is prose."
    );
}

#[test]
fn the_document_demands_nothing_that_does_not_exist() {
    let text = std::fs::read_to_string(repo().join("docs/CASES.md")).expect("docs/CASES.md");
    for case in cases(&text) {
        let expect = match as_evaluation(&case.expect) {
            Some(evaluation) => evaluation.want,
            None => case.expect.clone(),
        };
        // Outcomes are values, not codes; only SHOUTING_CASE names are checked.
        let looks_like_a_code = expect
            .chars()
            .all(|c| c.is_ascii_uppercase() || c == '_' || c.is_ascii_digit())
            && expect.contains('_');
        if !looks_like_a_code || expect == "OK" {
            continue;
        }
        assert!(
            diag::ALL.iter().any(|code| code.name == expect),
            "{} demands {expect}, which the checker cannot produce",
            case.title
        );
    }
}

#[test]
fn the_requirements_it_has_not_met_are_listed_rather_than_forgotten() {
    // docs/REQUIREMENTS.md is the one document here nobody generated. Dropping
    // one of its requirements has to be an edit somebody makes, not a silence.
    let requirements =
        std::fs::read_to_string(repo().join("docs/REQUIREMENTS.md")).expect("REQUIREMENTS.md");
    let cases_md = std::fs::read_to_string(repo().join("docs/CASES.md")).expect("CASES.md");

    let ids = |text: &str| -> Vec<String> {
        let mut found: Vec<String> = Vec::new();
        for (index, _) in text.match_indices("REQ-") {
            let id: String = text[index..]
                .chars()
                .take_while(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || *c == '-')
                .collect();
            let id = id.trim_end_matches('-').to_string();
            if id.len() > 8 && !found.contains(&id) {
                found.push(id);
            }
        }
        found.sort();
        found
    };

    let declared = ids(&requirements);
    let mut implemented: Vec<String> = Vec::new();
    for entry in [
        "check.rs",
        "diag.rs",
        "lexer.rs",
        "parser.rs",
        "eval.rs",
        "emit.rs",
    ] {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("src")
            .join(entry);
        if let Ok(text) = std::fs::read_to_string(path) {
            for id in ids(&text) {
                if !implemented.contains(&id) {
                    implemented.push(id);
                }
            }
        }
    }

    let block = cases_md
        .split("```unimplemented")
        .nth(1)
        .and_then(|rest| rest.split("```").next())
        .expect("docs/CASES.md has an ```unimplemented block");
    let mut listed: Vec<String> = block.split_whitespace().map(str::to_string).collect();
    listed.sort();

    let mut expected: Vec<String> = declared
        .iter()
        .filter(|id| !implemented.contains(id))
        .cloned()
        .collect();
    expected.sort();

    assert_eq!(
        listed, expected,
        "the list of unmet requirements in docs/CASES.md has drifted.\n\
         Requirements the implementation does not mention: {expected:?}\n\
         Dropping one is a decision; write it down rather than letting it vanish."
    );
}
