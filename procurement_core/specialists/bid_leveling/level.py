"""Put bids on a common scope."""

from procurement_core.schemas.bids import Bid, LeveledCell, LeveledTotal, ScopeItem, UserPrice


def level(
    bids: list[Bid], scope: list[ScopeItem], user_prices: list[UserPrice]
) -> tuple[list[LeveledCell], list[LeveledTotal]]:
    """Build the matrix. Gaps are flagged, never priced by the system."""
    raise NotImplementedError
