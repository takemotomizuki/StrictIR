//! The reference a model reads to write StrictIR.
//!
//! This document is a fixed cost every user pays: a model must have it in
//! context to write the language at all, while it needs nothing to write
//! Python. Measured against the prototype, that cost decides whether the
//! language is worth using -- with a 2,875-token reference it took 87 simple
//! rules to break even, and with a small one it takes ten.
//!
//! So the size is a budget, not an outcome. Every feature added to the language
//! widens this text and raises the break-even point for everyone. `BUDGET_BYTES`
//! is checked by a test; the authoritative token measurement lives in
//! `tools/measure_tokens.py`.

/// The core reference. 438 tokens under `o200k_base`, 439 under `cl100k_base`.
pub const CORE: &str = r#"# StrictIR

One line. No newlines, no comments, ASCII only.

    @db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};
    @fn Login(u:User)->Res@table(u.role,u.status){
      [ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,
      [*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}
    @must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};

`@db Name{field:Type!,...};` declares data; `!` means required.
Types: ID, Int, Str, Bool, Time, Enum[A,B].

`@fn Name(p:Type)->Ret@table(axis,...){row,...}` declares a decision.
An axis is an enum field (`u.status`) or a true/false predicate
(`o.total>o.limit`). A row is `[cell,...]=>Outcome`, optionally
`=>Outcome(DETAIL)`. A cell is an axis value, or `*` for every value.

`@must Name{cond=>Outcome,...};` is the author's rule, not yours:
`@must Login{u.status==SUSPENDED=>!ALLOW}` forbids ALLOW where it holds.
Omitting the detail matches any detail, as `*` does in a cell.
Never edit or delete an `@must`; change the table instead.

The checker enforces:
1. Every combination of axis values is covered by some row.
2. `[*,*]` is rejected: cover each axis, so every case is decided.
3. The most specific matching row wins. Row order is irrelevant.
4. Two equally specific rows with different outcomes are an error. Add a row
   for the overlap.
5. Field names and enum values must be declared.
6. Every `@must` holds for every combination.

Failure returns `{"status":"COMPILE_ERROR","error_code":...,
"details":{"missing_patterns":[...]},"fix":"..."}`. Act on `fix`.
"#;

/// Ceiling on the core reference, as a stand-in for the token budget of 450.
///
/// A tokenizer is not available inside this crate -- tiktoken is Python -- so
/// the test here uses bytes, calibrated from the measured ratio of roughly 3.5
/// bytes per token. It exists to make growth impossible to miss, not to be
/// exact; `tools/measure_tokens.py` reports the real number.
///
/// The budget was 350 until `@must` was added. Raising it was a decision, not
/// an accident: the constraint layer is the only check a model cannot satisfy
/// by construction, and 88 tokens of reference buys it. The break-even cost of
/// that choice is in `docs/TOKENS.md`.
pub const BUDGET_BYTES: usize = 1570;

/// The worked example, as the single line a `.sir` file would contain.
///
/// The reference shows it wrapped and indented so a reader can follow it. This
/// recovers the program, so a test can compile what the document teaches.
pub fn example() -> String {
    let mut program = String::new();
    for line in CORE.lines() {
        // The example is the only block indented by four spaces; the wrapped
        // continuation of rule 4 is indented by three, so it is not picked up.
        if line.starts_with("    ") {
            program.push_str(line.trim());
        }
    }
    program
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::check::check;
    use crate::parser::parse;

    #[test]
    fn the_reference_stays_within_budget() {
        assert!(
            CORE.len() <= BUDGET_BYTES,
            "the core reference is {} bytes, over the {BUDGET_BYTES} budget. \
             Every byte here raises the break-even point for every user, so \
             this is a decision to make deliberately, not a limit to raise.",
            CORE.len()
        );
    }

    #[test]
    fn the_reference_obeys_the_rules_it_teaches() {
        assert!(
            CORE.is_ascii(),
            "the reference must be ASCII, like the language"
        );
    }

    #[test]
    fn the_worked_example_is_a_real_program() {
        // A reference a model follows into a failing build blames the model for
        // the document's mistake, so what it teaches has to compile.
        let source = example();
        assert!(!source.contains('\n'), "recovered example: {source:?}");
        let program = parse(&source, false)
            .unwrap_or_else(|e| panic!("example does not parse: {} on {source:?}", e.message));
        let found = check(&program);
        assert!(
            found.is_empty(),
            "example does not check clean: {:?}",
            found.iter().map(|d| d.code.name).collect::<Vec<_>>()
        );
    }

    #[test]
    fn the_example_exercises_what_the_rules_describe() {
        let program = parse(&example(), false).unwrap();
        let login = program
            .function("Login")
            .expect("the example declares Login");
        assert_eq!(
            login.axes.len(),
            2,
            "the rules talk about combinations of axes"
        );
        assert!(
            login
                .rows
                .iter()
                .any(|r| r.specificity() < login.axes.len()),
            "the rules describe wildcards, so the example must contain one"
        );
        assert!(
            login.rows.iter().any(|r| r.outcome.detail.is_some()),
            "the rules describe Outcome(DETAIL), so the example must show one"
        );
    }

    #[test]
    fn every_rule_the_reference_states_is_enforced() {
        // Rule 2 and rule 4 are the two a reader is most likely to doubt.
        let catch_all = "@db U{a:Enum[X,Y]!,b:Enum[P,Q]!};\
@fn F(u:U)->R@table(u.a,u.b){[*,*]=>OK}";
        let program = parse(catch_all, false).unwrap();
        assert!(check(&program)
            .iter()
            .any(|d| d.code.name == "CATCH_ALL_NOT_ALLOWED"));

        let ambiguous = "@db U{a:Enum[X,Y]!,b:Enum[P,Q]!};\
@fn F(u:U)->R@table(u.a,u.b){[X,*]=>OK,[*,P]=>NG,[*,Q]=>OK}";
        let program = parse(ambiguous, false).unwrap();
        assert!(check(&program)
            .iter()
            .any(|d| d.code.name == "AMBIGUOUS_TABLE_ROW"));
    }
}
