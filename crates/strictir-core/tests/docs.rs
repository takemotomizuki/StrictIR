//! Checks that the documentation still describes this implementation.
//!
//! Documentation drift is not a cosmetic problem here. A model repairs its own
//! output from a diagnostic's `fix`, and a reader looks up a code in the spec;
//! if the two sets disagree, one of them is teaching a language that does not
//! exist. So the registry in `diag.rs` is the source of truth and the document
//! is checked against it, never the other way round.

use std::path::{Path, PathBuf};

use strictir_core::diag;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(Path::parent)
        .expect("workspace root")
        .to_path_buf()
}

fn read(relative: &str) -> String {
    let path = repo().join(relative);
    std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {}: {e}", path.display()))
}

/// Every `CODE_NAME` written in backticks in the document.
fn quoted_codes(text: &str) -> Vec<String> {
    let mut found = Vec::new();
    for piece in text.split('`').skip(1).step_by(2) {
        let is_code = !piece.is_empty()
            && piece
                .chars()
                .all(|c| c.is_ascii_uppercase() || c == '_' || c.is_ascii_digit())
            && piece.contains('_');
        if is_code && !found.contains(&piece.to_string()) {
            found.push(piece.to_string());
        }
    }
    found
}

#[test]
fn the_spec_lists_every_diagnostic_code() {
    let spec = read("docs/SPEC.md");
    let missing: Vec<&str> = diag::ALL
        .iter()
        .map(|c| c.name)
        .filter(|name| !spec.contains(name))
        .collect();
    assert!(
        missing.is_empty(),
        "docs/SPEC.md does not mention {missing:?}. A code without documentation \
         is a failure a reader cannot look up."
    );
}

#[test]
fn the_spec_invents_no_diagnostic_code() {
    let spec = read("docs/SPEC.md");
    let unknown: Vec<String> = quoted_codes(&spec)
        .into_iter()
        .filter(|name| !diag::ALL.iter().any(|c| c.name == *name))
        .filter(|name| !name.starts_with("REQ_"))
        .collect();
    assert!(
        unknown.is_empty(),
        "docs/SPEC.md names {unknown:?}, which the checker cannot produce"
    );
}

#[test]
fn every_code_carries_a_remedy() {
    for code in diag::ALL {
        assert!(
            !code.fix.is_empty(),
            "{} has no fix text; the self-correction protocol is what a model \
             repairs its output from",
            code.name
        );
        assert!(
            code.fix.ends_with('.'),
            "{}'s fix should read as a sentence: {:?}",
            code.name,
            code.fix
        );
    }
}

#[test]
fn the_documentation_describes_the_language_that_ships() {
    // The prototype's notation outlived the prototype in prose more than once.
    let gone = ["@matrix", "@invariant", "#T", "transpile", "pip install"];
    for relative in [
        "docs/SPEC.md",
        "docs/GUIDE.md",
        "docs/AI_REFERENCE.md",
        "README.md",
        "CLAUDE.md",
    ] {
        let text = read(relative);
        for needle in gone {
            assert!(
                !text.contains(needle),
                "{relative} still mentions {needle:?}, which the core does not have"
            );
        }
    }
}
