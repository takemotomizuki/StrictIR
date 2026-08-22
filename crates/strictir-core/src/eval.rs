//! Evaluating a decision table.
//!
//! There is no generated implementation to drift from the specification: the
//! table is executed directly. The runtime evaluates predicate axes itself
//! rather than asking the host for their values, so the predicate stays defined
//! in one place -- a host that recomputed `o.total>o.limit` could get it wrong,
//! and the guarantee would be gone.
//!
//! On a program that passed `check`, evaluation cannot fail to find a row: the
//! cross product is covered and no two equally specific rows disagree. The
//! errors here exist for programs that were never checked.

use crate::ast::*;
use crate::check::{resolve_axes, row_matches, Axis};
use crate::diag::{self, DiagResult, Diagnostic};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Value {
    Str(String),
    Int(i64),
    Bool(bool),
}

impl Value {
    /// How the value names itself as an axis value.
    pub fn as_axis_value(&self) -> String {
        match self {
            Value::Str(s) => s.clone(),
            Value::Int(n) => n.to_string(),
            Value::Bool(b) => b.to_string(),
        }
    }

    pub fn parse(text: &str) -> Value {
        match text {
            "true" => Value::Bool(true),
            "false" => Value::Bool(false),
            other => match other.parse::<i64>() {
                Ok(n) => Value::Int(n),
                Err(_) => Value::Str(other.to_string()),
            },
        }
    }
}

/// Field values supplied by the host, keyed by dotted path (`"u.status"`).
#[derive(Debug, Clone, Default)]
pub struct Bindings {
    entries: Vec<(String, Value)>,
}

impl Bindings {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn set(&mut self, path: impl Into<String>, value: Value) -> &mut Self {
        let path = path.into();
        match self.entries.iter_mut().find(|(p, _)| *p == path) {
            Some(entry) => entry.1 = value,
            None => self.entries.push((path, value)),
        }
        self
    }

    pub fn get(&self, path: &str) -> Option<&Value> {
        self.entries.iter().find(|(p, _)| p == path).map(|(_, v)| v)
    }

    pub fn paths(&self) -> impl Iterator<Item = &str> {
        self.entries.iter().map(|(p, _)| p.as_str())
    }
}

fn missing(path: &str) -> Box<Diagnostic> {
    Box::new(
        Diagnostic::new(
            diag::MISSING_BINDING,
            format!("No value was supplied for {path:?}."),
        )
        .detail("path", path),
    )
}

/// Evaluate one function against supplied field values.
pub fn evaluate(
    program: &Program,
    function_name: &str,
    bindings: &Bindings,
) -> DiagResult<Outcome> {
    let Some(function) = program.function(function_name) else {
        return Err(Box::new(
            Diagnostic::new(
                diag::UNKNOWN_FUNCTION,
                format!("No function named {function_name:?} is declared."),
            )
            .detail("function", function_name),
        ));
    };

    let mut ignored = Vec::new();
    let Some(resolved) = resolve_axes(program, function, &mut ignored) else {
        return Err(Box::new(
            Diagnostic::new(
                diag::AXIS_NOT_FINITE,
                format!("The axes of {function_name:?} do not resolve; run check first."),
            )
            .target(function_name),
        ));
    };

    let combo = axis_values(function, &resolved.axes, bindings)?;
    select_row(function, &combo)
        .map(|row| row.outcome.clone())
        .ok_or_else(|| {
            Box::new(
                Diagnostic::new(
                    diag::MATRIX_INCOMPLETE,
                    format!(
                        "No row of {function_name:?} matches [{}].",
                        combo.join(", ")
                    ),
                )
                .target(function_name)
                .detail("combination", &format!("[{}]", combo.join(", "))),
            )
        })
}

/// The value each axis takes for these bindings.
pub fn axis_values(
    function: &Function,
    axes: &[Axis],
    bindings: &Bindings,
) -> DiagResult<Vec<String>> {
    let mut combo = Vec::with_capacity(axes.len());
    for (expr, axis) in function.axes.iter().zip(axes) {
        if axis.predicate {
            combo.push(eval_bool(expr, bindings)?.to_string());
        } else {
            let path = expr.text();
            combo.push(
                bindings
                    .get(&path)
                    .ok_or_else(|| missing(&path))?
                    .as_axis_value(),
            );
        }
    }
    Ok(combo)
}

/// The most specific row matching a combination.
///
/// A checked program has exactly one; an unchecked one may have several equally
/// specific candidates, and taking the first keeps evaluation total rather than
/// panicking on input the checker would have rejected.
pub fn select_row<'a>(function: &'a Function, combo: &[String]) -> Option<&'a Row> {
    function
        .rows
        .iter()
        .filter(|row| row.cells.len() == combo.len() && row_matches(row, combo))
        .max_by_key(|row| row.specificity())
}

fn eval_bool(expr: &Expr, bindings: &Bindings) -> DiagResult<bool> {
    match expr {
        Expr::And(l, r, _) => Ok(eval_bool(l, bindings)? && eval_bool(r, bindings)?),
        Expr::Or(l, r, _) => Ok(eval_bool(l, bindings)? || eval_bool(r, bindings)?),
        Expr::Not(e, _) => Ok(!eval_bool(e, bindings)?),
        Expr::Compare(op, l, r, _) => {
            let left = eval_value(l, bindings)?;
            let right = eval_value(r, bindings)?;
            compare(*op, &left, &right, expr)
        }
        Expr::Path(_, _) => match eval_value(expr, bindings)? {
            Value::Bool(b) => Ok(b),
            other => Err(Box::new(
                Diagnostic::new(
                    diag::AXIS_NOT_FINITE,
                    format!(
                        "{:?} is used as a condition but holds {:?}, not a boolean.",
                        expr.text(),
                        other.as_axis_value()
                    ),
                )
                .at(expr.span().0),
            )),
        },
        Expr::Num(_, _) => Err(Box::new(
            Diagnostic::new(
                diag::AXIS_NOT_FINITE,
                "A number is not a condition.".to_string(),
            )
            .at(expr.span().0),
        )),
    }
}

fn eval_value(expr: &Expr, bindings: &Bindings) -> DiagResult<Value> {
    match expr {
        Expr::Num(n, _) => Ok(Value::Int(*n)),
        Expr::Path(parts, _) if parts.len() > 1 => {
            let path = parts.join(".");
            bindings.get(&path).cloned().ok_or_else(|| missing(&path))
        }
        // A bare identifier is a literal: an enum member, `true` or `false`.
        Expr::Path(parts, _) => Ok(Value::parse(&parts[0])),
        _ => Ok(Value::Bool(eval_bool(expr, bindings)?)),
    }
}

fn compare(op: CompareOp, left: &Value, right: &Value, expr: &Expr) -> DiagResult<bool> {
    use CompareOp::*;
    match (left, right) {
        (Value::Int(a), Value::Int(b)) => Ok(match op {
            Eq => a == b,
            Ne => a != b,
            Lt => a < b,
            Le => a <= b,
            Gt => a > b,
            Ge => a >= b,
        }),
        _ if op == Eq || op == Ne => {
            let equal = left == right;
            Ok(if op == Eq { equal } else { !equal })
        }
        _ => Err(Box::new(
            Diagnostic::new(
                diag::AXIS_NOT_FINITE,
                format!(
                    "{:?} orders {:?} against {:?}, but only numbers can be ordered.",
                    expr.text(),
                    left.as_axis_value(),
                    right.as_axis_value()
                ),
            )
            .at(expr.span().0),
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::check::check;
    use crate::parser::parse;

    const SAMPLE: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW}";

    fn run(source: &str, function: &str, pairs: &[(&str, &str)]) -> DiagResult<Outcome> {
        let program = parse(source, false).expect("should parse");
        assert!(check(&program).is_empty(), "sample should check clean");
        let mut bindings = Bindings::new();
        for (path, value) in pairs {
            bindings.set(*path, Value::parse(value));
        }
        evaluate(&program, function, &bindings)
    }

    #[test]
    fn the_most_specific_row_wins() {
        // (ADMIN, SUSPENDED) is matched by three rows; the explicit one decides.
        let outcome = run(
            SAMPLE,
            "Login",
            &[("u.role", "ADMIN"), ("u.status", "SUSPENDED")],
        );
        assert_eq!(outcome.unwrap().name, "ALLOW");
    }

    #[test]
    fn wildcards_apply_where_nothing_is_more_specific() {
        let outcome = run(
            SAMPLE,
            "Login",
            &[("u.role", "GUEST"), ("u.status", "SUSPENDED")],
        );
        let outcome = outcome.unwrap();
        assert_eq!(outcome.name, "DENY");
        assert_eq!(outcome.detail.as_deref(), Some("ERR_SUSPENDED"));
    }

    #[test]
    fn every_combination_resolves_on_a_checked_program() {
        for role in ["GUEST", "ADMIN"] {
            for status in ["ACTIVE", "SUSPENDED"] {
                let outcome = run(SAMPLE, "Login", &[("u.role", role), ("u.status", status)]);
                assert!(outcome.is_ok(), "{role} {status}");
            }
        }
    }

    #[test]
    fn row_order_does_not_change_the_answer() {
        let reversed = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,SUSPENDED]=>ALLOW,[*,ACTIVE]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[ADMIN,*]=>ALLOW}";
        for role in ["GUEST", "ADMIN"] {
            for status in ["ACTIVE", "SUSPENDED"] {
                let a = run(SAMPLE, "Login", &[("u.role", role), ("u.status", status)]);
                let b = run(reversed, "Login", &[("u.role", role), ("u.status", status)]);
                assert_eq!(a.unwrap(), b.unwrap(), "{role} {status}");
            }
        }
    }

    #[test]
    fn predicate_axes_are_evaluated_by_the_runtime() {
        let source = "@db Order{status:Enum[PENDING,CANCELLED]!,total:Int!,limit:Int!};\
@fn Approve(o:Order)->Res@table(o.status,o.total>o.limit)\
{[CANCELLED,*]=>REJECT,[PENDING,true]=>HOLD,[PENDING,false]=>APPROVE}";
        let over = run(
            source,
            "Approve",
            &[
                ("o.status", "PENDING"),
                ("o.total", "150"),
                ("o.limit", "100"),
            ],
        );
        assert_eq!(over.unwrap().name, "HOLD");
        let under = run(
            source,
            "Approve",
            &[
                ("o.status", "PENDING"),
                ("o.total", "50"),
                ("o.limit", "100"),
            ],
        );
        assert_eq!(under.unwrap().name, "APPROVE");
    }

    #[test]
    fn boolean_connectives_evaluate() {
        let source = "@db O{a:Int!,b:Int!};@fn F(o:O)->R@table(o.a>0&&o.b>0){[true]=>BOTH,[false]=>NOT_BOTH}";
        assert_eq!(
            run(source, "F", &[("o.a", "1"), ("o.b", "1")])
                .unwrap()
                .name,
            "BOTH"
        );
        assert_eq!(
            run(source, "F", &[("o.a", "1"), ("o.b", "0")])
                .unwrap()
                .name,
            "NOT_BOTH"
        );
    }

    #[test]
    fn a_missing_binding_is_reported_rather_than_guessed() {
        let program = parse(SAMPLE, false).unwrap();
        let mut bindings = Bindings::new();
        bindings.set("u.role", Value::Str("ADMIN".into()));
        let err = evaluate(&program, "Login", &bindings).unwrap_err();
        // The remedy is to pass the value, not to edit the program, and the
        // code the caller reads has to say so.
        assert_eq!(err.code.name, "MISSING_BINDING");
        assert!(err.message.contains("u.status"));
    }

    #[test]
    fn an_unknown_function_is_reported() {
        let program = parse(SAMPLE, false).unwrap();
        let err = evaluate(&program, "Nope", &Bindings::new()).unwrap_err();
        assert_eq!(err.code.name, "UNKNOWN_FUNCTION");
        assert!(err.message.contains("Nope"));
    }

    #[test]
    fn ordering_non_numbers_is_refused() {
        let source =
            "@db U{a:Enum[X,Y]!,b:Enum[X,Y]!};@fn F(u:U)->R@table(u.a>u.b){[true]=>A,[false]=>B}";
        let program = parse(source, false).unwrap();
        let mut bindings = Bindings::new();
        bindings.set("u.a", Value::Str("X".into()));
        bindings.set("u.b", Value::Str("Y".into()));
        let err = evaluate(&program, "F", &bindings).unwrap_err();
        assert!(err.message.contains("only numbers can be ordered"));
    }

    #[test]
    fn values_parse_by_shape() {
        assert_eq!(Value::parse("42"), Value::Int(42));
        assert_eq!(Value::parse("true"), Value::Bool(true));
        assert_eq!(Value::parse("ACTIVE"), Value::Str("ACTIVE".into()));
    }
}
