//! Property tests over generated tables.
//!
//! The plan called for differential testing against the Python prototype, which
//! turned out to be impossible: the prototype implements branches and `#T`, not
//! tables, so there is no shared language to compare on.
//!
//! What replaces it is stronger anyway. The load-bearing rule is
//! most-specific-wins resolution over sparse rows, and it can be checked against
//! an independent path: expand a sparse table into one explicit row per
//! combination, and the expansion must decide every case exactly as the sparse
//! original does. Exhaustive enumeration needs no specificity reasoning at all,
//! so agreeing with it is real evidence.

use strictir_core::ast::*;
use strictir_core::check::{check, combination, resolve_axes, Axis};
use strictir_core::emit::{expand, render};
use strictir_core::eval::{evaluate, Bindings, Value};
use strictir_core::parser::parse;

/// A small deterministic generator. Reproducibility matters more than quality
/// here, and a dependency for this would undo the crate's zero-dependency rule.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        // xorshift64*
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn below(&mut self, bound: usize) -> usize {
        (self.next() % bound as u64) as usize
    }
}

const OUTCOMES: &[&str] = &["ALLOW", "DENY", "HOLD", "REVIEW"];

/// A generated table with genuine wildcard rows, plus the decision it should
/// make for every combination, computed here rather than by the code under test.
///
/// Construction keeps it unambiguous without consulting the checker: wildcard
/// rows all pin axis 0, so no two of them overlap, and every explicit row pins
/// every axis, so it always outranks them. That leaves exactly the resolution
/// the language promises -- a more specific row beats a broader one -- with an
/// oracle that never reasons about specificity at all.
struct Generated {
    source: String,
    axes: Vec<Vec<String>>,
    /// combination -> the outcome the table must produce.
    expected: Vec<(Vec<String>, String)>,
}

fn generate(rng: &mut Rng) -> Generated {
    let axis_count = 2 + rng.below(2); // 2 or 3 axes
    let mut axes: Vec<Vec<String>> = Vec::new();
    for a in 0..axis_count {
        let size = 2 + rng.below(3); // 2..4 values
        axes.push((0..size).map(|v| format!("A{a}V{v}")).collect());
    }

    let fields: Vec<String> = axes
        .iter()
        .enumerate()
        .map(|(i, values)| format!("f{i}:Enum[{}]!", values.join(",")))
        .collect();
    let axis_refs: Vec<String> = (0..axis_count).map(|i| format!("e.f{i}")).collect();

    // Wildcard rows, at most one per value of axis 0 so they cannot collide.
    let mut wildcard: Vec<Option<String>> = Vec::new();
    let mut rows: Vec<String> = Vec::new();
    for value in &axes[0] {
        if rng.below(2) == 0 {
            wildcard.push(None);
            continue;
        }
        let outcome = OUTCOMES[rng.below(OUTCOMES.len())].to_string();
        let stars = vec!["*"; axis_count - 1].join(",");
        rows.push(format!("[{value},{stars}]=>{outcome}"));
        wildcard.push(Some(outcome));
    }

    // Explicit rows: required where no wildcard covers the combination, and
    // sprinkled elsewhere so that specificity actually has to decide.
    let total: usize = axes.iter().map(Vec::len).product();
    let mut expected = Vec::with_capacity(total);
    for index in 0..total {
        let mut rest = index;
        let mut combo = Vec::with_capacity(axis_count);
        for values in axes.iter().rev() {
            combo.push(values[rest % values.len()].clone());
            rest /= values.len();
        }
        combo.reverse();

        let axis0 = axes[0].iter().position(|v| *v == combo[0]).unwrap();
        let covered = wildcard[axis0].clone();
        let explicit = covered.is_none() || rng.below(3) == 0;

        let outcome = if explicit {
            let chosen = OUTCOMES[rng.below(OUTCOMES.len())].to_string();
            rows.push(format!("[{}]=>{chosen}", combo.join(",")));
            chosen
        } else {
            covered.expect("a wildcard covers this combination")
        };
        expected.push((combo, outcome));
    }

    let source = format!(
        "@db E{{{}}};@fn F(e:E)->R@table({}){{{}}}",
        fields.join(","),
        axis_refs.join(","),
        rows.join(",")
    );
    Generated {
        source,
        axes,
        expected,
    }
}

/// An exhaustive table with no wildcards: every combination has its own row.
fn generate_exhaustive(rng: &mut Rng) -> Generated {
    let axis_count = 2 + rng.below(2);
    let mut axes: Vec<Vec<String>> = Vec::new();
    for a in 0..axis_count {
        let size = 2 + rng.below(3);
        axes.push((0..size).map(|v| format!("A{a}V{v}")).collect());
    }
    let fields: Vec<String> = axes
        .iter()
        .enumerate()
        .map(|(i, values)| format!("f{i}:Enum[{}]!", values.join(",")))
        .collect();
    let axis_refs: Vec<String> = (0..axis_count).map(|i| format!("e.f{i}")).collect();

    let total: usize = axes.iter().map(Vec::len).product();
    let mut rows = Vec::with_capacity(total);
    let mut expected = Vec::with_capacity(total);
    for index in 0..total {
        let mut rest = index;
        let mut combo = Vec::with_capacity(axis_count);
        for values in axes.iter().rev() {
            combo.push(values[rest % values.len()].clone());
            rest /= values.len();
        }
        combo.reverse();
        let outcome = OUTCOMES[rng.below(OUTCOMES.len())].to_string();
        rows.push(format!("[{}]=>{outcome}", combo.join(",")));
        expected.push((combo, outcome));
    }
    let source = format!(
        "@db E{{{}}};@fn F(e:E)->R@table({}){{{}}}",
        fields.join(","),
        axis_refs.join(","),
        rows.join(",")
    );
    Generated {
        source,
        axes,
        expected,
    }
}

fn errors(program: &Program) -> Vec<&'static str> {
    check(program)
        .iter()
        .filter(|d| d.is_error())
        .map(|d| d.code.name)
        .collect()
}

fn axes_of(program: &Program) -> Vec<Axis> {
    let function = program.function("F").expect("generated function");
    resolve_axes(program, function, &mut Vec::new())
        .expect("axes resolve")
        .axes
}

fn outcome_for(program: &Program, combo: &[String]) -> String {
    let function = program.function("F").unwrap();
    let mut bindings = Bindings::new();
    for (expr, value) in function.axes.iter().zip(combo) {
        bindings.set(expr.text(), Value::Str(value.clone()));
    }
    evaluate(program, "F", &bindings)
        .map(|o| o.text())
        .unwrap_or_else(|e| format!("<error: {}>", e.code.name))
}

#[test]
fn a_generated_table_is_never_rejected() {
    // Warnings are allowed and expected: the generator sometimes writes an
    // explicit row for every combination a wildcard row covers, which makes
    // that wildcard dead. Being told so is the checker working.
    let mut rng = Rng(0x5EED);
    for _ in 0..60 {
        let generated = generate(&mut rng);
        let program = parse(&generated.source, false).expect("generated source parses");
        assert!(
            errors(&program).is_empty(),
            "{:?} on {}",
            errors(&program),
            generated.source
        );
    }
}

#[test]
fn a_shadowed_wildcard_is_reported_as_dead() {
    let mut rng = Rng(0x5EED);
    let mut saw_dead_row = false;
    for _ in 0..60 {
        let generated = generate(&mut rng);
        let program = parse(&generated.source, false).unwrap();
        if check(&program)
            .iter()
            .any(|d| d.code.name == "WARN_DEAD_ROW")
        {
            saw_dead_row = true;
        }
    }
    assert!(
        saw_dead_row,
        "the generator should produce shadowed rows sometimes"
    );
}

#[test]
fn the_table_decides_exactly_what_the_oracle_says() {
    // The oracle knows the answer without any specificity reasoning: an explicit
    // row if one was written for the combination, otherwise the wildcard row for
    // its first axis value.
    let mut rng = Rng(0x0A2C_1E5A);
    for _ in 0..60 {
        let generated = generate(&mut rng);
        let program = parse(&generated.source, false).expect("generated source parses");
        assert!(errors(&program).is_empty(), "{}", generated.source);
        for (combo, want) in &generated.expected {
            assert_eq!(
                &outcome_for(&program, combo),
                want,
                "combination {combo:?} of {}",
                generated.source
            );
        }
    }
}

#[test]
fn generated_tables_really_contain_wildcards() {
    // Guards the generator itself: a suite that only ever saw explicit rows
    // would prove nothing about the resolution rule.
    let mut rng = Rng(0x9999);
    let mut with_wildcards = 0;
    for _ in 0..40 {
        if generate(&mut rng).source.contains(",*") {
            with_wildcards += 1;
        }
    }
    assert!(
        with_wildcards > 20,
        "only {with_wildcards}/40 had wildcard rows"
    );
}

#[test]
fn dropping_any_row_makes_the_table_incomplete() {
    // Exhaustive tables only: with wildcards present, dropping an explicit row
    // simply hands the combination back to the wildcard that covers it.
    let mut rng = Rng(0xC0FFEE);
    for _ in 0..30 {
        let generated = generate_exhaustive(&mut rng);
        let program = parse(&generated.source, false).unwrap();
        let function = program.function("F").unwrap();

        for drop in 0..function.rows.len().min(4) {
            let mut trimmed = program.clone();
            trimmed.functions[0].rows.remove(drop);
            let found = check(&trimmed);
            assert!(
                found.iter().any(|d| d.code.name == "MATRIX_INCOMPLETE"),
                "removing row {drop} should leave a hole in {}",
                generated.source
            );
        }
    }
}

#[test]
fn expanding_a_table_preserves_every_decision() {
    // The real property: most-specific-wins over sparse rows must agree with
    // exhaustive enumeration, which needs no specificity reasoning at all.
    let mut rng = Rng(0xBEEF);
    for _ in 0..40 {
        let generated = generate(&mut rng);
        let sparse = parse(&generated.source, false).unwrap();
        let axes = axes_of(&sparse);
        let function = sparse.function("F").unwrap();

        // Rebuild the same decision as one explicit row per combination.
        let rows: Vec<String> = expand(function, &axes)
            .iter()
            .map(|row| {
                format!(
                    "[{}]=>{}",
                    row.combination.join(","),
                    row.outcome
                        .clone()
                        .expect("checked table covers everything")
                )
            })
            .collect();
        let rebuilt_source = format!(
            "{}@fn F(e:E)->R@table({}){{{}}}",
            render(&Program {
                entities: sparse.entities.clone(),
                ..Program::default()
            }),
            function
                .axes
                .iter()
                .map(Expr::text)
                .collect::<Vec<_>>()
                .join(","),
            rows.join(",")
        );
        let rebuilt = parse(&rebuilt_source, false).expect("rebuilt source parses");
        assert!(
            errors(&rebuilt).is_empty(),
            "rebuilt table should check clean"
        );

        let total: usize = generated.axes.iter().map(Vec::len).product();
        for index in 0..total {
            let combo = combination(&axes, index);
            assert_eq!(
                outcome_for(&sparse, &combo),
                outcome_for(&rebuilt, &combo),
                "combination {combo:?} of {}",
                generated.source
            );
        }
    }
}

#[test]
fn row_order_never_changes_a_decision() {
    let mut rng = Rng(0xD15EA5E);
    for _ in 0..40 {
        let generated = generate(&mut rng);
        let program = parse(&generated.source, false).unwrap();
        let axes = axes_of(&program);

        let mut reversed = program.clone();
        reversed.functions[0].rows.reverse();

        let total: usize = generated.axes.iter().map(Vec::len).product();
        for index in 0..total {
            let combo = combination(&axes, index);
            assert_eq!(
                outcome_for(&program, &combo),
                outcome_for(&reversed, &combo),
                "combination {combo:?} of {}",
                generated.source
            );
        }
    }
}

#[test]
fn a_checked_table_decides_every_combination() {
    let mut rng = Rng(0x1234_5678);
    for _ in 0..40 {
        let generated = generate(&mut rng);
        let program = parse(&generated.source, false).unwrap();
        assert!(errors(&program).is_empty());
        let axes = axes_of(&program);

        let total: usize = generated.axes.iter().map(Vec::len).product();
        for index in 0..total {
            let combo = combination(&axes, index);
            let outcome = outcome_for(&program, &combo);
            assert!(
                !outcome.starts_with("<error"),
                "a checked table must decide {combo:?}, got {outcome}"
            );
        }
    }
}

#[test]
fn rendering_round_trips_for_generated_programs() {
    let mut rng = Rng(0xFEED);
    for _ in 0..60 {
        let generated = generate(&mut rng);
        let program = parse(&generated.source, false).unwrap();
        let again = parse(&render(&program), false).expect("rendered source parses");
        assert_eq!(program, again);
    }
}

#[test]
fn generated_sources_stay_within_the_physical_constraints() {
    let mut rng = Rng(0xABCD);
    for _ in 0..30 {
        let generated = generate(&mut rng);
        assert!(!generated.source.contains('\n'));
        assert!(generated.source.is_ascii());
    }
}
