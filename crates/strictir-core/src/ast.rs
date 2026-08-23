//! The syntax tree.
//!
//! The core language is two declarations: data and decision tables. Everything
//! that was in the earlier design -- branches, contracts, invariants, state
//! machines, effects -- is absent, because the language's surface area is a
//! fixed cost that every user pays when a model reads a reference to write it.

/// Offsets are carried for diagnostics but excluded from equality, so that two
/// spellings of the same program compare equal.
#[derive(Debug, Clone, Copy, Default)]
pub struct Span(pub usize);

impl PartialEq for Span {
    fn eq(&self, _: &Self) -> bool {
        true
    }
}
impl Eq for Span {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Type {
    Id,
    Int,
    Str,
    Bool,
    Time,
    Enum(Vec<String>),
    /// Names a declared entity.
    Ref(String),
}

impl Type {
    pub fn from_name(name: &str) -> Type {
        match name {
            "ID" => Type::Id,
            "Int" => Type::Int,
            "Str" => Type::Str,
            "Bool" => Type::Bool,
            "Time" => Type::Time,
            other => Type::Ref(other.to_string()),
        }
    }

    pub fn name(&self) -> &str {
        match self {
            Type::Id => "ID",
            Type::Int => "Int",
            Type::Str => "Str",
            Type::Bool => "Bool",
            Type::Time => "Time",
            Type::Enum(_) => "Enum",
            Type::Ref(name) => name,
        }
    }

    /// The values this type can take, when that set is finite and known.
    pub fn domain(&self) -> Option<Vec<String>> {
        match self {
            Type::Enum(values) => Some(values.clone()),
            Type::Bool => Some(vec!["false".into(), "true".into()]),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Field {
    pub name: String,
    pub ty: Type,
    pub required: bool,
    pub span: Span,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entity {
    pub name: String,
    pub fields: Vec<Field>,
    pub span: Span,
}

impl Entity {
    pub fn field(&self, name: &str) -> Option<&Field> {
        self.fields.iter().find(|f| f.name == name)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Param {
    pub name: String,
    pub ty: String,
    pub span: Span,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CompareOp {
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
}

impl CompareOp {
    pub fn from_token(text: &str) -> Option<CompareOp> {
        Some(match text {
            "==" => CompareOp::Eq,
            "!=" => CompareOp::Ne,
            "<" => CompareOp::Lt,
            "<=" => CompareOp::Le,
            ">" => CompareOp::Gt,
            ">=" => CompareOp::Ge,
            _ => return None,
        })
    }

    pub fn as_str(self) -> &'static str {
        match self {
            CompareOp::Eq => "==",
            CompareOp::Ne => "!=",
            CompareOp::Lt => "<",
            CompareOp::Le => "<=",
            CompareOp::Gt => ">",
            CompareOp::Ge => ">=",
        }
    }
}

/// The expression language exists only to express predicate axes, so it is
/// deliberately tiny: comparisons and boolean connectives over field paths.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Expr {
    /// `u.status`, or a bare identifier naming an enum value.
    Path(Vec<String>, Span),
    Num(i64, Span),
    Compare(CompareOp, Box<Expr>, Box<Expr>, Span),
    And(Box<Expr>, Box<Expr>, Span),
    Or(Box<Expr>, Box<Expr>, Span),
    Not(Box<Expr>, Span),
}

impl Expr {
    pub fn span(&self) -> Span {
        match self {
            Expr::Path(_, s)
            | Expr::Num(_, s)
            | Expr::Compare(_, _, _, s)
            | Expr::And(_, _, s)
            | Expr::Or(_, _, s)
            | Expr::Not(_, s) => *s,
        }
    }

    /// The path this expression is, when it is nothing but a path.
    pub fn as_path(&self) -> Option<&[String]> {
        match self {
            Expr::Path(parts, _) => Some(parts),
            _ => None,
        }
    }

    /// Source text, for diagnostics and for naming an axis.
    pub fn text(&self) -> String {
        match self {
            Expr::Path(parts, _) => parts.join("."),
            Expr::Num(n, _) => n.to_string(),
            Expr::Compare(op, l, r, _) => format!("{}{}{}", l.text(), op.as_str(), r.text()),
            Expr::And(l, r, _) => format!("{}&&{}", l.text(), r.text()),
            Expr::Or(l, r, _) => format!("{}||{}", l.text(), r.text()),
            Expr::Not(e, _) => format!("!{}", e.text()),
        }
    }
}

/// One cell of a table row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Cell {
    /// `*` -- matches every value of this axis.
    Any,
    Value(String),
}

impl Cell {
    pub fn text(&self) -> &str {
        match self {
            Cell::Any => "*",
            Cell::Value(v) => v,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Outcome {
    pub name: String,
    pub detail: Option<String>,
    pub span: Span,
}

impl Outcome {
    pub fn text(&self) -> String {
        match &self.detail {
            Some(d) => format!("{}({})", self.name, d),
            None => self.name.clone(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Row {
    pub cells: Vec<Cell>,
    pub outcome: Outcome,
    pub span: Span,
}

impl Row {
    /// How many axes this row pins down. Resolution is most-specific-wins, so
    /// this is what decides which row applies -- not the order rows are written
    /// in, which would make the same table mean different things when sorted.
    pub fn specificity(&self) -> usize {
        self.cells.iter().filter(|c| **c != Cell::Any).count()
    }

    pub fn pattern_text(&self) -> String {
        let cells: Vec<&str> = self.cells.iter().map(Cell::text).collect();
        format!("[{}]", cells.join(", "))
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Function {
    pub name: String,
    pub params: Vec<Param>,
    pub returns: String,
    pub axes: Vec<Expr>,
    pub rows: Vec<Row>,
    pub span: Span,
}

/// One property a table must have, written by whoever decides what the program
/// is for rather than by whoever fills the table in.
///
/// `u.status==SUSPENDED=>!ALLOW` reads: wherever the condition holds, the
/// outcome must not be ALLOW.
///
/// The outcome side is a *pattern*, not an outcome. Leaving the detail out
/// matches any detail, the way `*` in a row cell matches any axis value, so an
/// author can say "must be a denial" without knowing which error codes the
/// table uses -- or say `=>DENY(ERR_SUSPENDED)` when the code is the point.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Claim {
    pub when: Expr,
    /// `!Outcome` -- the outcome is forbidden rather than required.
    pub forbidden: bool,
    pub outcome: String,
    /// `None` matches every detail; `Some` matches only that one.
    pub detail: Option<String>,
    pub span: Span,
}

impl Claim {
    /// Does this outcome satisfy the pattern?
    ///
    /// This asks whether an outcome has the property the author stated. It is
    /// deliberately not the same question as whether two outcomes are equal --
    /// see `Outcome` and the ambiguity check, which asks that other question
    /// and must keep asking it, since two rows producing DENY(A) and DENY(B)
    /// disagree about what to return even though both are denials.
    pub fn matches(&self, outcome: &Outcome) -> bool {
        if outcome.name != self.outcome {
            return false;
        }
        match &self.detail {
            None => true,
            Some(detail) => outcome.detail.as_deref() == Some(detail.as_str()),
        }
    }

    pub fn text(&self) -> String {
        let bang = if self.forbidden { "!" } else { "" };
        let outcome = match &self.detail {
            Some(detail) => format!("{}({detail})", self.outcome),
            None => self.outcome.clone(),
        };
        format!("{}=>{bang}{outcome}", self.when.text())
    }
}

/// The claims made about one table.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Constraint {
    pub function: String,
    pub claims: Vec<Claim>,
    pub span: Span,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Program {
    pub entities: Vec<Entity>,
    pub functions: Vec<Function>,
    pub constraints: Vec<Constraint>,
}

impl Program {
    pub fn entity(&self, name: &str) -> Option<&Entity> {
        self.entities.iter().find(|e| e.name == name)
    }

    pub fn function(&self, name: &str) -> Option<&Function> {
        self.functions.iter().find(|f| f.name == name)
    }

    /// Every constraint written about one table.
    pub fn constraints_on<'a>(&'a self, name: &'a str) -> impl Iterator<Item = &'a Constraint> {
        self.constraints.iter().filter(move |c| c.function == name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spans_do_not_affect_equality() {
        let a = Expr::Path(vec!["u".into(), "status".into()], Span(3));
        let b = Expr::Path(vec!["u".into(), "status".into()], Span(99));
        assert_eq!(a, b);
    }

    #[test]
    fn specificity_counts_pinned_axes() {
        let row = |cells: Vec<Cell>| Row {
            cells,
            outcome: Outcome {
                name: "OK".into(),
                detail: None,
                span: Span(0),
            },
            span: Span(0),
        };
        assert_eq!(row(vec![Cell::Any, Cell::Any]).specificity(), 0);
        assert_eq!(
            row(vec![Cell::Value("ADMIN".into()), Cell::Any]).specificity(),
            1
        );
        assert_eq!(
            row(vec![
                Cell::Value("ADMIN".into()),
                Cell::Value("ACTIVE".into())
            ])
            .specificity(),
            2
        );
    }

    #[test]
    fn bool_and_enum_have_finite_domains() {
        assert_eq!(
            Type::Bool.domain(),
            Some(vec!["false".into(), "true".into()])
        );
        assert_eq!(
            Type::Enum(vec!["A".into(), "B".into()]).domain(),
            Some(vec!["A".into(), "B".into()])
        );
        assert_eq!(Type::Int.domain(), None);
    }
}
