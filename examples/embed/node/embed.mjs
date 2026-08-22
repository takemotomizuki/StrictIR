// Call StrictIR from Node through WebAssembly.
//
// No native module, no npm dependency, no generated glue: the module exports
// six functions and the convention is length-prefixed buffers in linear memory
// (see crates/strictir-wasm/src/lib.rs). The same file runs in a browser or at
// an edge worker with only the fetch changed.
//
//     rustup target add wasm32-unknown-unknown
//     cargo build -p strictir-wasm --target wasm32-unknown-unknown --release
//     node examples/embed/node/embed.mjs

import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const WASM = join(
  ROOT,
  "target/wasm32-unknown-unknown/release/strictir_wasm.wasm",
);

class Rejected extends Error {
  constructor(payload) {
    super(payload.error_code ?? "REJECTED");
    this.payload = payload;
  }
  get fix() {
    return this.payload.fix ?? "";
  }
}

class StrictIR {
  static async load(path) {
    const { instance } = await WebAssembly.instantiate(await readFile(path), {});
    return new StrictIR(instance.exports);
  }

  constructor(exports) {
    this.x = exports;
    this.encoder = new TextEncoder();
    this.decoder = new TextDecoder();
  }

  // Copy a string into the module's heap. The caller frees it: the module
  // never takes ownership of host-written bytes.
  #write(text) {
    const bytes = this.encoder.encode(text);
    const ptr = this.x.strictir_alloc(bytes.length);
    new Uint8Array(this.x.memory.buffer, ptr, bytes.length).set(bytes);
    return { ptr, len: bytes.length };
  }

  #free({ ptr, len }) {
    this.x.strictir_dealloc(ptr, len);
  }

  // Read a length-prefixed buffer the module returned, and release it.
  #read(ptr) {
    if (ptr === 0) return null;
    const view = new DataView(this.x.memory.buffer);
    const len = view.getUint32(ptr, true);
    const bytes = new Uint8Array(this.x.memory.buffer, ptr + 4, len).slice();
    this.x.strictir_buffer_free(ptr);
    return this.decoder.decode(bytes);
  }

  #lastError() {
    const raw = this.#read(this.x.strictir_last_error());
    if (raw === null) return { error_code: "UNKNOWN" };
    try {
      return JSON.parse(raw);
    } catch {
      return { error_code: "UNKNOWN", message: raw };
    }
  }

  policy(source) {
    const buffer = this.#write(source);
    const handle = this.x.strictir_load(buffer.ptr, buffer.len, 0);
    this.#free(buffer);
    if (handle === 0) throw new Rejected(this.#lastError());
    return handle;
  }

  decide(handle, fn, fields) {
    const name = this.#write(fn);
    const json = this.#write(JSON.stringify(fields));
    const out = this.x.strictir_eval(handle, name.ptr, name.len, json.ptr, json.len);
    this.#free(name);
    this.#free(json);
    if (out === 0) throw new Rejected(this.#lastError());
    return this.#read(out);
  }

  free(handle) {
    this.x.strictir_free(handle);
  }
}

const sir = await StrictIR.load(WASM);
let failures = 0;

const check = (label, got, want) => {
  const ok = got === want;
  if (!ok) failures += 1;
  console.log(`${ok ? "ok " : "FAIL"} ${label} = ${got}`);
};

const login = sir.policy(await readFile(join(ROOT, "examples/login.sir"), "utf8"));
check("Login(ADMIN, SUSPENDED)", sir.decide(login, "Login", { "u.role": "ADMIN", "u.status": "SUSPENDED" }), "ALLOW");
check("Login(GUEST, SUSPENDED)", sir.decide(login, "Login", { "u.role": "GUEST", "u.status": "SUSPENDED" }), "DENY(ERR_SUSPENDED)");
check("Login(STAFF, DELETED)", sir.decide(login, "Login", { "u.role": "STAFF", "u.status": "DELETED" }), "DENY(ERR_DELETED)");
check("Login(GUEST, ACTIVE)", sir.decide(login, "Login", { "u.role": "GUEST", "u.status": "ACTIVE" }), "ALLOW");
sir.free(login);

// A predicate axis: the host passes fields, the module does the comparison.
const ship = sir.policy(await readFile(join(ROOT, "examples/order.sir"), "utf8"));
check(
  "Ship(over limit)",
  sir.decide(ship, "Ship", { "o.paid": true, "o.total": 500, "o.limit": 100, "o.region": "JP" }),
  "REVIEW(ERR_OVER_LIMIT)",
);
sir.free(ship);

// The rejection path, which is what a host actually has to handle.
try {
  sir.policy("@db U{r:Enum[A,B]!};@fn F(u:U)->R@table(u.r){[A]=>OK}");
  console.log("FAIL an incomplete table was accepted");
  failures += 1;
} catch (error) {
  if (!(error instanceof Rejected)) throw error;
  console.log(`ok  rejected: ${error.payload.error_code}`);
  console.log(`    missing: ${JSON.stringify(error.payload.details?.missing_patterns)}`);
  console.log(`    fix: ${error.fix}`);
}

console.log(failures ? `\n${failures} failure(s)` : "\nembedding works");
process.exit(failures ? 1 : 0);
