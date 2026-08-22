//! The C ABI, exercised the way a host process uses it.
//!
//! These call the exported symbols directly rather than through `dlopen`: the
//! calling convention is the same, and what needs checking is the contract --
//! null on failure, JSON in `strictir_last_error`, no leaked or double-freed
//! strings -- not the dynamic loader. `examples/embed/python/embed.py` covers
//! the loaded-library path from outside Rust.

use std::ffi::{c_char, CStr, CString};

use strictir::*;

const LOGIN: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}";

fn c(text: &str) -> CString {
    CString::new(text).expect("no NUL")
}

fn last_error() -> String {
    let ptr = strictir_last_error();
    assert!(!ptr.is_null(), "a failure must leave an error behind");
    unsafe { CStr::from_ptr(ptr) }
        .to_string_lossy()
        .into_owned()
}

fn take(ptr: *mut c_char) -> String {
    assert!(!ptr.is_null(), "expected a string: {}", last_error());
    let text = unsafe { CStr::from_ptr(ptr) }
        .to_string_lossy()
        .into_owned();
    unsafe { strictir_string_free(ptr) };
    text
}

fn eval(program: *mut StrictirProgram, bindings: &str) -> String {
    take(unsafe { strictir_eval(program, c("Login").as_ptr(), c(bindings).as_ptr()) })
}

#[test]
fn a_host_can_load_a_program_and_decide_with_it() {
    let program = unsafe { strictir_load(c(LOGIN).as_ptr(), 0) };
    assert!(!program.is_null(), "{}", last_error());

    assert_eq!(
        eval(program, r#"{"u.role":"ADMIN","u.status":"SUSPENDED"}"#),
        "ALLOW"
    );
    assert_eq!(
        eval(program, r#"{"u.role":"GUEST","u.status":"SUSPENDED"}"#),
        "DENY(ERR_SUSPENDED)"
    );
    unsafe { strictir_free(program) };
}

#[test]
fn a_rejected_program_returns_null_and_says_why() {
    let bad = "@db U{r:Enum[A,B]!,s:Enum[X,Y]!};@fn F(u:U)->R@table(u.r,u.s){[A,*]=>OK}";
    let program = unsafe { strictir_load(c(bad).as_ptr(), 0) };
    assert!(program.is_null(), "an incomplete table must not load");
    let error = last_error();
    assert!(error.contains("MATRIX_INCOMPLETE"), "{error}");
    // The host hands this back to whoever wrote the program, so the remedy
    // has to travel with it.
    assert!(error.contains("\"fix\""), "{error}");
}

#[test]
fn predicate_axes_are_evaluated_by_the_runtime() {
    // The host passes field values, not axis values: re-implementing
    // `o.total>o.limit` in every host is how the guarantee gets lost.
    let source = "@db Order{total:Int!,limit:Int!};\
@fn Ship(o:Order)->Res@table(o.total>o.limit){[true]=>REVIEW,[false]=>SHIP}";
    let program = unsafe { strictir_load(c(source).as_ptr(), 0) };
    assert!(!program.is_null(), "{}", last_error());
    let call =
        |json: &str| take(unsafe { strictir_eval(program, c("Ship").as_ptr(), c(json).as_ptr()) });
    assert_eq!(call(r#"{"o.total":10,"o.limit":100}"#), "SHIP");
    assert_eq!(call(r#"{"o.total":500,"o.limit":100}"#), "REVIEW");
    unsafe { strictir_free(program) };
}

#[test]
fn a_missing_value_is_reported_rather_than_guessed() {
    let program = unsafe { strictir_load(c(LOGIN).as_ptr(), 0) };
    let outcome = unsafe {
        strictir_eval(
            program,
            c("Login").as_ptr(),
            c(r#"{"u.role":"ADMIN"}"#).as_ptr(),
        )
    };
    assert!(outcome.is_null(), "a half-supplied call must not decide");
    let error = last_error();
    assert!(error.contains("MISSING_BINDING"), "{error}");
    unsafe { strictir_free(program) };
}

#[test]
fn malformed_bindings_are_refused_with_a_reason() {
    let program = unsafe { strictir_load(c(LOGIN).as_ptr(), 0) };
    for json in [r#"{"u.role":1.5}"#, "not json", r#"{"u.role":["ADMIN"]}"#] {
        let outcome = unsafe { strictir_eval(program, c("Login").as_ptr(), c(json).as_ptr()) };
        assert!(outcome.is_null(), "{json} should be refused");
        assert!(last_error().contains("bindings"), "{}", last_error());
    }
    unsafe { strictir_free(program) };
}

#[test]
fn null_pointers_are_errors_rather_than_crashes() {
    assert!(unsafe { strictir_load(std::ptr::null(), 0) }.is_null());
    assert!(last_error().contains("null"));
    assert!(
        unsafe { strictir_eval(std::ptr::null_mut(), c("F").as_ptr(), c("{}").as_ptr()) }.is_null()
    );
    // Freeing null is a no-op, as it is in C.
    unsafe { strictir_free(std::ptr::null_mut()) };
    unsafe { strictir_string_free(std::ptr::null_mut()) };
}

#[test]
fn the_header_matches_the_exported_signatures() {
    // A header that has drifted from the library is worse than no header: the
    // host compiles, links, and reads whatever the ABI happens to place there.
    let header =
        std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/include/strictir.h"))
            .expect("include/strictir.h");
    for declaration in [
        "StrictirProgram *strictir_load(const char *source, int allow_trailing_newline);",
        "const char *strictir_last_error(void);",
        "char *strictir_eval(StrictirProgram *program, const char *function,\n                    const char *bindings_json);",
        "void strictir_string_free(char *text);",
        "void strictir_free(StrictirProgram *program);",
    ] {
        assert!(
            header.contains(declaration),
            "include/strictir.h no longer declares:\n{declaration}"
        );
    }

    // And nothing beyond those five, so an export cannot be added silently.
    let source = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/src/lib.rs"))
        .expect("src/lib.rs");
    let exported = source.matches("#[no_mangle]").count();
    assert_eq!(
        exported, 5,
        "the library exports {exported} symbols; the header declares 5"
    );
}
