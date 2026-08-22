//! Diagnostics and the self-correction response format.
//!
//! The response shape is designed so a model can repair its own output from the
//! smallest possible read: the primary error is hoisted to the top level, and
//! every code carries a `fix` stating the remedy. A code name alone does not say
//! what to change, and the reader may not have the reference document loaded.
//!
//! JSON is written by hand rather than through a serialization crate. The shape
//! is fixed and tiny, and a language runtime that pulls a dependency tree into
//! every host embedding it is not independent.

use std::fmt::Write as _;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Severity {
    Error,
    Warning,
}

impl Severity {
    pub fn as_str(self) -> &'static str {
        match self {
            Severity::Error => "ERROR",
            Severity::Warning => "WARNING",
        }
    }
}

/// Static description of one diagnostic code.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Code {
    pub name: &'static str,
    pub severity: Severity,
    pub requirement: &'static str,
    pub summary: &'static str,
    /// What to change to clear it. This travels with the error so that acting on
    /// a failure never requires a second document.
    pub fix: &'static str,
}

macro_rules! codes {
    ($($ident:ident => $name:literal, $sev:expr, $req:literal, $sum:literal, $fix:literal;)*) => {
        $(pub const $ident: Code = Code {
            name: $name, severity: $sev, requirement: $req, summary: $sum, fix: $fix,
        };)*
        /// Every code, for documentation generation and drift tests.
        pub const ALL: &[Code] = &[$($ident),*];
    };
}

codes! {
    // Physical syntax (requirements ch. 2.1).
    NEWLINE_NOT_ALLOWED => "NEWLINE_NOT_ALLOWED", Severity::Error, "REQ-SYN-001",
        "Source contains a newline; StrictIR is a single-line stream.",
        "Emit the whole program on one line; join declarations with ';'.";
    COMMENT_NOT_ALLOWED => "COMMENT_NOT_ALLOWED", Severity::Error, "REQ-SYN-002",
        "Comment syntax does not exist in StrictIR.",
        "Delete the comment. Readable names belong in a dictionary, not the source.";
    NON_ASCII_CHARACTER => "NON_ASCII_CHARACTER", Severity::Error, "REQ-SYN-004",
        "Source must be ASCII only.",
        "Rename using ASCII letters, digits and underscore.";
    INVALID_CHARACTER => "INVALID_CHARACTER", Severity::Error, "REQ-SYN-003",
        "Character is not part of the StrictIR alphabet.",
        "Remove the character; the token table lists the whole alphabet.";
    UNEXPECTED_TOKEN => "UNEXPECTED_TOKEN", Severity::Error, "REQ-SYN-003",
        "Token is not valid at this position.",
        "Check the construct against the grammar; 'expected' names what was required.";
    UNEXPECTED_EOF => "UNEXPECTED_EOF", Severity::Error, "REQ-SYN-003",
        "Source ended while a construct was still open.",
        "Close every brace, bracket and parenthesis that is still open.";

    // Declarations.
    DUPLICATE_SYMBOL => "DUPLICATE_SYMBOL", Severity::Error, "REQ-SYN-003",
        "A symbol with this name is already declared.",
        "Rename one of the two declarations.";
    UNKNOWN_FIELD => "UNKNOWN_FIELD", Severity::Error, "REQ-SYN-003",
        "Field is not declared on this entity.",
        "Correct the field name, or declare it in the entity.";
    UNDECLARED_ENUM_VALUE => "UNDECLARED_ENUM_VALUE", Severity::Error, "REQ-SYN-003",
        "Value is not in the field's declared Enum.",
        "Correct the value, or add it to the Enum in the @db declaration.";
    UNKNOWN_TYPE => "UNKNOWN_TYPE", Severity::Error, "REQ-SYN-003",
        "Type names neither a builtin nor a declared entity.",
        "Use ID, Int, Str, Bool, Time, Enum[...] or a declared @db entity.";

    // Table completeness (requirements ch. 3.1, REQ-VAL-002).
    MATRIX_INCOMPLETE => "MATRIX_INCOMPLETE", Severity::Error, "REQ-VAL-002",
        "Some combination of axis values is not covered by any row.",
        "Add a row covering each combination in 'missing_patterns'.";
    AMBIGUOUS_TABLE_ROW => "AMBIGUOUS_TABLE_ROW", Severity::Error, "REQ-VAL-002",
        "Two equally specific rows give different outcomes for the same combination.",
        "Add an explicit row for the overlapping combination.";
    CATCH_ALL_NOT_ALLOWED => "CATCH_ALL_NOT_ALLOWED", Severity::Error, "REQ-VAL-002",
        "A row of all wildcards would hide which cases were considered.",
        "State coverage per axis instead of a blanket default.";
    WARN_DEAD_ROW => "WARN_DEAD_ROW", Severity::Warning, "REQ-VAL-002",
        "Row is fully shadowed by more specific rows and can never apply.",
        "Delete the row, or make it more specific than the rows covering it.";
    TABLE_ARITY_MISMATCH => "TABLE_ARITY_MISMATCH", Severity::Error, "REQ-VAL-002",
        "Row has a different number of cells than the table has axes.",
        "Give every row one cell per axis, using '*' where the axis does not matter.";
    TABLE_TOO_LARGE => "TABLE_TOO_LARGE", Severity::Error, "REQ-VAL-002",
        "The axis domains multiply out to more combinations than can be checked.",
        "Split the decision into several tables with fewer or narrower axes.";
    AXIS_NOT_FINITE => "AXIS_NOT_FINITE", Severity::Error, "REQ-VAL-002",
        "Axis has no finite set of values, so coverage cannot be checked.",
        "Use an enum field, or a predicate such as 'o.total>o.limit' which is true or false.";

    // Constraints (requirements ch. 3.1, REQ-VAL-004). These are the author's
    // half of the program: the table says what is decided, `@must` says what
    // any correct table has to do. A model repairing a table must not be able
    // to repair it past one of these.
    INVARIANT_VIOLATED => "INVARIANT_VIOLATED", Severity::Error, "REQ-VAL-004",
        "The table decides a case in a way an @must forbids.",
        "Change the row for the reported combination. Never weaken the @must to fit the table.";
    VACUOUS_CONSTRAINT => "VACUOUS_CONSTRAINT", Severity::Error, "REQ-VAL-004",
        "The constraint cannot fail for any combination, so it guards nothing.",
        "Check the spelling of the values and the outcome; a guard that cannot fire is not a guard.";
    CONSTRAINT_NOT_CHECKABLE => "CONSTRAINT_NOT_CHECKABLE", Severity::Error, "REQ-VAL-004",
        "The constraint reads something that is not an axis of the table.",
        "Write the condition in terms of the table's axes, or add the field as an axis.";

    // Evaluation. These reach a host embedding the runtime, where the remedy is
    // to change the call rather than the program, so they carry their own fix.
    UNKNOWN_FUNCTION => "UNKNOWN_FUNCTION", Severity::Error, "REQ-VAL-002",
        "No table with this name is declared in the program.",
        "Call one of the names the program declares with @fn.";
    MISSING_BINDING => "MISSING_BINDING", Severity::Error, "REQ-VAL-002",
        "Evaluation needs a value the caller did not supply.",
        "Pass a value for every field the axes read, including inside predicates.";
}

/// Result of a stage that stops at the first problem.
///
/// The diagnostic is boxed because it is large relative to the success value,
/// and lexing and parsing return it on every call.
pub type DiagResult<T> = Result<T, Box<Diagnostic>>;

/// One diagnostic, positioned in the single-line source.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Diagnostic {
    pub code: Code,
    pub message: String,
    pub target: String,
    /// Byte offset; the source is one line, so the column is `offset + 1`.
    pub offset: Option<usize>,
    /// Extra structured payload, as already-encoded JSON values.
    pub details: Vec<(String, String)>,
}

impl Diagnostic {
    pub fn new(code: Code, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
            target: String::new(),
            offset: None,
            details: Vec::new(),
        }
    }

    pub fn at(mut self, offset: usize) -> Self {
        self.offset = Some(offset);
        self
    }

    pub fn target(mut self, target: impl Into<String>) -> Self {
        self.target = target.into();
        self
    }

    /// Attach a JSON string value.
    pub fn detail(mut self, key: &str, value: &str) -> Self {
        self.details.push((key.to_string(), json_string(value)));
        self
    }

    /// Attach an already-encoded JSON value (array, number, object).
    pub fn detail_raw(mut self, key: &str, json: String) -> Self {
        self.details.push((key.to_string(), json));
        self
    }

    pub fn is_error(&self) -> bool {
        self.code.severity == Severity::Error
    }

    fn write_json(&self, out: &mut String) {
        let key = if self.is_error() {
            "error_code"
        } else {
            "warning_code"
        };
        let _ = write!(
            out,
            "{{{}:{}",
            json_string(key),
            json_string(self.code.name)
        );
        let _ = write!(
            out,
            ",{}:{}",
            json_string("requirement"),
            json_string(self.code.requirement)
        );
        let _ = write!(
            out,
            ",{}:{}",
            json_string("target_symbol"),
            json_string(&self.target)
        );
        let _ = write!(out, ",{}:{{", json_string("details"));
        for (i, (k, v)) in self.details.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            let _ = write!(out, "{}:{}", json_string(k), v);
        }
        if !self.details.is_empty() {
            out.push(',');
        }
        let _ = write!(
            out,
            "{}:{}}}",
            json_string("message"),
            json_string(&self.message)
        );
        let _ = write!(
            out,
            ",{}:{}",
            json_string("fix"),
            json_string(self.code.fix)
        );
        if let Some(offset) = self.offset {
            let _ = write!(out, ",{}:{}", json_string("column"), offset + 1);
        }
        out.push('}');
    }
}

/// The compile response from requirements ch. 6.1.
///
/// The first error is promoted to the top level in exactly the shape the
/// requirements specify, so a model repairing its own output can act on the
/// response without walking a list. Everything else follows underneath.
pub fn response_json(diagnostics: &[Diagnostic], source: Option<&str>) -> String {
    let errors: Vec<&Diagnostic> = diagnostics.iter().filter(|d| d.is_error()).collect();
    let warnings: Vec<&Diagnostic> = diagnostics.iter().filter(|d| !d.is_error()).collect();

    let mut out = String::from("{");
    match errors.first() {
        Some(primary) => {
            let _ = write!(
                out,
                "{}:{}",
                json_string("status"),
                json_string("COMPILE_ERROR")
            );
            let _ = write!(
                out,
                ",{}:{}",
                json_string("error_code"),
                json_string(primary.code.name)
            );
            let _ = write!(
                out,
                ",{}:{}",
                json_string("target_symbol"),
                json_string(&primary.target)
            );
            let _ = write!(out, ",{}:{{", json_string("details"));
            for (k, v) in &primary.details {
                let _ = write!(out, "{}:{},", json_string(k), v);
            }
            let _ = write!(
                out,
                "{}:{}}}",
                json_string("message"),
                json_string(&primary.message)
            );
            let _ = write!(
                out,
                ",{}:{}",
                json_string("fix"),
                json_string(primary.code.fix)
            );
        }
        None => {
            let _ = write!(out, "{}:{}", json_string("status"), json_string("OK"));
        }
    }

    let _ = write!(out, ",{}:", json_string("errors"));
    write_array(&mut out, &errors);
    let _ = write!(out, ",{}:", json_string("warnings"));
    write_array(&mut out, &warnings);

    if let Some(src) = source {
        let _ = write!(out, ",{}:{}", json_string("source"), json_string(src));
    }
    out.push('}');
    out
}

fn write_array(out: &mut String, items: &[&Diagnostic]) {
    out.push('[');
    for (i, d) in items.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        d.write_json(out);
    }
    out.push(']');
}

/// Encode a JSON string. Non-ASCII cannot reach here from source (REQ-SYN-004),
/// but messages may carry it, so escape by code unit rather than assuming ASCII.
pub fn json_string(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Encode a list of strings as a JSON array.
pub fn json_array<S: AsRef<str>>(items: &[S]) -> String {
    let mut out = String::from("[");
    for (i, item) in items.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(&json_string(item.as_ref()));
    }
    out.push(']');
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ok_response_when_nothing_is_wrong() {
        let json = response_json(&[], None);
        assert!(json.contains(r#""status":"OK""#));
        assert!(json.contains(r#""errors":[]"#));
    }

    #[test]
    fn primary_error_is_hoisted_to_the_top_level() {
        let d = Diagnostic::new(MATRIX_INCOMPLETE, "two combinations are uncovered")
            .target("Login")
            .detail_raw("missing_patterns", json_array(&["[ADMIN, ACTIVE]"]));
        let json = response_json(&[d], None);
        assert!(json.contains(r#""status":"COMPILE_ERROR""#));
        assert!(json.contains(r#""error_code":"MATRIX_INCOMPLETE""#));
        assert!(json.contains(r#""target_symbol":"Login""#));
        assert!(json.contains(r#""missing_patterns":["[ADMIN, ACTIVE]"]"#));
    }

    #[test]
    fn every_error_carries_its_remedy() {
        let d = Diagnostic::new(CATCH_ALL_NOT_ALLOWED, "x");
        let json = response_json(&[d], None);
        assert!(json.contains(r#""fix":"State coverage per axis"#));
    }

    #[test]
    fn warnings_do_not_make_the_status_an_error() {
        let d = Diagnostic::new(WARN_DEAD_ROW, "row 3 can never apply");
        let json = response_json(&[d], None);
        assert!(json.contains(r#""status":"OK""#));
        assert!(json.contains(r#""warning_code":"WARN_DEAD_ROW""#));
    }

    #[test]
    fn offsets_are_reported_as_one_based_columns() {
        let d = Diagnostic::new(NEWLINE_NOT_ALLOWED, "x").at(13);
        let json = response_json(&[d], None);
        assert!(json.contains(r#""column":14"#));
    }

    #[test]
    fn strings_are_escaped() {
        assert_eq!(json_string("a\"b\\c"), r#""a\"b\\c""#);
        assert_eq!(json_string("line\nbreak"), r#""line\nbreak""#);
    }

    #[test]
    fn every_code_has_a_remedy_and_a_requirement() {
        for code in ALL {
            assert!(!code.fix.is_empty(), "{} has no fix", code.name);
            assert!(
                code.fix.ends_with('.'),
                "{} fix is not a sentence",
                code.name
            );
            assert!(code.requirement.starts_with("REQ-"), "{}", code.name);
        }
    }

    #[test]
    fn warning_codes_are_named_as_warnings() {
        for code in ALL {
            let is_warning = code.severity == Severity::Warning;
            assert_eq!(is_warning, code.name.starts_with("WARN_"), "{}", code.name);
        }
    }
}
