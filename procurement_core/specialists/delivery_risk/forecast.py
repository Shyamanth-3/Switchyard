"""Monte Carlo arrival forecast (conditional)."""

from procurement_core.schemas.risk import ArrivalForecast, RiskInput


def forecast(item: RiskInput) -> ArrivalForecast | None:
    """Return P50/P90, or None if inputs are not enough."""
    raise NotImplementedError
