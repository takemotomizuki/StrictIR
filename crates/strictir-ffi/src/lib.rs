//! C ABI for embedding StrictIR.
//!
//! A language that can only be used from its own CLI is a CLI. This is the
//! surface a host process links against: load a program once, evaluate it many
//! times, and read failures as the same self-correction JSON the CLI prints.
//!
//! The surface is five functions, and the ownership rules are stated rather
//! than implied:
//!
//! * `strictir_load` returns a handle, or null. On null, `strictir_last_error`
//!   describes why; the handle is released with `strictir_free`.
//! * `strictir_eval` returns a C string owned by the caller, released with
//!   `strictir_string_free`. Never free it with the host's allocator.
//! * `strictir_last_error` returns a borrowed string owned by this library,
//!   valid until the next failing call on the same thread. Copy it to keep it.
//!
//! Every entry point catches unwinds: a panic crossing into a host process is
//! undefined behaviour, and a decision engine that can take down its caller is
//! not embeddable.

use std::cell::RefCell;
use std::ffi::{c_char, c_int, CStr, CString};
use std::panic::{catch_unwind, AssertUnwindSafe};

use strictir_core::check::check;
use strictir_core::diag::{response_json, Diagnostic};
use strictir_core::eval::evaluate;
use strictir_core::json::parse_bindings;
use strictir_core::parser::parse;
use strictir_core::Program;

/// An opaque handle to a checked program.
pub struct StrictirProgram {
    program: Program,
}

thread_local! {
    /// Held so `strictir_last_error` can hand out a pointer that stays valid
    /// until the next failure on this thread.
    static LAST_ERROR: RefCell<Option<CString>> = const { RefCell::new(None) };
}

fn set_error(message: impl Into<Vec<u8>>) {
    let text = CString::new(message).unwrap_or_else(|_| c"error contained a NUL byte".into());
    LAST_ERROR.with(|slot| *slot.borrow_mut() = Some(text));
}

fn set_error_from(found: &[Diagnostic]) {
    set_error(response_json(found, None));
}

fn clear_error() {
    LAST_ERROR.with(|slot| *slot.borrow_mut() = None);
}

/// Run `body`, turning a panic into the same failure a host already handles.
fn guarded<T>(null: T, body: impl FnOnce() -> T) -> T {
    match catch_unwind(AssertUnwindSafe(body)) {
        Ok(value) => value,
        Err(_) => {
            set_error(
                r#"{"status":"COMPILE_ERROR","error_code":"INTERNAL_PANIC","fix":"Report this program; the checker should never panic."}"#,
            );
            null
        }
    }
}

/// Borrow a C string, recording an error and returning None when it is unusable.
///
/// # Safety
/// `ptr` must be null or a NUL-terminated string valid for the call.
unsafe fn borrow<'a>(ptr: *const c_char, what: &str) -> Option<&'a str> {
    if ptr.is_null() {
        set_error(format!("{what} pointer is null"));
        return None;
    }
    match CStr::from_ptr(ptr).to_str() {
        Ok(text) => Some(text),
        Err(_) => {
            set_error(format!("{what} is not valid UTF-8"));
            None
        }
    }
}

/// Parse and check `source`. Returns null on rejection; see `strictir_last_error`.
///
/// # Safety
/// `source` must be a NUL-terminated UTF-8 string.
#[no_mangle]
pub unsafe extern "C" fn strictir_load(
    source: *const c_char,
    allow_trailing_newline: c_int,
) -> *mut StrictirProgram {
    guarded(std::ptr::null_mut(), || {
        let Some(text) = borrow(source, "source") else {
            return std::ptr::null_mut();
        };
        let program = match parse(text, allow_trailing_newline != 0) {
            Ok(program) => program,
            Err(diagnostic) => {
                set_error_from(&[*diagnostic]);
                return std::ptr::null_mut();
            }
        };
        let found = check(&program);
        if found.iter().any(Diagnostic::is_error) {
            set_error_from(&found);
            return std::ptr::null_mut();
        }
        clear_error();
        Box::into_raw(Box::new(StrictirProgram { program }))
    })
}

/// The last failure on this thread, as ch.6 self-correction JSON, or null.
///
/// The pointer is owned by this library and is valid until the next failing
/// call on the same thread.
#[no_mangle]
pub extern "C" fn strictir_last_error() -> *const c_char {
    LAST_ERROR.with(|slot| match slot.borrow().as_ref() {
        Some(text) => text.as_ptr(),
        None => std::ptr::null(),
    })
}

/// Evaluate `function` against a flat JSON object of field values.
///
/// Returns the outcome (`"ALLOW"`, `"DENY(ERR_SUSPENDED)"`) as a string the
/// caller must release with `strictir_string_free`, or null on failure.
///
/// # Safety
/// `program` must come from `strictir_load` and not yet be freed; `function`
/// and `bindings_json` must be NUL-terminated UTF-8 strings.
#[no_mangle]
pub unsafe extern "C" fn strictir_eval(
    program: *mut StrictirProgram,
    function: *const c_char,
    bindings_json: *const c_char,
) -> *mut c_char {
    guarded(std::ptr::null_mut(), || {
        if program.is_null() {
            set_error("program pointer is null");
            return std::ptr::null_mut();
        }
        let handle = &*program;
        let (Some(name), Some(json)) = (
            borrow(function, "function"),
            borrow(bindings_json, "bindings"),
        ) else {
            return std::ptr::null_mut();
        };
        let bindings = match parse_bindings(json) {
            Ok(bindings) => bindings,
            Err(message) => {
                set_error(format!("bindings: {message}"));
                return std::ptr::null_mut();
            }
        };
        match evaluate(&handle.program, name, &bindings) {
            Ok(outcome) => {
                clear_error();
                match CString::new(outcome.text()) {
                    Ok(text) => text.into_raw(),
                    Err(_) => {
                        set_error("outcome contained a NUL byte");
                        std::ptr::null_mut()
                    }
                }
            }
            Err(diagnostic) => {
                set_error_from(&[*diagnostic]);
                std::ptr::null_mut()
            }
        }
    })
}

/// Release a string returned by this library.
///
/// # Safety
/// `text` must come from `strictir_eval` and not yet be freed.
#[no_mangle]
pub unsafe extern "C" fn strictir_string_free(text: *mut c_char) {
    if !text.is_null() {
        drop(CString::from_raw(text));
    }
}

/// Release a program returned by `strictir_load`.
///
/// # Safety
/// `program` must come from `strictir_load` and not yet be freed.
#[no_mangle]
pub unsafe extern "C" fn strictir_free(program: *mut StrictirProgram) {
    if !program.is_null() {
        drop(Box::from_raw(program));
    }
}
