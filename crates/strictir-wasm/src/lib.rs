//! WebAssembly build, for hosts that cannot load a native module.
//!
//! No `wasm-bindgen`: the calling convention below is small enough to state in
//! a paragraph, and a build that needs a toolchain plus a generated glue file
//! is not the "runs anywhere" story the WASM target exists for.
//!
//! # Calling convention
//!
//! Strings cross the boundary as length-prefixed byte buffers in linear memory:
//! four bytes of little-endian length, then that many bytes of UTF-8. The host
//! allocates with `strictir_alloc(len)`, writes its bytes, calls, and reads the
//! returned buffer the same way.
//!
//! * `strictir_alloc(len) -> ptr`, `strictir_dealloc(ptr, len)` -- host memory.
//! * `strictir_load(ptr, len, allow_trailing_newline) -> handle` -- 0 on
//!   failure; `strictir_last_error()` then points at the JSON.
//! * `strictir_eval(handle, fn_ptr, fn_len, json_ptr, json_len) -> buffer`
//!   -- 0 on failure. Release with `strictir_buffer_free`.
//! * `strictir_last_error() -> buffer` -- 0 when the last call succeeded.
//!   Owned by the module; valid until the next failing call.
//! * `strictir_free(handle)` -- release a program.
//!
//! Handles are indices into a table rather than pointers, so a host that passes
//! a stale or invented handle gets an error instead of a read of arbitrary
//! memory. There is nothing to catch a panic with here -- `wasm32-unknown-
//! unknown` aborts -- so the boundary refuses bad input rather than trusting it.

use std::cell::RefCell;

use strictir_core::check::check;
use strictir_core::diag::{response_json, Diagnostic};
use strictir_core::eval::evaluate;
use strictir_core::json::parse_bindings;
use strictir_core::parser::parse;
use strictir_core::Program;

thread_local! {
    static PROGRAMS: RefCell<Vec<Option<Program>>> = const { RefCell::new(Vec::new()) };
    static LAST_ERROR: RefCell<Option<Vec<u8>>> = const { RefCell::new(None) };
}

/// Allocate `len` bytes for the host to write into.
///
/// # Safety
/// The returned pointer must be released with `strictir_dealloc` and the same
/// length, or handed to a function documented as taking ownership.
#[no_mangle]
pub extern "C" fn strictir_alloc(len: usize) -> *mut u8 {
    let mut buffer = Vec::<u8>::with_capacity(len);
    let ptr = buffer.as_mut_ptr();
    std::mem::forget(buffer);
    ptr
}

/// Release memory from `strictir_alloc`.
///
/// # Safety
/// `ptr` must come from `strictir_alloc` with the same `len`, unfreed.
#[no_mangle]
pub unsafe extern "C" fn strictir_dealloc(ptr: *mut u8, len: usize) {
    if !ptr.is_null() {
        drop(Vec::from_raw_parts(ptr, 0, len));
    }
}

/// Release a buffer returned by this module.
///
/// # Safety
/// `ptr` must be a buffer this module returned, unfreed.
#[no_mangle]
pub unsafe extern "C" fn strictir_buffer_free(ptr: *mut u8) {
    if ptr.is_null() {
        return;
    }
    let len = u32::from_le_bytes([*ptr, *ptr.add(1), *ptr.add(2), *ptr.add(3)]) as usize;
    drop(Vec::from_raw_parts(ptr, 4 + len, 4 + len));
}

/// Pack bytes as a length-prefixed buffer the host can read.
fn buffer(bytes: &[u8]) -> *mut u8 {
    let mut out = Vec::with_capacity(4 + bytes.len());
    out.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
    out.extend_from_slice(bytes);
    out.shrink_to_fit();
    let ptr = out.as_mut_ptr();
    std::mem::forget(out);
    ptr
}

/// Borrow a host string, or record why it cannot be read.
///
/// # Safety
/// `ptr`/`len` must describe initialised memory inside this module's heap.
unsafe fn borrow<'a>(ptr: *const u8, len: usize, what: &str) -> Option<&'a str> {
    if ptr.is_null() {
        set_error(format!("{what} pointer is null").into_bytes());
        return None;
    }
    match std::str::from_utf8(std::slice::from_raw_parts(ptr, len)) {
        Ok(text) => Some(text),
        Err(_) => {
            set_error(format!("{what} is not valid UTF-8").into_bytes());
            None
        }
    }
}

fn set_error(bytes: Vec<u8>) {
    LAST_ERROR.with(|slot| *slot.borrow_mut() = Some(bytes));
}

fn clear_error() {
    LAST_ERROR.with(|slot| *slot.borrow_mut() = None);
}

/// The last failure, as ch.6 self-correction JSON, or 0.
#[no_mangle]
pub extern "C" fn strictir_last_error() -> *mut u8 {
    LAST_ERROR.with(|slot| match slot.borrow().as_ref() {
        Some(bytes) => buffer(bytes),
        None => std::ptr::null_mut(),
    })
}

/// Parse and check a program. Returns a handle, or 0 on rejection.
///
/// # Safety
/// `ptr`/`len` must describe a UTF-8 string in this module's memory.
#[no_mangle]
pub unsafe extern "C" fn strictir_load(
    ptr: *const u8,
    len: usize,
    allow_trailing_newline: i32,
) -> u32 {
    let Some(source) = borrow(ptr, len, "source") else {
        return 0;
    };
    let program = match parse(source, allow_trailing_newline != 0) {
        Ok(program) => program,
        Err(diagnostic) => {
            set_error(response_json(&[*diagnostic], None).into_bytes());
            return 0;
        }
    };
    let found = check(&program);
    if found.iter().any(Diagnostic::is_error) {
        set_error(response_json(&found, None).into_bytes());
        return 0;
    }
    clear_error();
    PROGRAMS.with(|slot| {
        let mut programs = slot.borrow_mut();
        programs.push(Some(program));
        // Handles are 1-based so that 0 can mean failure.
        programs.len() as u32
    })
}

/// Release a program handle.
#[no_mangle]
pub extern "C" fn strictir_free(handle: u32) {
    PROGRAMS.with(|slot| {
        if let Some(entry) = slot.borrow_mut().get_mut(handle.wrapping_sub(1) as usize) {
            *entry = None;
        }
    });
}

/// Evaluate a function against a flat JSON object of field values.
///
/// Returns a length-prefixed buffer with the outcome, or 0 on failure.
///
/// # Safety
/// Both pointer/length pairs must describe UTF-8 strings in this module's
/// memory, and `handle` must come from `strictir_load`.
#[no_mangle]
pub unsafe extern "C" fn strictir_eval(
    handle: u32,
    function_ptr: *const u8,
    function_len: usize,
    json_ptr: *const u8,
    json_len: usize,
) -> *mut u8 {
    let (Some(name), Some(json)) = (
        borrow(function_ptr, function_len, "function"),
        borrow(json_ptr, json_len, "bindings"),
    ) else {
        return std::ptr::null_mut();
    };
    let bindings = match parse_bindings(json) {
        Ok(bindings) => bindings,
        Err(message) => {
            set_error(format!("bindings: {message}").into_bytes());
            return std::ptr::null_mut();
        }
    };
    PROGRAMS.with(|slot| {
        let programs = slot.borrow();
        let Some(Some(program)) = programs.get(handle.wrapping_sub(1) as usize) else {
            set_error(format!("no program for handle {handle}").into_bytes());
            return std::ptr::null_mut();
        };
        match evaluate(program, name, &bindings) {
            Ok(outcome) => {
                clear_error();
                buffer(outcome.text().as_bytes())
            }
            Err(diagnostic) => {
                set_error(response_json(&[*diagnostic], None).into_bytes());
                std::ptr::null_mut()
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const LOGIN: &str = "@db User{role:Enum[GUEST,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};\
@fn Login(u:User)->Res@table(u.role,u.status)\
{[ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,[*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}";

    /// Read a length-prefixed buffer the way a host does, then release it.
    fn read(ptr: *mut u8) -> String {
        assert!(!ptr.is_null(), "expected a buffer");
        unsafe {
            let len = u32::from_le_bytes([*ptr, *ptr.add(1), *ptr.add(2), *ptr.add(3)]) as usize;
            let text = String::from_utf8(std::slice::from_raw_parts(ptr.add(4), len).to_vec())
                .expect("utf-8");
            strictir_buffer_free(ptr);
            text
        }
    }

    fn load(source: &str) -> u32 {
        unsafe { strictir_load(source.as_ptr(), source.len(), 0) }
    }

    fn eval(handle: u32, json: &str) -> *mut u8 {
        unsafe { strictir_eval(handle, "Login".as_ptr(), 5, json.as_ptr(), json.len()) }
    }

    #[test]
    fn a_host_decides_through_the_linear_memory_convention() {
        let handle = load(LOGIN);
        assert_ne!(handle, 0, "{}", read(strictir_last_error()));
        assert_eq!(
            read(eval(handle, r#"{"u.role":"ADMIN","u.status":"SUSPENDED"}"#)),
            "ALLOW"
        );
        assert_eq!(
            read(eval(handle, r#"{"u.role":"GUEST","u.status":"SUSPENDED"}"#)),
            "DENY(ERR_SUSPENDED)"
        );
        strictir_free(handle);
    }

    #[test]
    fn a_rejected_program_gives_handle_zero_and_json() {
        let handle = load("@db U{r:Enum[A,B]!};@fn F(u:U)->R@table(u.r){[A]=>OK}");
        assert_eq!(handle, 0);
        let error = read(strictir_last_error());
        assert!(error.contains("MATRIX_INCOMPLETE"), "{error}");
        assert!(error.contains("\"fix\""), "{error}");
    }

    #[test]
    fn a_stale_or_invented_handle_is_an_error_not_a_read() {
        let handle = load(LOGIN);
        strictir_free(handle);
        assert!(eval(handle, r#"{"u.role":"ADMIN","u.status":"ACTIVE"}"#).is_null());
        assert!(read(strictir_last_error()).contains("no program for handle"));
        assert!(eval(9999, "{}").is_null());
    }

    #[test]
    fn a_successful_call_clears_the_previous_error() {
        assert_eq!(load("@db U{"), 0);
        assert!(!strictir_last_error().is_null());
        let handle = load(LOGIN);
        assert!(
            strictir_last_error().is_null(),
            "a stale error would be read as this call's failure"
        );
        strictir_free(handle);
    }
}
