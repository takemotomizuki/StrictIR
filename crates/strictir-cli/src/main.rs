//! The StrictIR command line.
//!
//! Exit codes are meant to be useful in a pipeline: 0 when the program is
//! acceptable, 1 when the checker rejected it, 2 for a usage problem. Every
//! command that needs a valid program checks first and refuses to work on a
//! rejected one, so a broken table cannot reach an evaluation or a review.
//!
//! Argument parsing is written by hand. The surface is five commands and two
//! flags, and the core crate has no dependencies; adding one here just to read
//! `argv` would undo that for anyone vendoring the workspace.

use std::process::ExitCode;

use strictir_core::ast::Program;
use strictir_core::check::{check, resolve_axes};
use strictir_core::diag::{response_json, Diagnostic};
use strictir_core::emit::{expand_text, prettify, render};
use strictir_core::eval::{evaluate, Bindings, Value};
use strictir_core::parser::parse;
use strictir_core::reference;

const USAGE: &str = "\
strictir - a decision-table language

USAGE:
    strictir check  FILE [--json]
    strictir eval   FILE FUNCTION KEY=VALUE... [--json]
    strictir expand FILE [FUNCTION]
    strictir fmt    FILE
    strictir reference

COMMANDS:
    check      Validate the tables: coverage, ambiguity, dead rows, references.
    eval       Evaluate one function against field values.
    expand     Print the full decision for every combination of the axes.
    fmt        Print the canonical single-line source (never written back).
    reference  Print the document a model reads to write StrictIR.

OPTIONS:
    --json                     Emit the ch.6 self-correction response.
    --allow-trailing-newline   Tolerate one newline at end of file.

EXIT CODES:
    0 accepted    1 rejected    2 usage error
";

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // Asking for help is not a usage error: it goes to stdout and succeeds, so
    // that `strictir --help | less` works and a setup script does not stop here.
    if args.iter().any(|a| a == "-h" || a == "--help") {
        print!("{USAGE}");
        return ExitCode::SUCCESS;
    }
    match run(&args) {
        Ok(code) => code,
        Err(message) => {
            eprintln!("strictir: {message}");
            eprintln!();
            eprint!("{USAGE}");
            ExitCode::from(2)
        }
    }
}

struct Flags {
    json: bool,
    allow_trailing_newline: bool,
}

/// Split flags from positional arguments so they may appear in any order.
fn split_flags(args: &[String]) -> Result<(Vec<String>, Flags), String> {
    let mut positional = Vec::new();
    let mut flags = Flags {
        json: false,
        allow_trailing_newline: false,
    };
    for arg in args {
        match arg.as_str() {
            "--json" => flags.json = true,
            "--allow-trailing-newline" => flags.allow_trailing_newline = true,
            // -h/--help never reaches here; main answers it before dispatching.
            other if other.starts_with("--") => return Err(format!("unknown option {other:?}")),
            other => positional.push(other.to_string()),
        }
    }
    Ok((positional, flags))
}

fn run(args: &[String]) -> Result<ExitCode, String> {
    let (positional, flags) = split_flags(args)?;
    let Some(command) = positional.first() else {
        return Err("no command given".to_string());
    };
    let rest = &positional[1..];

    match command.as_str() {
        "check" => cmd_check(rest, &flags),
        "eval" => cmd_eval(rest, &flags),
        "expand" => cmd_expand(rest, &flags),
        "fmt" => cmd_fmt(rest, &flags),
        "reference" => cmd_reference(rest),
        other => Err(format!("unknown command {other:?}")),
    }
}

/// Read, parse and check a file. Returns the program only when it is accepted.
fn load(path: &str, flags: &Flags) -> Result<Result<Program, Vec<Diagnostic>>, String> {
    let source = std::fs::read_to_string(path).map_err(|e| format!("cannot read {path}: {e}"))?;
    match parse(&source, flags.allow_trailing_newline) {
        Err(diagnostic) => Ok(Err(vec![*diagnostic])),
        Ok(program) => {
            let found = check(&program);
            if found.iter().any(Diagnostic::is_error) {
                Ok(Err(found))
            } else {
                report_warnings(&found, flags);
                Ok(Ok(program))
            }
        }
    }
}

fn report_warnings(found: &[Diagnostic], flags: &Flags) {
    if flags.json {
        return;
    }
    for d in found.iter().filter(|d| !d.is_error()) {
        eprintln!("warning: {}: {}", d.code.name, d.message);
    }
}

fn reject(found: &[Diagnostic], flags: &Flags) -> ExitCode {
    if flags.json {
        println!("{}", response_json(found, None));
    } else {
        for d in found {
            let column = d.offset.map(|o| format!(":{}", o + 1)).unwrap_or_default();
            let kind = if d.is_error() { "error" } else { "warning" };
            eprintln!("{kind}{column}: {}: {}", d.code.name, d.message);
            if d.is_error() {
                eprintln!("  fix: {}", d.code.fix);
            }
        }
    }
    ExitCode::from(1)
}

fn cmd_check(args: &[String], flags: &Flags) -> Result<ExitCode, String> {
    let [path] = args else {
        return Err("check takes exactly one FILE".to_string());
    };
    match load(path, flags)? {
        Err(found) => Ok(reject(&found, flags)),
        Ok(program) => {
            if flags.json {
                println!("{}", response_json(&[], Some(&render(&program))));
            } else {
                let tables = program.functions.len();
                eprintln!("OK: {path} accepted ({tables} table(s))");
            }
            Ok(ExitCode::SUCCESS)
        }
    }
}

fn cmd_eval(args: &[String], flags: &Flags) -> Result<ExitCode, String> {
    let Some((path, rest)) = args.split_first() else {
        return Err("eval takes FILE FUNCTION KEY=VALUE...".to_string());
    };
    let Some((function, pairs)) = rest.split_first() else {
        return Err("eval needs a FUNCTION name".to_string());
    };

    let program = match load(path, flags)? {
        Err(found) => return Ok(reject(&found, flags)),
        Ok(program) => program,
    };

    let mut bindings = Bindings::new();
    for pair in pairs {
        let Some((key, value)) = pair.split_once('=') else {
            return Err(format!("{pair:?} is not KEY=VALUE"));
        };
        bindings.set(key, Value::parse(value));
    }

    match evaluate(&program, function, &bindings) {
        Ok(outcome) => {
            println!("{}", outcome.text());
            Ok(ExitCode::SUCCESS)
        }
        Err(diagnostic) => Ok(reject(&[*diagnostic], flags)),
    }
}

fn cmd_expand(args: &[String], flags: &Flags) -> Result<ExitCode, String> {
    let Some((path, rest)) = args.split_first() else {
        return Err("expand takes FILE [FUNCTION]".to_string());
    };
    let program = match load(path, flags)? {
        Err(found) => return Ok(reject(&found, flags)),
        Ok(program) => program,
    };

    let wanted = rest.first();
    let mut printed = false;
    for function in &program.functions {
        if let Some(name) = wanted {
            if function.name != *name {
                continue;
            }
        }
        let Some(resolved) = resolve_axes(&program, function, &mut Vec::new()) else {
            continue;
        };
        if printed {
            println!();
        }
        println!("{}:", function.name);
        print!("{}", expand_text(function, &resolved.axes));
        printed = true;
    }
    if !printed {
        return Err(match wanted {
            Some(name) => format!("no function named {name:?}"),
            None => "the file declares no tables".to_string(),
        });
    }
    Ok(ExitCode::SUCCESS)
}

fn cmd_fmt(args: &[String], flags: &Flags) -> Result<ExitCode, String> {
    let [path] = args else {
        return Err("fmt takes exactly one FILE".to_string());
    };
    match load(path, flags)? {
        Err(found) => Ok(reject(&found, flags)),
        Ok(program) => {
            // Canonical source on stdout, the indented view on stderr: the
            // first is what a file should contain, the second is for reading.
            println!("{}", render(&program));
            eprintln!("{}", prettify(&program));
            Ok(ExitCode::SUCCESS)
        }
    }
}

fn cmd_reference(args: &[String]) -> Result<ExitCode, String> {
    if !args.is_empty() {
        return Err("reference takes no arguments".to_string());
    }
    // Redirecting this into docs/AI_REFERENCE.md is how that file is written;
    // CI diffs the two so the document cannot drift from what the binary says.
    print!("{}", reference::CORE);
    Ok(ExitCode::SUCCESS)
}
