"""Workflow steps. Each one only calls AppService."""

from procurement_core.service.app_service import AppService
from procurement_core.workflow.state import PackageState


def extract_requirements(state: PackageState, service: AppService) -> PackageState:
    """Extract the spec requirements."""
    raise NotImplementedError


def level_bids(state: PackageState, service: AppService) -> PackageState:
    """Compare the bids."""
    raise NotImplementedError


def check_compliance(state: PackageState, service: AppService) -> PackageState:
    """Check the recommended vendor's submittals."""
    raise NotImplementedError


def analyze_risk(state: PackageState, service: AppService) -> PackageState:
    """Forecast delivery, adding a cycle after a deviation."""
    raise NotImplementedError


def human_review(state: PackageState, service: AppService) -> PackageState:
    """Pause until review decisions arrive."""
    raise NotImplementedError
