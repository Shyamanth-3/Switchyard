"""Explicit abstention stubs. Real adapters call service/app_service.py."""

from evals.models import EvalInput, Prediction
from procurement_core.schemas.common import Success


def extract_requirements(_request: EvalInput):
    return []


def check_submittal_compliance(_request: EvalInput):
    return []


def level_bids(_request: EvalInput):
    return []


def run_specialists(request: EvalInput) -> Success[Prediction]:
    return Success(
        data=Prediction(
            requirements=extract_requirements(request),
            findings=check_submittal_compliance(request),
            cells=level_bids(request),
            llm_requests=0,
        )
    )
