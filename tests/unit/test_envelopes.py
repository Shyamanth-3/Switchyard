from typing import Annotated

import pytest
from pydantic import Field, TypeAdapter, ValidationError

from procurement_core.schemas.common import (
    ErrorCode,
    ErrorDetail,
    Failure,
    Success,
    Warning,
)

ENVELOPE = TypeAdapter(Annotated[Success[int] | Failure, Field(discriminator="success")])


def test_envelope_is_chosen_by_success():
    assert isinstance(ENVELOPE.validate_python({"success": True, "data": 1}), Success)
    error = {"code": "TIMEOUT", "message": "slow", "trace_id": "t"}
    assert isinstance(ENVELOPE.validate_python({"success": False, "error": error}), Failure)


@pytest.mark.parametrize(
    "payload",
    [
        {"data": 1},
        {"success": True, "data": "not a number"},
        {"success": False, "data": 1},
        {"success": True, "data": 1, "error": {}},
    ],
)
def test_bad_envelope_is_rejected(payload):
    with pytest.raises(ValidationError):
        ENVELOPE.validate_python(payload)


def test_success_carries_warnings():
    warning = Warning(code="PAGE_UNREADABLE", message="page 4", page=4)
    result = Success[int](data=1, warnings=[warning])
    assert Success[int].model_validate_json(result.model_dump_json()) == result


def test_table_conflict_warning():
    details = {
        "document_id": "sub",
        "page": "4",
        "table_ref": "t1 row 2 col 3",
        "value_a": "65 kA",
        "value_b": "85 kA",
        "source_a": "docling",
        "source_b": "pymupdf",
    }
    warning = Warning(
        code="TABLE_EXTRACTION_CONFLICT",
        message="extractors disagree",
        document_id="sub",
        page=4,
        details=details,
    )
    result = Success[int](data=1, warnings=[warning])
    assert Success[int].model_validate_json(result.model_dump_json()) == result
    assert warning.details == details


@pytest.mark.parametrize("code", list(ErrorCode))
def test_retryable_follows_code(code):
    error = ErrorDetail(code=code, message="m", trace_id="t")
    assert error.retryable == (code in {ErrorCode.LLM_UNAVAILABLE, ErrorCode.TIMEOUT})


def test_findings_are_not_error_codes():
    codes = {c.value.lower() for c in ErrorCode}
    assert codes.isdisjoint({"deviates", "missing", "not_comparable", "insufficient_data"})
