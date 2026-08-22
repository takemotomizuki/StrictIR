#!/usr/bin/env python3
"""Call StrictIR from Python through the C ABI.

This is the claim being checked: a host in another language loads a `.sir`
policy, decides with it, and gets the same self-correction JSON the CLI prints
when something is wrong. Nothing here is Python-specific -- the same five
functions are what Node, Go or Ruby would bind.

    cargo build -p strictir-ffi
    python3 examples/embed/python/embed.py
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def library() -> ctypes.CDLL:
    """Load the shared library, building it if it is not there yet."""
    names = ("libstrictir.so", "libstrictir.dylib", "strictir.dll")
    for profile in ("release", "debug"):
        for name in names:
            path = os.path.join(ROOT, "target", profile, name)
            if os.path.exists(path):
                return declare(ctypes.CDLL(path))
    subprocess.run(["cargo", "build", "-q", "-p", "strictir-ffi"], cwd=ROOT, check=True)
    return library()


def declare(lib: ctypes.CDLL) -> ctypes.CDLL:
    """Restate include/strictir.h for ctypes.

    Without argtypes, ctypes truncates pointers to 32 bits on 64-bit builds and
    the failure looks like a corrupt program rather than a missing declaration.
    """
    lib.strictir_load.argtypes = [ctypes.c_char_p, ctypes.c_int]
    lib.strictir_load.restype = ctypes.c_void_p
    lib.strictir_last_error.argtypes = []
    lib.strictir_last_error.restype = ctypes.c_char_p
    lib.strictir_eval.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    lib.strictir_eval.restype = ctypes.c_void_p
    lib.strictir_string_free.argtypes = [ctypes.c_void_p]
    lib.strictir_string_free.restype = None
    lib.strictir_free.argtypes = [ctypes.c_void_p]
    lib.strictir_free.restype = None
    return lib


class Rejected(Exception):
    """The compiler refused the program, or the call. Carries the ch.6 JSON."""

    def __init__(self, payload: dict):
        super().__init__(payload.get("error_code", "REJECTED"))
        self.payload = payload

    @property
    def fix(self) -> str:
        return self.payload.get("fix", "")


class Policy:
    def __init__(self, lib: ctypes.CDLL, source: str):
        self._lib = lib
        handle = lib.strictir_load(source.encode(), 0)
        if not handle:
            raise Rejected(self._last_error())
        self._handle = handle

    def _last_error(self) -> dict:
        raw = self._lib.strictir_last_error()
        if raw is None:
            return {"error_code": "UNKNOWN"}
        try:
            return json.loads(raw.decode())
        except json.JSONDecodeError:
            return {"error_code": "UNKNOWN", "message": raw.decode()}

    def decide(self, function: str, **fields) -> str:
        pointer = self._lib.strictir_eval(
            self._handle, function.encode(), json.dumps(fields).encode()
        )
        if not pointer:
            raise Rejected(self._last_error())
        try:
            return ctypes.cast(pointer, ctypes.c_char_p).value.decode()
        finally:
            self._lib.strictir_string_free(pointer)

    def close(self) -> None:
        self._lib.strictir_free(self._handle)
        self._handle = None


def main() -> int:
    lib = library()

    with open(os.path.join(ROOT, "examples", "login.sir"), encoding="utf-8") as handle:
        login = Policy(lib, handle.read())

    decisions = [
        (dict(**{"u.role": "ADMIN", "u.status": "SUSPENDED"}), "ALLOW"),
        (dict(**{"u.role": "GUEST", "u.status": "SUSPENDED"}), "DENY(ERR_SUSPENDED)"),
        (dict(**{"u.role": "STAFF", "u.status": "DELETED"}), "DENY(ERR_DELETED)"),
        (dict(**{"u.role": "GUEST", "u.status": "ACTIVE"}), "ALLOW"),
    ]
    failures = 0
    for fields, want in decisions:
        got = login.decide("Login", **fields)
        mark = "ok " if got == want else "FAIL"
        if got != want:
            failures += 1
        print(f"{mark} Login({fields}) = {got}")
    login.close()

    # A predicate axis: the host passes the fields, and the runtime does the
    # comparison. Recomputing `o.total>o.limit` here is exactly the duplication
    # the language exists to remove.
    with open(os.path.join(ROOT, "examples", "order.sir"), encoding="utf-8") as handle:
        ship = Policy(lib, handle.read())
    got = ship.decide("Ship", **{
        "o.paid": True, "o.total": 500, "o.limit": 100, "o.region": "JP",
    })
    print(f"{'ok ' if got == 'REVIEW(ERR_OVER_LIMIT)' else 'FAIL'} Ship(over limit) = {got}")
    failures += got != "REVIEW(ERR_OVER_LIMIT)"
    ship.close()

    # And a rejection, which is the part a host actually has to handle: the
    # error carries what to change, so it can go straight back to whoever
    # wrote the policy.
    try:
        Policy(lib, "@db U{r:Enum[A,B]!};@fn F(u:U)->R@table(u.r){[A]=>OK}")
    except Rejected as rejected:
        print(f"ok  rejected: {rejected.payload['error_code']}")
        print(f"    missing: {rejected.payload.get('details', {}).get('missing_patterns')}")
        print(f"    fix: {rejected.fix}")
    else:
        print("FAIL an incomplete table was accepted")
        failures += 1

    print("\nembedding works" if not failures else f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
