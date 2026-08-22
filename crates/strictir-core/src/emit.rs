//! Rendering a program back to source, and expanding a table for review.
//!
//! `expand` matters more than it looks. Sparse rows are what make the notation
//! cheap, but they are also what makes a table easy to misread -- a reader has
//! to work out which row wins for each case. Expanding recovers the exhaustive
//! table on demand, so the source stays cheap and the review stays complete.

use crate::ast::*;
use crate::check::{combination, Axis};
use crate::eval::select_row;

/// The canonical single-line stream (REQ-SYN-001).
pub fn render(program: &Program) -> String {
    let mut out = String::new();
    for entity in &program.entities {
        out.push_str(&render_entity(entity));
    }
    for function in &program.functions {
        out.push_str(&render_function(function));
    }
    for constraint in &program.constraints {
        out.push_str(&render_constraint(constraint));
    }
    out
}

fn render_constraint(constraint: &Constraint) -> String {
    let claims: Vec<String> = constraint.claims.iter().map(Claim::text).collect();
    format!("@must {}{{{}}};", constraint.function, claims.join(","))
}

fn render_entity(entity: &Entity) -> String {
    let fields: Vec<String> = entity
        .fields
        .iter()
        .map(|f| format!("{}:{}", f.name, render_type(&f.ty, f.required)))
        .collect();
    format!("@db {}{{{}}};", entity.name, fields.join(","))
}

fn render_type(ty: &Type, required: bool) -> String {
    let base = match ty {
        Type::Enum(values) => format!("Enum[{}]", values.join(",")),
        other => other.name().to_string(),
    };
    if required {
        format!("{base}!")
    } else {
        base
    }
}

fn render_function(function: &Function) -> String {
    let params: Vec<String> = function
        .params
        .iter()
        .map(|p| format!("{}:{}", p.name, p.ty))
        .collect();
    let axes: Vec<String> = function.axes.iter().map(Expr::text).collect();
    let rows: Vec<String> = function
        .rows
        .iter()
        .map(|row| {
            let cells: Vec<&str> = row.cells.iter().map(Cell::text).collect();
            format!("[{}]=>{}", cells.join(","), row.outcome.text())
        })
        .collect();
    format!(
        "@fn {}({})->{}@table({}){{{}}}",
        function.name,
        params.join(","),
        function.returns,
        axes.join(","),
        rows.join(",")
    )
}

/// Indented display for reading. Never written back to a file: it contains
/// newlines, which REQ-SYN-001 forbids, so it is a view rather than a format.
pub fn prettify(program: &Program) -> String {
    let mut out = String::new();
    for entity in &program.entities {
        out.push_str(&format!("@db {}{{\n", entity.name));
        let fields: Vec<String> = entity
            .fields
            .iter()
            .map(|f| format!("  {}:{}", f.name, render_type(&f.ty, f.required)))
            .collect();
        out.push_str(&fields.join(",\n"));
        out.push_str("\n};\n\n");
    }
    for function in &program.functions {
        let params: Vec<String> = function
            .params
            .iter()
            .map(|p| format!("{}:{}", p.name, p.ty))
            .collect();
        let axes: Vec<String> = function.axes.iter().map(Expr::text).collect();
        out.push_str(&format!(
            "@fn {}({})->{}@table({}){{\n",
            function.name,
            params.join(","),
            function.returns,
            axes.join(",")
        ));
        let rows: Vec<String> = function
            .rows
            .iter()
            .map(|row| {
                let cells: Vec<&str> = row.cells.iter().map(Cell::text).collect();
                format!("  [{}]=>{}", cells.join(","), row.outcome.text())
            })
            .collect();
        out.push_str(&rows.join(",\n"));
        out.push_str("\n}\n\n");
    }
    for constraint in &program.constraints {
        out.push_str(&format!("@must {}{{\n", constraint.function));
        let claims: Vec<String> = constraint
            .claims
            .iter()
            .map(|claim| format!("  {}", claim.text()))
            .collect();
        out.push_str(&claims.join(",\n"));
        out.push_str("\n};\n\n");
    }
    out.trim_end().to_string()
}

/// One row of an expanded table: a combination and the outcome it produces.
pub struct Expanded {
    pub combination: Vec<String>,
    pub outcome: Option<String>,
}

/// Expand a sparse table into every combination of its axes.
pub fn expand(function: &Function, axes: &[Axis]) -> Vec<Expanded> {
    let total: usize = axes.iter().map(|a| a.domain.len().max(1)).product();
    (0..total)
        .map(|index| {
            let combo = combination(axes, index);
            let outcome = select_row(function, &combo).map(|row| row.outcome.text());
            Expanded {
                combination: combo,
                outcome,
            }
        })
        .collect()
}

/// Render an expanded table as aligned text.
pub fn expand_text(function: &Function, axes: &[Axis]) -> String {
    let rows = expand(function, axes);
    let mut headers: Vec<String> = axes.iter().map(|a| a.text.clone()).collect();
    headers.push(function.returns.clone());

    let mut widths: Vec<usize> = headers.iter().map(String::len).collect();
    for row in &rows {
        for (i, value) in row.combination.iter().enumerate() {
            widths[i] = widths[i].max(value.len());
        }
        let last = widths.len() - 1;
        let outcome = row.outcome.as_deref().unwrap_or("(uncovered)");
        widths[last] = widths[last].max(outcome.len());
    }

    let mut out = String::new();
    let line = |cells: Vec<String>, out: &mut String| {
        let mut text = String::new();
        for (i, cell) in cells.iter().enumerate() {
            if i > 0 {
                text.push_str("  ");
            }
            text.push_str(&format!("{:width$}", cell, width = widths[i]));
        }
        out.push_str(text.trim_end());
        out.push('\n');
    };

    line(headers.clone(), &mut out);
    line(widths.iter().map(|w| "-".repeat(*w)).collect(), &mut out);
    for row in &rows {
        let mut cells = row.combination.clone();
        cells.push(row.outcome.clone().unwrap_or_else(|| "(uncovered)".into()));
        line(cells, &mut out);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::check::resolve_axes;
    use crate::parser::parse;

    const SAMPLE: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW}";

    #[test]
    fn rendering_reproduces_the_source() {
        let program = parse(SAMPLE, false).unwrap();
        assert_eq!(render(&program), SAMPLE);
    }

    #[test]
    fn rendering_round_trips() {
        let program = parse(SAMPLE, false).unwrap();
        let again = parse(&render(&program), false).unwrap();
        assert_eq!(program, again);
    }

    #[test]
    fn rendering_is_a_fixed_point() {
        let once = render(&parse(SAMPLE, false).unwrap());
        let twice = render(&parse(&once, false).unwrap());
        assert_eq!(once, twice);
    }

    #[test]
    fn spacing_is_normalised_away() {
        let spaced = parse("@db U { x : ID ! } ;", false).unwrap();
        assert_eq!(render(&spaced), "@db U{x:ID!};");
    }

    #[test]
    fn prettified_output_is_not_valid_source() {
        // It contains newlines, which REQ-SYN-001 forbids. That is deliberate:
        // it is a view, and must not be mistaken for a file format.
        let program = parse(SAMPLE, false).unwrap();
        let pretty = prettify(&program);
        assert!(pretty.contains('\n'));
        assert!(parse(&pretty, false).is_err());
    }

    #[test]
    fn expanding_covers_the_cross_product() {
        let program = parse(SAMPLE, false).unwrap();
        let function = program.function("Login").unwrap();
        let resolved = resolve_axes(&program, function, &mut Vec::new()).unwrap();
        let rows = expand(function, &resolved.axes);
        assert_eq!(rows.len(), 4);
        assert!(rows.iter().all(|r| r.outcome.is_some()));
    }

    #[test]
    fn expanding_shows_what_the_sparse_rows_mean() {
        let program = parse(SAMPLE, false).unwrap();
        let function = program.function("Login").unwrap();
        let resolved = resolve_axes(&program, function, &mut Vec::new()).unwrap();
        let text = expand_text(function, &resolved.axes);
        // Compare on content rather than padding, which depends on header widths.
        let squeezed: Vec<String> = text
            .lines()
            .map(|l| l.split_whitespace().collect::<Vec<_>>().join(" "))
            .collect();
        // The explicit row must win over both wildcards.
        assert!(
            squeezed.contains(&"ADMIN SUSPENDED ALLOW".to_string()),
            "{text}"
        );
        assert!(
            squeezed.contains(&"GUEST SUSPENDED DENY(ERR_SUSPENDED)".to_string()),
            "{text}"
        );
        assert!(
            !text.lines().any(|l| l.ends_with(' ')),
            "trailing space: {text:?}"
        );
    }
}
