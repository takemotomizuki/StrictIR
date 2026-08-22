"""Diagnostic codes and the AI self-correction response format (requirements ch.6).

The response shape is designed so a model can repair its own output from the
smallest possible read: the primary error is hoisted to the top level exactly as
specified in section 6.1, and the complete diagnostic list follows underneath for
callers that want everything in one pass.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"


class Category(str, Enum):
    SYNTAX_ERROR = "SYNTAX_ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    WARNING = "WARNING"


@dataclass(frozen=True)
class CodeSpec:
    """Static description of one diagnostic code."""

    code: str
    severity: Severity
    category: Category
    requirement: str
    summary: str
    # What to change to clear this diagnostic. The ch.6 protocol exists so a
    # model can repair its own output from the smallest possible read, and a
    # code name alone does not say what to do -- so the remedy travels with the
    # error rather than living only in a reference document the reader may not
    # have loaded.
    fix: str = ""


def _spec(*args) -> CodeSpec:
    return CodeSpec(*args)


# --------------------------------------------------------------------------
# Registry. `requirement` ties every code back to the requirements document so
# the mapping stays auditable as the implementation grows.
# --------------------------------------------------------------------------
CODES: dict[str, CodeSpec] = {
    spec.code: spec
    for spec in [
        # REQ-SYN-001 / 002 / 004, surfaced as REQ-VAL-001.
        _spec("NEWLINE_NOT_ALLOWED", Severity.ERROR, Category.SYNTAX_ERROR,
              "REQ-SYN-001", "Source contains a newline; StrictIR is a single-line stream.",
              "Emit the whole program on one line; join declarations with ';'."),
        _spec("COMMENT_NOT_ALLOWED", Severity.ERROR, Category.SYNTAX_ERROR,
              "REQ-SYN-002", "Comment syntax does not exist in StrictIR.",
              "Delete the comment. Readable names belong in dict.<lang>.json, not in the source."),
        _spec("NON_ASCII_CHARACTER", Severity.ERROR, Category.SYNTAX_ERROR,
              "REQ-SYN-004", "Source must be ASCII only.",
              "Rename the identifier using ASCII letters, digits and underscore; put the readable name in the dictionary."),
        _spec("INVALID_CHARACTER", Severity.ERROR, Category.SYNTAX_ERROR,
              "REQ-SYN-003", "Character is not part of the StrictIR alphabet.",
              "Remove the character; the token table lists the whole alphabet."),
        _spec("UNEXPECTED_TOKEN", Severity.ERROR, Category.SYNTAX_ERROR,
              "REQ-SYN-003", "Token is not valid at this position.",
              "Check the construct against the grammar; the 'expected' detail names what was required here."),
        _spec("UNEXPECTED_EOF", Severity.ERROR, Category.SYNTAX_ERROR,
              "REQ-SYN-003", "Source ended while a construct was still open.",
              "Close every brace, bracket and parenthesis that is still open."),
        _spec("DUPLICATE_SYMBOL", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-SYN-003", "A symbol with this name is already declared.",
              "Rename one of the two declarations; names are shared across @db, @matrix, @state and @fn."),
        _spec("UNKNOWN_SYMBOL", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-SYN-003", "Referenced symbol is not declared.",
              "Declare the symbol, or correct the reference to name one that exists."),

        # REQ-VAL-002, matrix coverage.
        _spec("MATRIX_INCOMPLETE", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-002", "A @matrix pattern is not reached by any conditional branch.",
              "Add a branch covering each pattern in 'missing_patterns', or a '?_' default that reaches them."),
        _spec("MATRIX_OUTCOME_MISMATCH", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-002", "A branch covers a @matrix row but produces a different outcome.",
              "Make the branch yield the outcome the matrix row declares, or change the row to match the branch."),
        _spec("MATRIX_UNBOUND", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-002", "A @matrix is never exercised by any function.",
              "Reference one of the matrix's values from a branch, or bind it with @matrix(Name) on the implementing function."),

        # REQ-VAL-003, test enforcement.
        _spec("TEST_ASSERTION_MISMATCH", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-003", "Fewer #T assertions than conditional branches.",
              "Add a #T[...] assertion to each branch listed in 'untested_branch_columns'."),
        _spec("TEST_EXPECTATION_MISMATCH", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-003", "A #T assertion expects an outcome the branch does not produce.",
              "Align the #T expectation with the outcome the branch actually produces."),

        # REQ-VAL-004 / 005, contracts.
        _spec("INVARIANT_VIOLATION", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-004", "A data operation breaks a declared @invariant.",
              "On the path that writes the field, also establish the invariant's conclusion before returning."),
        _spec("PRE_CONDITION_UNSATISFIED", Severity.ERROR, Category.VALIDATION_ERROR,
              "REQ-VAL-005", "A call site does not establish the callee's @pre.",
              "Guard the call with a branch or @guard whose condition implies the callee's @pre."),

        # REQ-VAL-101 / 102 / 103, warnings with auto-injection.
        _spec("WARN_MISSING_TTL", Severity.WARNING, Category.WARNING,
              "REQ-VAL-101", "State declaration has no ttl; the default was injected.",
              "Declare @ttl(...) or @timeout(...) explicitly if the injected default is wrong."),
        _spec("WARN_MISSING_FALLBACK", Severity.WARNING, Category.WARNING,
              "REQ-VAL-102", "External call has no @fallback; a default handler was injected.",
              "Declare @fallback{...} explicitly if the injected handler is wrong."),
        _spec("WARN_DICT_MISSING", Severity.WARNING, Category.WARNING,
              "REQ-VAL-103", "No dictionary entry; the raw key is rendered instead.",
              "Add the listed keys to dict.<lang>.json, or accept raw keys in the rendered output."),
        _spec("WARN_MATRIX_OUTCOME_UNVERIFIED", Severity.WARNING, Category.WARNING,
              "REQ-VAL-002", "Branch outcome is computed, so it cannot be checked against @matrix.",
              "Give the branch a single literal outcome if the matrix row must be checked statically."),
        _spec("WARN_MATRIX_PAYLOAD_OMITTED", Severity.WARNING, Category.WARNING,
              "REQ-VAL-002", "Branch reaches the declared outcome but omits its error payload.",
              "Carry the declared payload, e.g. DENY(ERR_SUSPENDED) rather than a bare DENY."),
    ]
}


@dataclass
class Diagnostic:
    """One error or warning, positioned in the single-line source."""

    code: str
    message: str
    target_symbol: str = ""
    offset: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def spec(self) -> CodeSpec:
        return CODES[self.code]

    @property
    def severity(self) -> Severity:
        return self.spec.severity

    @property
    def is_error(self) -> bool:
        return self.severity is Severity.ERROR

    def as_dict(self) -> dict[str, Any]:
        spec = self.spec
        details: dict[str, Any] = dict(self.details)
        details["message"] = self.message
        payload: dict[str, Any] = {
            "error_code" if self.is_error else "warning_code": self.code,
            "category": spec.category.value,
            "requirement": spec.requirement,
            "target_symbol": self.target_symbol,
            "details": details,
        }
        if spec.fix:
            payload["fix"] = spec.fix
        if self.offset is not None:
            # Column is 1-based; the source is one line by construction, so an
            # offset is all the position a consumer needs.
            payload["column"] = self.offset + 1
        return payload


class CompileError(Exception):
    """Raised for failures that stop the pipeline immediately (lex/parse)."""

    def __init__(self, diagnostic: Diagnostic):
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic


def make(code: str, message: str, *, target_symbol: str = "", offset: int | None = None,
         **details: Any) -> Diagnostic:
    """Build a diagnostic, validating the code against the registry."""
    if code not in CODES:
        raise KeyError(f"unknown diagnostic code: {code}")
    return Diagnostic(code=code, message=message, target_symbol=target_symbol,
                      offset=offset, details=details)


def raise_error(code: str, message: str, *, target_symbol: str = "",
                offset: int | None = None, **details: Any) -> None:
    raise CompileError(make(code, message, target_symbol=target_symbol,
                            offset=offset, **details))


def build_response(diagnostics: list[Diagnostic], *, source: str | None = None,
                   extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble the ch.6 self-correction response.

    The first error is promoted to the top level in exactly the shape section
    6.1 specifies, so a model repairing its own output can act on the response
    without walking a list. Everything else is still reported underneath.
    """
    errors = [d for d in diagnostics if d.is_error]
    warnings = [d for d in diagnostics if not d.is_error]

    if errors:
        primary = errors[0]
        response: dict[str, Any] = {
            "status": "COMPILE_ERROR",
            "error_code": primary.code,
            "target_symbol": primary.target_symbol,
            "details": {**primary.details, "message": primary.message},
        }
    else:
        response = {"status": "OK"}

    response["errors"] = [d.as_dict() for d in errors]
    response["warnings"] = [d.as_dict() for d in warnings]
    if source is not None:
        response["source"] = source
    if extra:
        response.update(extra)
    return response


def to_json(response: dict[str, Any], *, indent: int | None = 2) -> str:
    return json.dumps(response, ensure_ascii=False, indent=indent)
