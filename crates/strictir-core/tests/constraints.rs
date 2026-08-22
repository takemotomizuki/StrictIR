//! What a human writes, and what it has to catch.
//!
//! The rest of the checker verifies the table against itself: every combination
//! is decided, no two rows disagree, no name is undeclared. None of that says
//! the decisions are the ones anyone wanted. When a model fills a hole the
//! checker pointed at, the row it writes is its own choice, and nothing objects.
//!
//! `@must` is the human's half. It states a property the table has to have, and
//! the checker proves it over every combination -- so a model repairing a table
//! cannot repair it into something the author forbade.
//!
//! These tests were written before the feature existed. Each one names the
//! failure it is here to prevent.

use strictir_core::check::check;
use strictir_core::parser::parse;

fn errors(source: &str) -> Vec<&'static str> {
    let program = parse(source, false).unwrap_or_else(|e| panic!("{} on {source:?}", e.message));
    check(&program)
        .iter()
        .filter(|d| d.is_error())
        .map(|d| d.code.name)
        .collect()
}

fn diagnostics(source: &str) -> Vec<strictir_core::Diagnostic> {
    let program = parse(source, false).expect("parses");
    check(&program)
}

/// Roles and statuses, with the table left to the caller.
fn login(rows: &str, must: &str) -> String {
    format!(
        "@db User{{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!}};\
@fn Login(u:User)->Res@table(u.role,u.status){{{rows}}}{must}"
    )
}

const COMPLETE: &str = "[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,\
[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW";

#[test]
fn a_table_that_satisfies_the_constraint_is_accepted() {
    let source = login(
        COMPLETE,
        "@must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};",
    );
    assert!(errors(&source).is_empty(), "{:?}", errors(&source));
}

#[test]
fn a_table_that_violates_the_constraint_is_rejected() {
    // The whole point: the table is complete, unambiguous and well-typed. The
    // only thing wrong with it is that it is not what the author asked for.
    let source = login(COMPLETE, "@must Login{u.status==SUSPENDED=>!ALLOW};");
    assert_eq!(errors(&source), ["INVARIANT_VIOLATED"]);

    let reported = diagnostics(&source);
    let violation = reported
        .iter()
        .find(|d| d.code.name == "INVARIANT_VIOLATED")
        .unwrap();
    // A model repairs from this message, so it has to name the case and the
    // outcome, not merely say that something is wrong.
    assert!(violation.message.contains("ADMIN"), "{}", violation.message);
    assert!(
        violation.message.contains("SUSPENDED"),
        "{}",
        violation.message
    );
    assert!(violation.message.contains("ALLOW"), "{}", violation.message);
}

#[test]
fn a_constraint_holds_over_every_combination_not_just_the_first() {
    // GUEST/ACTIVE is fine and comes first; ADMIN/SUSPENDED is the violation.
    // A check that stopped at the first satisfying combination would pass this.
    let source = login(COMPLETE, "@must Login{u.role==ADMIN=>DENY};");
    assert_eq!(errors(&source), ["INVARIANT_VIOLATED"]);
}

#[test]
fn the_outcome_detail_is_not_part_of_the_comparison() {
    // The row says DENY(ERR_SUSPENDED); the constraint says DENY. Forcing the
    // author to repeat the detail would make constraints track row edits, which
    // is the duplication this language exists to avoid.
    let source = login(
        COMPLETE,
        "@must Login{u.status==SUSPENDED&&u.role==GUEST=>DENY};",
    );
    assert!(errors(&source).is_empty(), "{:?}", errors(&source));
}

#[test]
fn several_claims_may_share_one_must() {
    let source = login(
        COMPLETE,
        "@must Login{u.role==ADMIN=>ALLOW,u.status==ACTIVE=>ALLOW};",
    );
    assert!(errors(&source).is_empty(), "{:?}", errors(&source));
}

#[test]
fn a_constraint_that_can_never_apply_is_rejected() {
    // The failure this is here to prevent: a guard that reads as protection and
    // protects nothing. A test that tests nothing looks exactly like a test.
    let source = login(
        COMPLETE,
        "@must Login{u.status==ACTIVE&&u.status==SUSPENDED=>DENY};",
    );
    assert_eq!(errors(&source), ["VACUOUS_CONSTRAINT"]);
}

#[test]
fn a_misspelled_value_cannot_pass_as_a_satisfied_constraint() {
    // `SUSPEND` is not in the enum, so the condition is never true and the
    // author is protected by nothing at all.
    let source = login(COMPLETE, "@must Login{u.status==SUSPEND=>!ALLOW};");
    let found = errors(&source);
    assert!(
        found.contains(&"VACUOUS_CONSTRAINT") || found.contains(&"UNDECLARED_ENUM_VALUE"),
        "{found:?}"
    );
}

#[test]
fn a_negative_claim_against_an_outcome_no_row_produces_is_rejected() {
    // `!DENIED` when every row says DENY: satisfied at every combination, and
    // therefore worthless. The author meant DENY and would never be told.
    let source = login(COMPLETE, "@must Login{u.status==SUSPENDED=>!DENIED};");
    assert_eq!(errors(&source), ["VACUOUS_CONSTRAINT"]);
}

#[test]
fn a_constraint_on_a_table_that_does_not_exist_is_rejected() {
    let source = login(COMPLETE, "@must Logout{u.status==SUSPENDED=>DENY};");
    assert_eq!(errors(&source), ["UNKNOWN_FUNCTION"]);
}

#[test]
fn a_constraint_reading_something_that_is_not_an_axis_is_rejected() {
    // `u.name` is a real field but not an axis of this table, so whether the
    // condition holds is not decidable from the combination. Saying so beats
    // quietly skipping the constraint.
    let source = "@db User{role:Enum[GUEST,ADMIN]!,name:Str!};\
@fn Login(u:User)->Res@table(u.role){[GUEST]=>ALLOW,[ADMIN]=>ALLOW}\
@must Login{u.name==bob=>DENY};";
    assert_eq!(errors(source), ["CONSTRAINT_NOT_CHECKABLE"]);
}

#[test]
fn a_predicate_axis_can_be_used_as_a_condition() {
    let source = "@db Order{total:Int!,limit:Int!};\
@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>REVIEW,[false]=>SHIP}\
@must Ship{o.total>o.limit=>!SHIP};";
    assert!(errors(source).is_empty(), "{:?}", errors(source));

    let broken = "@db Order{total:Int!,limit:Int!};\
@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>SHIP,[false]=>SHIP}\
@must Ship{o.total>o.limit=>!SHIP};";
    assert_eq!(errors(broken), ["INVARIANT_VIOLATED"]);
}

#[test]
fn constraints_survive_a_round_trip_through_the_canonical_text() {
    // The canonical text is a rendering of the AST, and a rendering that drops
    // the author's constraints would hand a model a weaker program than the one
    // that was checked.
    let source = login(
        COMPLETE,
        "@must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};",
    );
    let program = parse(&source, false).expect("parses");
    let rendered = strictir_core::render(&program);
    assert!(rendered.contains("@must"), "{rendered}");
    let again = parse(&rendered, false).expect("the rendering parses");
    assert_eq!(program, again, "rendering lost something: {rendered}");
}

#[test]
fn the_hole_a_model_fills_is_the_case_a_constraint_guards() {
    // The scenario the feature exists for, end to end. An enum grows; the
    // checker reports the hole; a model fills it the wrong way; the human's
    // constraint is what objects.
    let grown = "@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};\
@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED)}\
@must Login{u.status!=ACTIVE=>!ALLOW};";
    assert_eq!(errors(grown), ["MATRIX_INCOMPLETE"]);

    let filled_wrong = "@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};\
@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED),[DELETED]=>ALLOW}\
@must Login{u.status!=ACTIVE=>!ALLOW};";
    assert_eq!(errors(filled_wrong), ["INVARIANT_VIOLATED"]);

    let filled_right = "@db User{status:Enum[ACTIVE,SUSPENDED,DELETED]!};\
@fn Login(u:User)->Res@table(u.status){[ACTIVE]=>ALLOW,[SUSPENDED]=>DENY(ERR_SUSPENDED),[DELETED]=>DENY(ERR_DELETED)}\
@must Login{u.status!=ACTIVE=>!ALLOW};";
    assert!(
        errors(filled_right).is_empty(),
        "{:?}",
        errors(filled_right)
    );
}
