"""The response format from requirements ch.6, and drift control on the code table."""

from __future__ import annotations

import os
import re

import pytest

from strictir import diagnostics as diag


class TestResponseFormat:
    """Section 6.1 defines the exact shape a model repairs its output from."""

    def test_primary_error_is_hoisted_to_the_top_level(self):
        errors = [
            diag.make(
                "MATRIX_INCOMPLETE",
                "The state pattern [CUSTOMER, SUSPENDED] is defined in @matrix "
                "but missing in function conditional branch.",
                target_symbol="AuthMatrix",
                missing_patterns=["[CUSTOMER, SUSPENDED, LOGIN]"],
            )
        ]
        response = diag.build_response(errors)
        assert response["status"] == "COMPILE_ERROR"
        assert response["error_code"] == "MATRIX_INCOMPLETE"
        assert response["target_symbol"] == "AuthMatrix"
        assert response["details"]["missing_patterns"] == ["[CUSTOMER, SUSPENDED, LOGIN]"]
        assert "message" in response["details"]

    def test_clean_program_reports_ok(self):
        response = diag.build_response([])
        assert response["status"] == "OK"
        assert response["errors"] == [] and response["warnings"] == []

    def test_warnings_do_not_make_the_status_an_error(self):
        warnings = [diag.make("WARN_MISSING_TTL", "ttl:30m injected", target_symbol="Session")]
        response = diag.build_response(warnings)
        assert response["status"] == "OK"
        assert len(response["warnings"]) == 1

    def test_all_diagnostics_are_still_listed_under_the_primary(self):
        items = [
            diag.make("MATRIX_INCOMPLETE", "first", target_symbol="M"),
            diag.make("TEST_ASSERTION_MISMATCH", "second", target_symbol="F"),
            diag.make("WARN_MISSING_TTL", "third", target_symbol="S"),
        ]
        response = diag.build_response(items)
        assert response["error_code"] == "MATRIX_INCOMPLETE"
        assert len(response["errors"]) == 2
        assert len(response["warnings"]) == 1

    def test_each_diagnostic_carries_its_requirement_id(self):
        entry = diag.make("PRE_CONDITION_UNSATISFIED", "x", target_symbol="F").as_dict()
        assert entry["requirement"] == "REQ-VAL-005"
        assert entry["category"] == "VALIDATION_ERROR"

    def test_offset_is_reported_as_a_one_based_column(self):
        entry = diag.make("NEWLINE_NOT_ALLOWED", "x", offset=13).as_dict()
        assert entry["column"] == 14

    def test_json_keeps_japanese_readable(self):
        text = diag.to_json(diag.build_response([diag.make("WARN_DICT_MISSING", "辞書なし")]))
        assert "辞書なし" in text

    def test_unknown_code_is_rejected(self):
        with pytest.raises(KeyError):
            diag.make("NOT_A_REAL_CODE", "x")


class TestCodeTableDoesNotDrift:
    """SPEC.md documents the codes; the registry is authoritative."""

    def test_spec_lists_every_registered_code(self, repo_root):
        spec = open(os.path.join(repo_root, "docs", "SPEC.md"), encoding="utf-8").read()
        documented = set(re.findall(r"`([A-Z_]{4,})`", spec))
        missing = set(diag.CODES) - documented
        assert not missing, f"undocumented diagnostic codes: {sorted(missing)}"

    def test_every_code_maps_to_a_requirement(self):
        for code, spec in diag.CODES.items():
            assert re.fullmatch(r"REQ-(SYN|VAL)-\d{3}", spec.requirement), code

    def test_warning_codes_are_named_as_warnings(self):
        for code, spec in diag.CODES.items():
            is_warning = spec.severity is diag.Severity.WARNING
            assert is_warning == code.startswith("WARN_"), code
