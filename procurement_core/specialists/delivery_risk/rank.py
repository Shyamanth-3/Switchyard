"""Rank items by float (conditional)."""

from procurement_core.schemas.risk import ArrivalForecast, RiskInput, RiskItem


def rank(items: list[tuple[RiskInput, ArrivalForecast | None]]) -> list[RiskItem]:
    """Order items by float against need-by."""
    raise NotImplementedError
