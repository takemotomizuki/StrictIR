/* StrictIR C ABI.
 *
 * Hand-written rather than generated: the surface is five functions, and a
 * binding generator would be a dependency for every host that vendors this.
 * crates/strictir-ffi/tests/header.rs checks that this file and the Rust
 * signatures still agree.
 *
 * Ownership:
 *   strictir_load          -> handle or NULL; release with strictir_free
 *   strictir_eval          -> string owned by the caller; release with
 *                             strictir_string_free (never free(3))
 *   strictir_last_error    -> string owned by the library, valid until the next
 *                             failing call on the same thread; copy to keep it
 *
 * Errors are the same ch.6 self-correction JSON the CLI prints, so a host can
 * hand it straight back to the model that wrote the program.
 */

#ifndef STRICTIR_H
#define STRICTIR_H

#ifdef __cplusplus
extern "C" {
#endif

typedef struct StrictirProgram StrictirProgram;

/* Parse and check `source`. Returns NULL on rejection. */
StrictirProgram *strictir_load(const char *source, int allow_trailing_newline);

/* The last failure on this thread, as JSON, or NULL. Borrowed. */
const char *strictir_last_error(void);

/* Evaluate `function` against a flat JSON object of field values, e.g.
 * {"u.role":"ADMIN","u.status":"SUSPENDED"}. Returns NULL on failure. */
char *strictir_eval(StrictirProgram *program, const char *function,
                    const char *bindings_json);

/* Release a string returned by strictir_eval. */
void strictir_string_free(char *text);

/* Release a program returned by strictir_load. */
void strictir_free(StrictirProgram *program);

#ifdef __cplusplus
}
#endif

#endif /* STRICTIR_H */
