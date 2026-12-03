"""Read a bid into structured form."""

from procurement_core.llm.client import LLMClient
from procurement_core.schemas.bids import Bid
from procurement_core.schemas.common import Warning
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument


def extract_bid(
    documents: list[tuple[DocumentRecord, ParsedDocument]], llm: LLMClient
) -> tuple[Bid, list[Warning]]:
    """Extract one vendor's cited bid terms."""
    raise NotImplementedError
