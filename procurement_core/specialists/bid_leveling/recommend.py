"""Award recommendation."""

from procurement_core.schemas.bids import AwardRecommendation, Bid, LeveledCell, LeveledTotal


def recommend(
    bids: list[Bid], cells: list[LeveledCell], totals: list[LeveledTotal]
) -> AwardRecommendation:
    """Recommend a bid with reasons, or hand off to a human."""
    raise NotImplementedError
