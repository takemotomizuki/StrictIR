//! The two things about `@must` that a case in `docs/CASES.md` cannot say.
//!
//! Everything else about constraints -- which programs pass, which are refused
//! and with what code -- lives there, where it reads as a requirement and a
//! human can confirm it. Repeating those here would not be a double check: a
//! Rust assertion naming the diagnostic that the code beside it pushes fails in
//! exactly the same cases as the code, so it says nothing the checker does not
//! already say about itself.
//!
//! What remains is what takes a different path. The round trip compares two
//! renderings of one syntax tree, and the message test reads text a case format
//! has no way to demand.

use strictir_core::check::check;
use strictir_core::parser::parse;

const GUARDED: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}\
@must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};";

#[test]
fn constraints_survive_a_round_trip_through_the_canonical_text() {
    // The canonical text is a rendering of the syntax tree, and a rendering
    // that dropped the author's constraints would hand a model a weaker
    // program than the one that was checked.
    let program = parse(GUARDED, false).expect("parses");
    let rendered = strictir_core::render(&program);
    assert!(rendered.contains("@must"), "{rendered}");
    let again = parse(&rendered, false).expect("the rendering parses");
    assert_eq!(program, again, "rendering lost something: {rendered}");
}

#[test]
fn a_violation_names_the_case_and_the_outcome() {
    // A model repairs from this message. "Something is wrong" is not a repair
    // instruction; the combination and the decision it made are.
    let violating = GUARDED.replace(
        "@must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};",
        "@must Login{u.status==SUSPENDED=>!ALLOW};",
    );
    let program = parse(&violating, false).expect("parses");
    let found = check(&program);
    let violation = found
        .iter()
        .find(|d| d.code.name == "INVARIANT_VIOLATED")
        .expect("the table allows a suspended admin");
    for expected in ["ADMIN", "SUSPENDED", "ALLOW"] {
        assert!(
            violation.message.contains(expected),
            "message does not name {expected}: {}",
            violation.message
        );
    }
}
