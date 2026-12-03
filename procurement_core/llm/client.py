"""LiteLLM wrapper. The provider is chosen only by settings.

Rules for lane CC-2:
- Ask for JSON and check it with Pydantic. Use native structured output when available.
- On a validation error, retry with that error in the prompt (llm_validation_retries).
- Limit requests per minute and per day. Back off exponentially on 429 / RESOURCE_EXHAUSTED.
- An exhausted daily quota returns LLM_UNAVAILABLE, which is retryable. Never crash.
- Cache responses on disk by model and prompt hash, unless llm_cache_enabled is false.
"""

from dataclasses import dataclass
from typing import Generic, TypeVar

from pydantic import BaseModel

from procurement_core.schemas.common import Failure, RunStats

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMResponse(Generic[T]):
    value: T
    stats: RunStats
    requests_used: int
    from_cache: bool


class LLMClient:
    """The model comes only from the LLM_MODEL setting."""

    def complete(
        self, *, system: str, user: str, schema: type[T], trace_id: str
    ) -> LLMResponse[T] | Failure:
        """Return output checked against schema, or a Failure."""
        raise NotImplementedError
