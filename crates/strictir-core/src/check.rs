//! Table checking: the guarantee the language exists to provide.
//!
//! A decision table over finite axes can be checked for completeness by
//! enumerating the cross product of the axis domains. That is a stronger
//! property than the earlier design's "every branch needs a test", and it costs
//! no extra tokens because the table *is* the enumeration.
//!
//! Resolution is most-specific-wins rather than first-match-wins. With
//! first-match, `[ADMIN,*]=>ALLOW` and `[*,SUSPENDED]=>DENY` give different
//! answers for (ADMIN, SUSPENDED) depending on which was written first -- the
//! same table means two things when sorted. Most-specific-wins is order
//! independent, and turns the collision into something detectable: two equally
//! specific rows disagreeing is an error the author resolves with an explicit
//! row.

use crate::ast::*;
use crate::diag::{self, json_array, Diagnostic};
use crate::eval::select_row;

/// Cross products beyond this are refused rather than checked. A table this
/// wide is unmanageable by a reader long before it is slow to verify.
pub const MAX_COMBINATIONS: usize = 65_536;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Axis {
    /// Source text, used to name the axis in diagnostics.
    pub text: String,
    pub domain: Vec<String>,
    /// True when the axis is a predicate, whose domain is false/true.
    pub predicate: bool,
}

/// Everything checking learned, so the evaluator does not repeat the work.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Resolved {
    pub axes: Vec<Axis>,
}

pub fn check(program: &Program) -> Vec<Diagnostic> {
    let mut found = Vec::new();
    check_declarations(program, &mut found);
    for function in &program.functions {
        check_function(program, function, &mut found);
    }
    for constraint in &program.constraints {
        check_constraint(program, constraint, &mut found);
    }
    found
}

/// Prove the table satisfies what its author said any correct table must do.
///
/// Everything else the checker does compares the table with itself. This
/// compares it with a claim nobody derived from it, which is the only check
/// here that a model filling in its own holes cannot satisfy by construction.
fn check_constraint(program: &Program, constraint: &Constraint, found: &mut Vec<Diagnostic>) {
    let Some(function) = program.function(&constraint.function) else {
        found.push(
            Diagnostic::new(
                diag::UNKNOWN_FUNCTION,
                format!(
                    "@must names {:?}, which is not a table in this program.",
                    constraint.function
                ),
            )
            .at(constraint.span.0)
            .target(&constraint.function)
            .detail("function", &constraint.function),
        );
        return;
    };
    // Without resolvable axes there is nothing to enumerate; check_function has
    // already said why.
    let Some(resolved) = resolve_axes(program, function, &mut Vec::new()) else {
        return;
    };
    let axes = &resolved.axes;
    let total: usize = axes.iter().map(|a| a.domain.len().max(1)).product();
    if total > MAX_COMBINATIONS {
        return;
    }
    let reachable = reachable_rows(function, axes, total);

    for claim in &constraint.claims {
        let mut applied = 0usize;
        let mut could_fail = false;
        let mut violation: Option<(Vec<String>, String)> = None;

        for index in 0..total {
            let combo = combination(axes, index);
            let holds = match claim_condition(&claim.when, axes, &combo) {
                Ok(holds) => holds,
                Err(reason) => {
                    found.push(
                        Diagnostic::new(
                            diag::CONSTRAINT_NOT_CHECKABLE,
                            format!(
                                "@must {} reads {reason}, which is not an axis of {:?}, so \
                                 whether it holds cannot be decided from the table.",
                                constraint.function, function.name
                            ),
                        )
                        .at(claim.span.0)
                        .target(&function.name)
                        .detail("claim", &claim.text())
                        .detail("reads", &reason),
                    );
                    return;
                }
            };
            if !holds {
                continue;
            }
            applied += 1;

            let Some(row) = select_row(function, &combo) else {
                // Uncovered: MATRIX_INCOMPLETE already says so, and reporting
                // the same hole twice would bury it.
                continue;
            };
            // Satisfaction: does what this combination decides have the
            // property the author stated? Not the same question as whether two
            // outcomes are equal -- see the ambiguity check below, which asks
            // that one and must keep asking it.
            let matches = claim.matches(&row.outcome);
            if claim.forbidden == matches && violation.is_none() {
                violation = Some((combo.clone(), row.outcome.text()));
            }
            // A claim can only fail where some *reachable* row could produce
            // the outcome it names. A row that no combination ever selects
            // cannot make a guard fire, so counting it would let a constraint
            // that guards nothing pass as one that does.
            if reachable
                .iter()
                .any(|candidate| claim.matches(&candidate.outcome))
            {
                could_fail = true;
            }
        }

        if let Some((combo, outcome)) = violation {
            let requirement = if claim.forbidden {
                format!("must not be {}", claim.outcome)
            } else {
                format!("must be {}", claim.outcome)
            };
            found.push(
                Diagnostic::new(
                    diag::INVARIANT_VIOLATED,
                    format!(
                        "[{}] decides {outcome}, but @must {} says it {requirement}.",
                        combo.join(", "),
                        constraint.function
                    ),
                )
                .at(claim.span.0)
                .target(&function.name)
                .detail("claim", &claim.text())
                .detail("combination", &format!("[{}]", combo.join(", ")))
                .detail("outcome", &outcome),
            );
            continue;
        }

        if applied == 0 || !could_fail {
            let why = if applied == 0 {
                "no combination of the axes satisfies its condition".to_string()
            } else {
                format!("no row of the table can produce {}", claim.outcome)
            };
            found.push(
                Diagnostic::new(
                    diag::VACUOUS_CONSTRAINT,
                    format!(
                        "@must {} claims {}, which cannot fail: {why}.",
                        constraint.function,
                        claim.text()
                    ),
                )
                .at(claim.span.0)
                .target(&function.name)
                .detail("claim", &claim.text())
                .detail("reason", &why),
            );
        }
    }
}

/// The rows some combination actually selects.
///
/// `WARN_DEAD_ROW` reports the complement of this set. Constraints need it for
/// a different reason: an outcome that only a dead row produces is an outcome
/// the table can never return, so a guard against it guards nothing.
fn reachable_rows<'a>(function: &'a Function, axes: &[Axis], total: usize) -> Vec<&'a Row> {
    let mut reachable: Vec<&Row> = Vec::new();
    for index in 0..total {
        let combo = combination(axes, index);
        if let Some(row) = select_row(function, &combo) {
            if !reachable.iter().any(|seen| std::ptr::eq(*seen, row)) {
                reachable.push(row);
            }
        }
    }
    reachable
}

/// Whether a claim's condition holds for one combination.
///
/// The condition may only read the table's own axes: an axis value is what a
/// combination assigns, and anything else -- another field, a call, a constant
/// comparison -- is not decided by it. Returning the offending text rather than
/// skipping the claim keeps a constraint from silently guarding nothing.
fn claim_condition(expr: &Expr, axes: &[Axis], combo: &[String]) -> Result<bool, String> {
    // An axis that is already true-or-false is itself a condition, and the
    // combination holds its truth. That covers a predicate (`o.total>o.limit`)
    // and a Bool field (`o.paid`) alike -- from the constraint's side they are
    // the same thing, so writing one where the other works would be a
    // distinction with no meaning.
    if let Some(position) = axes.iter().position(|a| a.text == expr.text()) {
        let axis = &axes[position];
        if axis.predicate || axis.domain == ["false", "true"] {
            return Ok(combo[position] == "true");
        }
    }
    match expr {
        Expr::And(l, r, _) => {
            Ok(claim_condition(l, axes, combo)? && claim_condition(r, axes, combo)?)
        }
        Expr::Or(l, r, _) => {
            Ok(claim_condition(l, axes, combo)? || claim_condition(r, axes, combo)?)
        }
        Expr::Not(e, _) => Ok(!claim_condition(e, axes, combo)?),
        Expr::Compare(op, l, r, _) => {
            let left = claim_value(l, axes, combo)?;
            let right = claim_value(r, axes, combo)?;
            Ok(match op {
                CompareOp::Eq => left == right,
                CompareOp::Ne => left != right,
                // Ordering on axis values is not defined: an enum's declaration
                // order is not a ranking, and a predicate axis is already a
                // comparison. Say so instead of inventing an answer.
                _ => return Err(format!("the ordering comparison {:?}", expr.text())),
            })
        }
        Expr::Path(_, _) | Expr::Num(_, _) => Err(format!("{:?}", expr.text())),
    }
}

/// One side of a comparison: an axis's value for this combination, or a literal.
fn claim_value(expr: &Expr, axes: &[Axis], combo: &[String]) -> Result<String, String> {
    if let Some(position) = axes.iter().position(|a| a.text == expr.text()) {
        return Ok(combo[position].clone());
    }
    match expr {
        // A bare identifier is a literal value, as it is inside a predicate.
        Expr::Path(parts, _) if parts.len() == 1 => Ok(parts[0].clone()),
        Expr::Num(n, _) => Ok(n.to_string()),
        other => Err(format!("{:?}", other.text())),
    }
}

/// Resolve a function's axes, or report why they cannot be resolved.
pub fn resolve_axes(
    program: &Program,
    function: &Function,
    found: &mut Vec<Diagnostic>,
) -> Option<Resolved> {
    let mut axes = Vec::with_capacity(function.axes.len());
    let mut ok = true;
    for axis in &function.axes {
        match resolve_axis(program, function, axis, found) {
            Some(resolved) => axes.push(resolved),
            None => ok = false,
        }
    }
    ok.then_some(Resolved { axes })
}

fn resolve_axis(
    program: &Program,
    function: &Function,
    axis: &Expr,
    found: &mut Vec<Diagnostic>,
) -> Option<Axis> {
    // A bare path to an enum field is an enum axis; anything else is a
    // predicate, which is true or false.
    if let Some(path) = axis.as_path() {
        let field = lookup_field(program, function, path, found)?;
        match field.ty.domain() {
            Some(domain) => {
                return Some(Axis {
                    text: axis.text(),
                    domain,
                    predicate: false,
                });
            }
            None => {
                found.push(
                    Diagnostic::new(
                        diag::AXIS_NOT_FINITE,
                        format!(
                            "Axis {:?} has type {}, which has no finite set of values.",
                            axis.text(),
                            field.ty.name()
                        ),
                    )
                    .at(axis.span().0)
                    .target(&function.name)
                    .detail("axis", &axis.text())
                    .detail("type", field.ty.name()),
                );
                return None;
            }
        }
    }

    // Predicate axis: every path inside it must still resolve.
    let mut resolvable = true;
    for path in paths_in(axis) {
        if lookup_field(program, function, &path, found).is_none() {
            resolvable = false;
        }
    }
    resolvable.then(|| Axis {
        text: axis.text(),
        domain: vec!["false".into(), "true".into()],
        predicate: true,
    })
}

/// Every dotted path appearing in an expression.
fn paths_in(expr: &Expr) -> Vec<Vec<String>> {
    let mut out = Vec::new();
    collect_paths(expr, &mut out);
    out
}

fn collect_paths(expr: &Expr, out: &mut Vec<Vec<String>>) {
    match expr {
        // A bare identifier inside a predicate is a value (an enum member or a
        // boolean), not a field reference, so only dotted paths are collected.
        Expr::Path(parts, _) if parts.len() > 1 => out.push(parts.clone()),
        Expr::Path(_, _) | Expr::Num(_, _) => {}
        Expr::Compare(_, l, r, _) | Expr::And(l, r, _) | Expr::Or(l, r, _) => {
            collect_paths(l, out);
            collect_paths(r, out);
        }
        Expr::Not(e, _) => collect_paths(e, out),
    }
}

/// Resolve `u.status` through the parameter `u:User` to `User.status`.
fn lookup_field<'a>(
    program: &'a Program,
    function: &Function,
    path: &[String],
    found: &mut Vec<Diagnostic>,
) -> Option<&'a Field> {
    if path.len() < 2 {
        found.push(
            Diagnostic::new(
                diag::UNKNOWN_FIELD,
                format!(
                    "{:?} names no field. Axes read a field of a parameter, such as 'u.status'.",
                    path.join(".")
                ),
            )
            .target(&function.name)
            .detail("path", &path.join(".")),
        );
        return None;
    }

    // The head is either a parameter or an entity named directly.
    let entity_name = function
        .params
        .iter()
        .find(|p| p.name == path[0])
        .map(|p| p.ty.clone())
        .unwrap_or_else(|| path[0].clone());

    let Some(entity) = program.entity(&entity_name) else {
        found.push(
            Diagnostic::new(
                diag::UNKNOWN_TYPE,
                format!(
                    "{:?} refers to {entity_name:?}, which is not a declared @db entity.",
                    path.join(".")
                ),
            )
            .target(&function.name)
            .detail("path", &path.join("."))
            .detail("entity", &entity_name),
        );
        return None;
    };

    let Some(field) = entity.field(&path[1]) else {
        found.push(
            Diagnostic::new(
                diag::UNKNOWN_FIELD,
                format!(
                    "{:?} is not declared on {}. Declared fields: {}.",
                    path[1],
                    entity.name,
                    entity
                        .fields
                        .iter()
                        .map(|f| f.name.as_str())
                        .collect::<Vec<_>>()
                        .join(", ")
                ),
            )
            .target(&function.name)
            .detail("path", &path.join("."))
            .detail("entity", &entity.name),
        );
        return None;
    };
    Some(field)
}

fn check_declarations(program: &Program, found: &mut Vec<Diagnostic>) {
    let mut seen: Vec<&str> = Vec::new();
    for name in program
        .entities
        .iter()
        .map(|e| e.name.as_str())
        .chain(program.functions.iter().map(|f| f.name.as_str()))
    {
        if seen.contains(&name) {
            found.push(
                Diagnostic::new(
                    diag::DUPLICATE_SYMBOL,
                    format!("{name:?} is declared more than once."),
                )
                .target(name),
            );
        } else {
            seen.push(name);
        }
    }

    for entity in &program.entities {
        for field in &entity.fields {
            if let Type::Ref(name) = &field.ty {
                if program.entity(name).is_none() {
                    found.push(
                        Diagnostic::new(
                            diag::UNKNOWN_TYPE,
                            format!(
                                "Field {}.{} has type {name:?}, which is neither a builtin \
                                 nor a declared entity.",
                                entity.name, field.name
                            ),
                        )
                        .at(field.span.0)
                        .target(&entity.name)
                        .detail("type", name),
                    );
                }
            }
        }
    }
}

fn check_function(program: &Program, function: &Function, found: &mut Vec<Diagnostic>) {
    let Some(resolved) = resolve_axes(program, function, found) else {
        return;
    };
    let axes = &resolved.axes;

    // Arity and cell values must be right before coverage means anything.
    let mut shaped = true;
    for row in &function.rows {
        if row.cells.len() != axes.len() {
            found.push(
                Diagnostic::new(
                    diag::TABLE_ARITY_MISMATCH,
                    format!(
                        "Row {} has {} cells but the table has {} axes.",
                        row.pattern_text(),
                        row.cells.len(),
                        axes.len()
                    ),
                )
                .at(row.span.0)
                .target(&function.name)
                .detail("row", &row.pattern_text()),
            );
            shaped = false;
            continue;
        }
        for (cell, axis) in row.cells.iter().zip(axes) {
            if let Cell::Value(value) = cell {
                if !axis.domain.contains(value) {
                    found.push(
                        Diagnostic::new(
                            diag::UNDECLARED_ENUM_VALUE,
                            format!(
                                "{value:?} is not a value of axis {:?}. Allowed: {}.",
                                axis.text,
                                axis.domain.join(", ")
                            ),
                        )
                        .at(row.span.0)
                        .target(&function.name)
                        .detail("value", value)
                        .detail("axis", &axis.text)
                        .detail_raw("allowed", json_array(&axis.domain)),
                    );
                    shaped = false;
                }
            }
        }
    }
    if !shaped {
        return;
    }

    // A blanket default would make the table complete without anyone having
    // considered the cases, which is the opposite of the point.
    for row in &function.rows {
        if !row.cells.is_empty() && row.cells.iter().all(|c| *c == Cell::Any) {
            found.push(
                Diagnostic::new(
                    diag::CATCH_ALL_NOT_ALLOWED,
                    format!(
                        "Row {} matches everything. Cover each axis value explicitly \
                         instead, so that every case is one someone decided.",
                        row.pattern_text()
                    ),
                )
                .at(row.span.0)
                .target(&function.name)
                .detail("row", &row.pattern_text()),
            );
            return;
        }
    }

    let total: usize = axes.iter().map(|a| a.domain.len().max(1)).product();
    if total > MAX_COMBINATIONS {
        found.push(
            Diagnostic::new(
                diag::TABLE_TOO_LARGE,
                format!("The axes multiply out to {total} combinations."),
            )
            .at(function.span.0)
            .target(&function.name)
            .detail_raw("combinations", total.to_string()),
        );
        return;
    }

    check_coverage(function, axes, total, found);
}

fn check_coverage(function: &Function, axes: &[Axis], total: usize, found: &mut Vec<Diagnostic>) {
    let mut missing: Vec<String> = Vec::new();
    let mut ambiguous: Vec<(String, Vec<String>)> = Vec::new();
    let mut used = vec![false; function.rows.len()];

    for index in 0..total {
        let combo = combination(axes, index);
        let mut best: Option<usize> = None;
        let mut winners: Vec<usize> = Vec::new();

        for (i, row) in function.rows.iter().enumerate() {
            if !row_matches(row, &combo) {
                continue;
            }
            let specificity = row.specificity();
            match best {
                Some(b) if specificity < b => {}
                Some(b) if specificity == b => winners.push(i),
                _ => {
                    best = Some(specificity);
                    winners.clear();
                    winners.push(i);
                }
            }
        }

        let combo_text = format!("[{}]", combo.join(", "));
        if winners.is_empty() {
            missing.push(combo_text);
            continue;
        }

        let outcomes: Vec<String> = {
            let mut seen: Vec<String> = Vec::new();
            for &i in &winners {
                let text = function.rows[i].outcome.text();
                if !seen.contains(&text) {
                    seen.push(text);
                }
            }
            seen
        };
        if outcomes.len() > 1 {
            ambiguous.push((combo_text, outcomes));
        }
        for &i in &winners {
            used[i] = true;
        }
    }

    if !missing.is_empty() {
        found.push(
            Diagnostic::new(
                diag::MATRIX_INCOMPLETE,
                format!(
                    "{} combination(s) of axis values are not covered by any row, \
                     starting with {}.",
                    missing.len(),
                    missing[0]
                ),
            )
            .at(function.span.0)
            .target(&function.name)
            .detail_raw("missing_patterns", json_array(&missing))
            .detail_raw(
                "axes",
                json_array(&axes.iter().map(|a| a.text.clone()).collect::<Vec<_>>()),
            ),
        );
    }

    for (combo, outcomes) in &ambiguous {
        found.push(
            Diagnostic::new(
                diag::AMBIGUOUS_TABLE_ROW,
                format!(
                    "{combo} is matched by equally specific rows giving {}. \
                     Add an explicit row for it.",
                    outcomes.join(" and ")
                ),
            )
            .at(function.span.0)
            .target(&function.name)
            .detail("combination", combo)
            .detail_raw("outcomes", json_array(outcomes)),
        );
    }

    for (i, was_used) in used.iter().enumerate() {
        if !was_used {
            let row = &function.rows[i];
            found.push(
                Diagnostic::new(
                    diag::WARN_DEAD_ROW,
                    format!(
                        "Row {} never applies: every combination it matches is taken \
                         by a more specific row.",
                        row.pattern_text()
                    ),
                )
                .at(row.span.0)
                .target(&function.name)
                .detail("row", &row.pattern_text()),
            );
        }
    }
}

/// The `index`-th combination of the axis domains, in mixed-radix order.
pub fn combination(axes: &[Axis], index: usize) -> Vec<String> {
    let mut combo = Vec::with_capacity(axes.len());
    let mut rest = index;
    for axis in axes.iter().rev() {
        let size = axis.domain.len().max(1);
        combo.push(axis.domain[rest % size].clone());
        rest /= size;
    }
    combo.reverse();
    combo
}

pub fn row_matches(row: &Row, combo: &[String]) -> bool {
    row.cells.iter().zip(combo).all(|(cell, value)| match cell {
        Cell::Any => true,
        Cell::Value(v) => v == value,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parser::parse;

    fn codes(source: &str) -> Vec<&'static str> {
        let program = parse(source, false).expect("should parse");
        check(&program).iter().map(|d| d.code.name).collect()
    }

    const DB: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};";

    #[test]
    fn a_complete_table_passes() {
        let source = format!(
            "{DB}@fn Login(u:User)->Res@table(u.role,u.status)\
{{[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY,[*,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW}}"
        );
        assert!(codes(&source).is_empty(), "{:?}", codes(&source));
    }

    #[test]
    fn an_uncovered_combination_is_rejected() {
        let source =
            format!("{DB}@fn Login(u:User)->Res@table(u.role,u.status){{[ADMIN,*]=>ALLOW}}");
        assert!(codes(&source).contains(&"MATRIX_INCOMPLETE"));
    }

    #[test]
    fn missing_patterns_name_the_combinations() {
        let source =
            format!("{DB}@fn Login(u:User)->Res@table(u.role,u.status){{[ADMIN,*]=>ALLOW}}");
        let program = parse(&source, false).unwrap();
        let found = check(&program);
        let d = found
            .iter()
            .find(|d| d.code.name == "MATRIX_INCOMPLETE")
            .unwrap();
        let (_, patterns) = d
            .details
            .iter()
            .find(|(k, _)| k == "missing_patterns")
            .unwrap();
        assert!(patterns.contains("[GUEST, ACTIVE]"), "{patterns}");
        assert!(patterns.contains("[GUEST, SUSPENDED]"), "{patterns}");
    }

    #[test]
    fn a_catch_all_row_is_rejected() {
        let source = format!("{DB}@fn Login(u:User)->Res@table(u.role,u.status){{[*,*]=>ALLOW}}");
        assert!(codes(&source).contains(&"CATCH_ALL_NOT_ALLOWED"));
    }

    #[test]
    fn equally_specific_rows_that_disagree_are_ambiguous() {
        // (ADMIN, SUSPENDED) is matched by both, each pinning one axis.
        let source = format!(
            "{DB}@fn Login(u:User)->Res@table(u.role,u.status)\
{{[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY,[*,ACTIVE]=>ALLOW}}"
        );
        assert!(codes(&source).contains(&"AMBIGUOUS_TABLE_ROW"));
    }

    #[test]
    fn an_explicit_row_resolves_the_ambiguity() {
        let source = format!(
            "{DB}@fn Login(u:User)->Res@table(u.role,u.status)\
{{[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY,[*,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW}}"
        );
        assert!(codes(&source).is_empty(), "{:?}", codes(&source));
    }

    #[test]
    fn resolution_does_not_depend_on_row_order() {
        let rows =
            "[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY,[*,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW";
        let reversed =
            "[ADMIN,SUSPENDED]=>ALLOW,[*,ACTIVE]=>ALLOW,[*,SUSPENDED]=>DENY,[ADMIN,*]=>ALLOW";
        let a = codes(&format!(
            "{DB}@fn L(u:User)->R@table(u.role,u.status){{{rows}}}"
        ));
        let b = codes(&format!(
            "{DB}@fn L(u:User)->R@table(u.role,u.status){{{reversed}}}"
        ));
        assert_eq!(a, b);
        assert!(a.is_empty());
    }

    #[test]
    fn a_shadowed_row_is_reported() {
        let source = format!(
            "{DB}@fn L(u:User)->R@table(u.role,u.status)\
{{[ADMIN,ACTIVE]=>ALLOW,[GUEST,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,\
[GUEST,SUSPENDED]=>DENY,[*,ACTIVE]=>DENY}}"
        );
        assert!(codes(&source).contains(&"WARN_DEAD_ROW"));
    }

    #[test]
    fn an_undeclared_enum_value_is_rejected() {
        let source = format!(
            "{DB}@fn L(u:User)->R@table(u.role,u.status)\
{{[ADMIN,*]=>ALLOW,[*,TYPO]=>DENY,[*,ACTIVE]=>ALLOW}}"
        );
        assert!(codes(&source).contains(&"UNDECLARED_ENUM_VALUE"));
    }

    #[test]
    fn an_unknown_field_is_rejected() {
        let source = format!("{DB}@fn L(u:User)->R@table(u.nonexistent){{[A]=>OK}}");
        assert!(codes(&source).contains(&"UNKNOWN_FIELD"));
    }

    #[test]
    fn an_unknown_entity_is_rejected() {
        let source = "@fn L(u:Nope)->R@table(u.field){[A]=>OK}";
        assert!(codes(source).contains(&"UNKNOWN_TYPE"));
    }

    #[test]
    fn an_axis_without_a_finite_domain_is_rejected() {
        // An Int axis has no finite domain, so coverage could never be checked.
        // The fix is a predicate (`o.total>o.limit`), which is true or false.
        let source = "@db O{total:Int!};@fn F(o:O)->R@table(o.total){[SOMETHING]=>OK}";
        assert!(codes(source).contains(&"AXIS_NOT_FINITE"));
    }

    #[test]
    fn cells_are_names_not_numbers() {
        // Cells name axis values. A numeric cell has no axis it could belong to,
        // since an axis with numbers in it would not have a finite domain.
        let source = "@db O{total:Int!};@fn F(o:O)->R@table(o.total){[1]=>OK}";
        assert_eq!(
            parse(source, false).unwrap_err().code.name,
            "UNEXPECTED_TOKEN"
        );
    }

    #[test]
    fn a_predicate_axis_has_a_boolean_domain() {
        let source = "@db O{total:Int!,limit:Int!};\
@fn F(o:O)->R@table(o.total>o.limit){[true]=>HOLD,[false]=>OK}";
        assert!(codes(source).is_empty(), "{:?}", codes(source));
    }

    #[test]
    fn a_predicate_axis_must_still_be_covered() {
        let source = "@db O{total:Int!,limit:Int!};\
@fn F(o:O)->R@table(o.total>o.limit){[true]=>HOLD}";
        assert!(codes(source).contains(&"MATRIX_INCOMPLETE"));
    }

    #[test]
    fn a_predicate_over_an_unknown_field_is_rejected() {
        let source = "@db O{total:Int!};@fn F(o:O)->R@table(o.total>o.nope){[true]=>A,[false]=>B}";
        assert!(codes(source).contains(&"UNKNOWN_FIELD"));
    }

    #[test]
    fn row_arity_must_match_the_axis_count() {
        let source = format!("{DB}@fn L(u:User)->R@table(u.role,u.status){{[ADMIN]=>OK}}");
        assert!(codes(&source).contains(&"TABLE_ARITY_MISMATCH"));
    }

    #[test]
    fn duplicate_names_are_rejected() {
        let source = "@db X{a:ID!};@fn X(u:X)->R@table(u.a){[A]=>OK}";
        assert!(codes(source).contains(&"DUPLICATE_SYMBOL"));
    }

    #[test]
    fn combinations_enumerate_the_cross_product() {
        let axes = vec![
            Axis {
                text: "a".into(),
                domain: vec!["X".into(), "Y".into()],
                predicate: false,
            },
            Axis {
                text: "b".into(),
                domain: vec!["P".into(), "Q".into()],
                predicate: false,
            },
        ];
        let all: Vec<Vec<String>> = (0..4).map(|i| combination(&axes, i)).collect();
        assert_eq!(all[0], ["X", "P"]);
        assert_eq!(all[1], ["X", "Q"]);
        assert_eq!(all[2], ["Y", "P"]);
        assert_eq!(all[3], ["Y", "Q"]);
    }
}
