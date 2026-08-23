//! Recursive-descent parser for the core language.
//!
//! ```text
//! program = { decl }
//! decl    = db | fn
//! db      = "@db" IDENT "{" [ field { "," field } ] "}" [ ";" ]
//! field   = IDENT ":" type
//! type    = "Enum" "[" IDENT { "," IDENT } "]" [ "!" ] | IDENT [ "!" ]
//! fn      = "@fn" IDENT "(" [ param { "," param } ] ")" "->" IDENT
//!           "@table" "(" axis { "," axis } ")" "{" row { "," row } "}" [ ";" ]
//! param   = IDENT ":" IDENT
//! axis    = expr
//! row     = "[" cell { "," cell } "]" "=>" outcome
//! cell    = "*" | IDENT
//! outcome = IDENT [ "(" IDENT ")" ]
//!
//! expr    = or
//! or      = and { "||" and }
//! and     = cmp { "&&" cmp }
//! cmp     = unary [ ( "==" | "!=" | "<" | "<=" | ">" | ">=" ) unary ]
//! unary   = "!" unary | primary
//! primary = NUMBER | "(" expr ")" | IDENT { "." IDENT }
//! ```

use crate::ast::*;
use crate::diag::{self, DiagResult, Diagnostic};
use crate::lexer::{tokenize, Token, TokenKind};

pub fn parse(source: &str, allow_trailing_newline: bool) -> DiagResult<Program> {
    let tokens = tokenize(source, allow_trailing_newline)?;
    Parser { tokens, pos: 0 }.program()
}

struct Parser {
    tokens: Vec<Token>,
    pos: usize,
}

impl Parser {
    fn current(&self) -> &Token {
        &self.tokens[self.pos]
    }

    fn peek(&self) -> &Token {
        let index = (self.pos + 1).min(self.tokens.len() - 1);
        &self.tokens[index]
    }

    fn advance(&mut self) -> Token {
        let token = self.tokens[self.pos].clone();
        if token.kind != TokenKind::Eof {
            self.pos += 1;
        }
        token
    }

    fn at_end(&self) -> bool {
        self.current().kind == TokenKind::Eof
    }

    fn fail<T>(&self, expected: &str) -> DiagResult<T> {
        let token = self.current();
        if token.kind == TokenKind::Eof {
            return Err(Box::new(
                Diagnostic::new(
                    diag::UNEXPECTED_EOF,
                    format!("Source ended while expecting {expected}."),
                )
                .at(token.offset)
                .detail("expected", expected),
            ));
        }
        Err(Box::new(
            Diagnostic::new(
                diag::UNEXPECTED_TOKEN,
                format!(
                    "Expected {expected} but found {:?} at column {}.",
                    token.text,
                    token.offset + 1
                ),
            )
            .at(token.offset)
            .detail("expected", expected)
            .detail("found", &token.text),
        ))
    }

    fn eat_punct(&mut self, value: &str) -> DiagResult<Token> {
        if self.current().is_punct(value) {
            return Ok(self.advance());
        }
        self.fail(&format!("'{value}'"))
    }

    fn accept_punct(&mut self, value: &str) -> bool {
        if self.current().is_punct(value) {
            self.advance();
            true
        } else {
            false
        }
    }

    fn eat_ident(&mut self, what: &str) -> DiagResult<Token> {
        if self.current().kind == TokenKind::Ident {
            return Ok(self.advance());
        }
        self.fail(what)
    }

    // -- declarations --------------------------------------------------

    fn program(&mut self) -> DiagResult<Program> {
        let mut program = Program::default();
        while !self.at_end() {
            if self.accept_punct(";") {
                continue;
            }
            let token = self.current().clone();
            match token.text.as_str() {
                "@db" => program.entities.push(self.entity()?),
                "@fn" => program.functions.push(self.function()?),
                "@must" => program.constraints.push(self.constraint()?),
                _ => return self.fail("a declaration (@db, @fn or @must)"),
            }
        }
        Ok(program)
    }

    fn entity(&mut self) -> DiagResult<Entity> {
        let start = self.advance().offset; // @db
        let name = self.eat_ident("an entity name")?;
        self.eat_punct("{")?;
        let mut fields = Vec::new();
        if !self.current().is_punct("}") {
            loop {
                fields.push(self.field()?);
                if !self.accept_punct(",") {
                    break;
                }
            }
        }
        self.eat_punct("}")?;
        self.accept_punct(";");
        Ok(Entity {
            name: name.text,
            fields,
            span: Span(start),
        })
    }

    fn field(&mut self) -> DiagResult<Field> {
        let name = self.eat_ident("a field name")?;
        self.eat_punct(":")?;
        let (ty, required) = self.ty()?;
        Ok(Field {
            name: name.text,
            ty,
            required,
            span: Span(name.offset),
        })
    }

    fn ty(&mut self) -> DiagResult<(Type, bool)> {
        let token = self.eat_ident("a type name")?;
        let ty = if token.text == "Enum" || self.current().is_punct("[") {
            self.eat_punct("[")?;
            let mut values = Vec::new();
            if !self.current().is_punct("]") {
                loop {
                    values.push(self.eat_ident("an enum value")?.text);
                    if !self.accept_punct(",") {
                        break;
                    }
                }
            }
            self.eat_punct("]")?;
            Type::Enum(values)
        } else {
            Type::from_name(&token.text)
        };
        let required = self.accept_punct("!");
        Ok((ty, required))
    }

    fn function(&mut self) -> DiagResult<Function> {
        let start = self.advance().offset; // @fn
        let name = self.eat_ident("a function name")?;

        self.eat_punct("(")?;
        let mut params = Vec::new();
        if !self.current().is_punct(")") {
            loop {
                let pname = self.eat_ident("a parameter name")?;
                self.eat_punct(":")?;
                let pty = self.eat_ident("a parameter type")?;
                params.push(Param {
                    name: pname.text,
                    ty: pty.text,
                    span: Span(pname.offset),
                });
                if !self.accept_punct(",") {
                    break;
                }
            }
        }
        self.eat_punct(")")?;
        self.eat_punct("->")?;
        let returns = self.eat_ident("a return type")?.text;

        if !self.current().is_directive("@table") {
            return self.fail("'@table'");
        }
        self.advance();
        self.eat_punct("(")?;
        let mut axes = Vec::new();
        loop {
            axes.push(self.expr()?);
            if !self.accept_punct(",") {
                break;
            }
        }
        self.eat_punct(")")?;

        self.eat_punct("{")?;
        let mut rows = Vec::new();
        if !self.current().is_punct("}") {
            loop {
                rows.push(self.row()?);
                if !self.accept_punct(",") {
                    break;
                }
            }
        }
        self.eat_punct("}")?;
        self.accept_punct(";");

        Ok(Function {
            name: name.text,
            params,
            returns,
            axes,
            rows,
            span: Span(start),
        })
    }

    fn constraint(&mut self) -> DiagResult<Constraint> {
        let start = self.advance().offset; // @must
        let name = self.eat_ident("the name of the table this constrains")?;
        self.eat_punct("{")?;
        let mut claims = Vec::new();
        loop {
            claims.push(self.claim()?);
            if !self.accept_punct(",") {
                break;
            }
        }
        self.eat_punct("}")?;
        self.accept_punct(";");
        Ok(Constraint {
            function: name.text,
            claims,
            span: Span(start),
        })
    }

    fn claim(&mut self) -> DiagResult<Claim> {
        let start = self.current().offset;
        let when = self.expr()?;
        self.eat_punct("=>")?;
        // `!` before the outcome forbids it; the expression grammar's own `!`
        // cannot reach here, because the condition ended at `=>`.
        let forbidden = self.accept_punct("!");
        // The same shape a row writes, so an author can copy one across. An
        // omitted detail is the wildcard.
        let outcome = self.outcome()?;
        Ok(Claim {
            when,
            forbidden,
            outcome: outcome.name,
            detail: outcome.detail,
            span: Span(start),
        })
    }

    fn row(&mut self) -> DiagResult<Row> {
        let start = self.eat_punct("[")?.offset;
        let mut cells = Vec::new();
        if !self.current().is_punct("]") {
            loop {
                if self.accept_punct("*") {
                    cells.push(Cell::Any);
                } else {
                    cells.push(Cell::Value(self.eat_ident("an axis value or '*'")?.text));
                }
                if !self.accept_punct(",") {
                    break;
                }
            }
        }
        self.eat_punct("]")?;
        self.eat_punct("=>")?;
        let outcome = self.outcome()?;
        Ok(Row {
            cells,
            outcome,
            span: Span(start),
        })
    }

    fn outcome(&mut self) -> DiagResult<Outcome> {
        let name = self.eat_ident("an outcome name")?;
        let mut detail = None;
        if self.accept_punct("(") {
            if !self.current().is_punct(")") {
                detail = Some(self.eat_ident("an outcome detail")?.text);
            }
            self.eat_punct(")")?;
        }
        Ok(Outcome {
            name: name.text,
            detail,
            span: Span(name.offset),
        })
    }

    // -- expressions ---------------------------------------------------

    fn expr(&mut self) -> DiagResult<Expr> {
        self.or()
    }

    fn or(&mut self) -> DiagResult<Expr> {
        let mut left = self.and()?;
        while self.current().is_punct("||") {
            let span = Span(self.advance().offset);
            let right = self.and()?;
            left = Expr::Or(Box::new(left), Box::new(right), span);
        }
        Ok(left)
    }

    fn and(&mut self) -> DiagResult<Expr> {
        let mut left = self.compare()?;
        while self.current().is_punct("&&") {
            let span = Span(self.advance().offset);
            let right = self.compare()?;
            left = Expr::And(Box::new(left), Box::new(right), span);
        }
        Ok(left)
    }

    fn compare(&mut self) -> DiagResult<Expr> {
        let left = self.unary()?;
        if self.current().kind == TokenKind::Punct {
            if let Some(op) = CompareOp::from_token(&self.current().text) {
                let span = Span(self.advance().offset);
                let right = self.unary()?;
                return Ok(Expr::Compare(op, Box::new(left), Box::new(right), span));
            }
        }
        Ok(left)
    }

    fn unary(&mut self) -> DiagResult<Expr> {
        if self.current().is_punct("!") {
            let span = Span(self.advance().offset);
            return Ok(Expr::Not(Box::new(self.unary()?), span));
        }
        self.primary()
    }

    fn primary(&mut self) -> DiagResult<Expr> {
        let token = self.current().clone();
        match token.kind {
            TokenKind::Number => {
                self.advance();
                let value = token.text.parse::<i64>().map_err(|_| {
                    Box::new(
                        Diagnostic::new(
                            diag::INVALID_CHARACTER,
                            format!("Number {:?} does not fit in a 64-bit integer.", token.text),
                        )
                        .at(token.offset),
                    )
                })?;
                Ok(Expr::Num(value, Span(token.offset)))
            }
            TokenKind::Ident => {
                self.advance();
                let mut parts = vec![token.text];
                while self.current().is_punct(".") && self.peek().kind == TokenKind::Ident {
                    self.advance();
                    parts.push(self.advance().text);
                }
                Ok(Expr::Path(parts, Span(token.offset)))
            }
            _ if token.is_punct("(") => {
                self.advance();
                let inner = self.expr()?;
                self.eat_punct(")")?;
                Ok(inner)
            }
            _ => self.fail("an expression"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ok(source: &str) -> Program {
        parse(source, false).expect("should parse")
    }

    fn err(source: &str) -> &'static str {
        parse(source, false).unwrap_err().code.name
    }

    const SAMPLE: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status){\
[ADMIN,*]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}";

    #[test]
    fn parses_the_core_sample() {
        let program = ok(SAMPLE);
        assert_eq!(program.entities.len(), 1);
        assert_eq!(program.functions.len(), 1);
    }

    #[test]
    fn entity_fields_and_enums() {
        let program = ok(SAMPLE);
        let user = program.entity("User").unwrap();
        assert_eq!(user.fields.len(), 2);
        let status = user.field("status").unwrap();
        assert!(status.required);
        assert_eq!(
            status.ty,
            Type::Enum(vec!["ACTIVE".into(), "SUSPENDED".into()])
        );
    }

    #[test]
    fn axes_and_rows() {
        let program = ok(SAMPLE);
        let login = program.function("Login").unwrap();
        assert_eq!(login.returns, "Res");
        assert_eq!(login.axes.len(), 2);
        assert_eq!(login.axes[0].text(), "u.role");
        assert_eq!(login.rows.len(), 3);
        assert_eq!(login.rows[0].cells[0], Cell::Value("ADMIN".into()));
        assert_eq!(login.rows[0].cells[1], Cell::Any);
        assert_eq!(
            login.rows[1].outcome.detail.as_deref(),
            Some("ERR_SUSPENDED")
        );
    }

    #[test]
    fn predicate_axes_parse() {
        let program = ok("@db Order{total:Int!,limit:Int!};\
@fn A(o:Order)->Res@table(o.total>o.limit){[true]=>HOLD,[false]=>OK}");
        let axis = &program.function("A").unwrap().axes[0];
        assert_eq!(axis.text(), "o.total>o.limit");
        assert!(matches!(axis, Expr::Compare(CompareOp::Gt, _, _, _)));
    }

    #[test]
    fn boolean_connectives_in_an_axis() {
        let program = ok("@db O{a:Int!,b:Int!};\
@fn F(o:O)->R@table(o.a>0&&o.b>0){[true]=>OK,[false]=>NG}");
        let axis = &program.function("F").unwrap().axes[0];
        assert!(matches!(axis, Expr::And(_, _, _)));
    }

    #[test]
    fn comparison_binds_tighter_than_conjunction() {
        let program = ok("@db O{a:Int!,b:Int!};\
@fn F(o:O)->R@table(o.a>0&&o.b>0){[true]=>OK,[false]=>NG}");
        match &program.function("F").unwrap().axes[0] {
            Expr::And(l, r, _) => {
                assert!(matches!(**l, Expr::Compare(..)));
                assert!(matches!(**r, Expr::Compare(..)));
            }
            other => panic!("expected a conjunction, got {other:?}"),
        }
    }

    #[test]
    fn parentheses_override_precedence() {
        let program = ok("@db O{a:Int!,b:Int!,c:Int!};\
@fn F(o:O)->R@table((o.a>0||o.b>0)&&o.c>0){[true]=>OK,[false]=>NG}");
        match &program.function("F").unwrap().axes[0] {
            Expr::And(l, _, _) => assert!(matches!(**l, Expr::Or(..))),
            other => panic!("expected a conjunction, got {other:?}"),
        }
    }

    #[test]
    fn spacing_does_not_change_the_tree() {
        let a = ok("@db U{x:ID!};");
        let b = ok("@db   U { x : ID ! } ;");
        assert_eq!(a, b);
    }

    #[test]
    fn a_table_is_required() {
        assert_eq!(err("@fn F()->R{[A]=>OK}"), "UNEXPECTED_TOKEN");
    }

    #[test]
    fn branches_are_not_part_of_the_core() {
        // The earlier design allowed `?cond->outcome`; tables replaced it, and
        // `?` is not even in the alphabet any more -- a firmer rejection than a
        // grammar error, and a clearer one to act on.
        assert_eq!(
            err("@fn F(u:User)->R{?u.status==A->OK}"),
            "INVALID_CHARACTER"
        );
    }

    #[test]
    fn unterminated_table_reports_eof() {
        assert_eq!(err("@fn F(u:User)->R@table(u.a){[A]=>OK"), "UNEXPECTED_EOF");
    }

    #[test]
    fn unknown_declaration_is_rejected() {
        assert_eq!(err("@invariant a==1;"), "UNEXPECTED_TOKEN");
    }

    #[test]
    fn empty_program_is_valid() {
        assert_eq!(ok(""), Program::default());
    }
}
