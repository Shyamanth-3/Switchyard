"""LiteLLM wrapper. The provider is chosen only by settings.

Every call is traced here, so a caller cannot forget it and failed calls are counted too.
"""

import hashlib
import json
import os
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Generic, TypeVar

from dotenv import dotenv_values
from pydantic import BaseModel, ValidationError, ValidationInfo, model_validator

from procurement_core.config import Settings, get_settings
from procurement_core.observability.tracing import record
from procurement_core.schemas.common import ErrorCode, ErrorDetail, Failure, RunStats

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R", bound=BaseModel)

_lock = Lock()
BUSY_SECONDS = 300


@dataclass(frozen=True)
class LLMResponse(Generic[T]):
    value: T
    stats: RunStats
    requests_used: int
    from_cache: bool


class BatchItem(BaseModel, Generic[R]):
    id: str
    results: list[R]


class BatchOutput(BaseModel, Generic[R]):
    """Several items answered in one call. Each item must be answered exactly once."""

    items: list[BatchItem[R]]

    @model_validator(mode="after")
    def _every_item_once(self, info: ValidationInfo):
        expected = (info.context or {}).get("ids")
        got = [i.id for i in self.items]
        if expected is not None and sorted(got) != sorted(expected):
            raise ValueError(f"return each id exactly once: {expected}; got {got}")
        return self


@dataclass(frozen=True)
class BatchResult(Generic[T]):
    ids: list[str]
    response: LLMResponse[T] | Failure


class _RequestLog:
    """Request times kept on disk, so the daily limit survives a restart.

    The day is a rolling 24 hours, which works for any provider's reset time.
    """

    # ponytail: safe across threads, not across processes; use a file lock if that matters
    def __init__(self, path: Path, model: str, now: Callable[[], float]) -> None:
        self.path, self.model, self.now = path, model, now

    def reserve(self, per_minute: int | None, per_day: int | None) -> float | None:
        """Record a request and return 0, or return seconds to wait. None means daily limit hit."""
        with _lock:
            try:
                log = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                log = {}
            now = self.now()
            mine = [t for t in log.get(self.model, []) if t > now - 86400]
            # The limits are hard caps on all models together, so a fallback cannot exceed them.
            times = sorted(t for used in log.values() for t in used if t > now - 86400)
            if per_day is not None and len(times) >= per_day:
                return None
            recent = [t for t in times if t > now - 60]
            if per_minute is not None and len(recent) >= per_minute:
                return recent[-per_minute] + 60 - now
            log[self.model] = [*mine, now]
            self._write(log)
            return 0.0

    def _write(self, log: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(log), encoding="utf-8")
        temp.replace(self.path)


def _seconds(text: str) -> float:
    """Read a wait such as '7.66s', '1m2s' or '120ms'."""
    scale = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    return sum(float(n) * scale[u] for n, u in re.findall(r"([0-9.]+)(ms|h|m|s)", str(text)))


def env_key(provider: str) -> str | None:
    """Read a provider's key from the environment, or from the same .env file as the settings."""
    name = re.sub(r"\W", "_", provider).upper() + "_API_KEY"
    return os.environ.get(name) or dotenv_values(Settings.model_config["env_file"]).get(name)


class LLMClient:
    """The model comes only from the LLM_MODEL setting."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings or get_settings()
        self._sleep, self._now = sleep, now
        self._tokens: dict[str, tuple[int, float]] = {}  # model: tokens left, when they reset
        self._busy_until: dict[str, float] = {}  # models that were just overloaded

    def complete(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        trace_id: str,
        run_id: str | None = None,
        step: str = "llm",
        max_tokens: int | None = None,
        context: dict[str, Any] | None = None,
    ) -> LLMResponse[T] | Failure:
        """Return output checked against schema, or a Failure.

        `context` is passed to the schema's Pydantic validators.
        """
        call = _Call(self, system, user, schema, trace_id, context, max_tokens)
        result = call.run()
        stats = call.stats()
        error = result.error.code.value if isinstance(result, Failure) else None
        from_cache = isinstance(result, LLMResponse) and result.from_cache
        answered = call.model if isinstance(result, LLMResponse) else None
        record(
            trace_id,
            run_id or trace_id,
            step,
            stats,
            call.requests,
            from_cache,
            error,
            model_answered=answered,
            models_skipped=call.skipped,
            waited_seconds=call.waited,
        )
        return result

    def complete_batches(
        self,
        *,
        system: str,
        items: dict[str, str],
        schema: type[R],
        size: int,
        trace_id: str,
        run_id: str | None = None,
        step: str = "llm",
        max_tokens: int | None = None,
    ) -> list[BatchResult[BatchOutput[R]]]:
        """Send up to `size` items per call. `schema` describes one result of one item."""
        ids = list(items)
        todo = [ids[i : i + size] for i in range(0, len(ids), size)]
        out = []
        while todo:
            chunk = todo.pop(0)
            response = self.complete(
                system=system,
                user=json.dumps([{"id": i, "content": items[i]} for i in chunk], indent=1),
                schema=BatchOutput[schema],
                trace_id=trace_id,
                run_id=run_id,
                step=step,
                max_tokens=max_tokens,
                context={"ids": chunk},
            )
            cut = isinstance(response, Failure) and "cut_off" in response.error.details
            if cut and len(chunk) > 1:
                half = len(chunk) // 2
                todo[:0] = [chunk[:half], chunk[half:]]
                continue
            out.append(BatchResult(chunk, response))
        return out


@dataclass(frozen=True)
class _Outage:
    code: ErrorCode
    message: str
    try_next: bool
    hint: float = 0.0  # seconds the provider asked us to wait


class _Call:
    """One complete() call with its running totals."""

    def __init__(self, client, system, user, schema, trace_id, context, max_tokens) -> None:
        self.max_tokens, self.cut_off = max_tokens, False
        self.client, self.settings = client, client.settings
        self.system, self.user, self.schema = system, user, schema
        self.trace_id, self.context = trace_id, context
        self.models = list(
            dict.fromkeys(
                m for m in [self.settings.llm_model, *self.settings.llm_fallback_models] if m
            )
        )
        self.model = self.settings.llm_model
        self.waited = 0.0
        self.tried: list[str] = []
        self.skipped: list[str] = []
        self.no_schema: set[str] = set()  # models that refused native structured output
        self.requests = self.input_tokens = self.output_tokens = 0
        self.cost: float | None = 0.0
        self.started = time.monotonic()

    def stats(self) -> RunStats:
        """`models` lists every model sent a request, or the one whose answer was cached."""
        return RunStats(
            models=self.tried,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost_usd=self.cost,
            latency_seconds=time.monotonic() - self.started,
        )

    def fail(self, code: ErrorCode, message: str) -> Failure:
        return Failure(error=ErrorDetail(code=code, message=message, trace_id=self.trace_id))

    def run(self) -> LLMResponse | Failure:
        s = self.settings
        if not s.llm_model:
            return self.fail(ErrorCode.INVALID_INPUT, "LLM_MODEL is not set")
        self.skipped = [m for m in self.models if not self.key(m) and not self.api_base(m)]
        if s.llm_model in self.skipped:
            return self.fail(ErrorCode.INVALID_INPUT, f"no API key is set for {s.llm_model}")
        self.models = [m for m in self.models if m not in self.skipped]

        self.schema_json = self.schema.model_json_schema()
        for model in self.models if s.llm_cache_enabled else []:
            try:
                value = self.parse(self.cache_file(model).read_text(encoding="utf-8"))
            except (ValidationError, OSError):
                continue  # absent, stale or damaged
            self.model, self.tried = model, [model]
            return LLMResponse(value, self.stats(), 0, True)

        os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no download at import
        import litellm  # slow, so only when a request is needed

        litellm.suppress_debug_info = True
        messages = [
            {"role": "system", "content": self.system},
            {"role": "user", "content": self.user},
        ]
        error = ""
        for _ in range(s.llm_validation_retries + 1):
            reply = self.request(litellm, messages)
            if isinstance(reply, Failure):
                return reply
            if self.cut_off:  # even if it parses, the end may be missing; asking again won't help
                failure = self.fail(ErrorCode.LLM_UNAVAILABLE, f"{self.model}: reply was cut off")
                failure.error.details["cut_off"] = "true"
                return failure
            try:
                value = self.parse(reply)
            except ValidationError as e:
                problems = e.errors(include_url=False, include_input=False, include_context=False)
                error = json.dumps(problems, default=str)[:2000]
                messages = messages[:2] + [
                    {"role": "assistant", "content": reply or "(empty)"},
                    {"role": "user", "content": f"Invalid output. Fix and resend all: {error}"},
                ]
                continue
            if s.llm_cache_enabled:
                self.save(self.cache_file(self.model), reply)
            return LLMResponse(value, self.stats(), self.requests, False)
        problem = f"{self.model}: output never matched the schema: {error[:500]}"
        return self.fail(ErrorCode.LLM_UNAVAILABLE, problem)

    def parse(self, text: str) -> BaseModel:
        """Accept JSON wrapped in reasoning, prose or a code fence; Pydantic still decides."""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
        start, end = text.find("{"), text.rfind("}")
        text = text[start : end + 1] if 0 <= start < end else text
        return self.schema.model_validate_json(text, context=self.context)

    @staticmethod
    def save(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(path)

    def key(self, model: str) -> str | None:
        """Return this provider's own key, under LiteLLM's standard name (GROQ_API_KEY...).

        LLM_API_KEY belongs to the main model's provider only.
        """
        s = self.settings
        provider = model.partition("/")[0]
        if provider == "gemini":
            return s.gemini_api_key.get_secret_value() if s.gemini_api_key else None
        if own := env_key(provider):
            return own
        if provider == s.llm_model.partition("/")[0] and s.llm_api_key:
            return s.llm_api_key.get_secret_value()
        return None

    def api_base(self, model: str) -> str | None:
        """LLM_API_BASE belongs to the main model's provider, so no other provider gets it."""
        same = model.partition("/")[0] == self.settings.llm_model.partition("/")[0]
        return self.settings.llm_api_base if same else None

    def cache_file(self, model: str) -> Path:
        parts = [model, self.api_base(model), self.system, self.user, self.schema_json]
        digest = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
        return self.settings.llm_cache_dir / f"{digest}.json"

    def options(self, litellm, model: str, messages: list[dict]) -> dict:
        options = {
            "model": model,
            "messages": messages,
            "api_key": self.key(model),
            "api_base": self.api_base(model),
            "timeout": self.settings.llm_timeout_seconds,
            "num_retries": 0,  # retries are counted and limited here
        }
        if self.max_tokens:
            options["max_tokens"] = self.max_tokens
        if model not in self.no_schema and litellm.supports_response_schema(model=model):
            options["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": self.schema_json},
            }
        else:
            system = self.system + "\nReturn only JSON that matches this schema:\n"
            system += json.dumps(self.schema_json)
            options["messages"] = [{"role": "system", "content": system}, *messages[1:]]
        return options

    def request(self, litellm, messages: list[dict]) -> str | Failure:
        """Send one request. Outages move to the next model; a full round then backs off."""
        s = self.settings
        # Start with the model that answered last, so a correction goes to the same model.
        models = [self.model, *(m for m in self.models if m != self.model)]
        # A model that was just overloaded goes last, so a batch run does not spend a request on it.
        now = self.client._now()
        models.sort(key=lambda m: self.client._busy_until.get(m, 0) > now)
        for attempt in range(s.llm_max_retries + 1):
            hint = 0.0
            for model in models:
                result = self.send(litellm, model, messages)
                if not isinstance(result, _Outage):
                    return result
                hint = max(hint, result.hint)
                if result.try_next:
                    self.client._busy_until[model] = self.client._now() + BUSY_SECONDS
                else:  # a rate limit waits for the same model
                    break
            if attempt < s.llm_max_retries:
                self.sleep(max(2**attempt + random.random(), hint))
        return self.fail(result.code, result.message)

    def sleep(self, seconds: float) -> None:
        self.waited += seconds
        self.client._sleep(seconds)

    def pace(self, model: str, messages: list[dict]) -> None:
        """Wait if the provider said its per-minute tokens cannot fit this request."""
        left, reset = self.client._tokens.pop(model, (None, 0.0))
        wait = reset - self.client._now()
        needed = len(json.dumps(messages)) // 4 + (self.max_tokens or 0)
        if left is not None and left < needed and wait > 0:
            self.sleep(min(wait, 60))

    def send(self, litellm, model: str, messages: list[dict]) -> "str | Failure | _Outage":
        s = self.settings
        log = _RequestLog(s.cache_dir / "llm_requests.json", model, self.client._now)
        self.pace(model, messages)
        while wait := log.reserve(s.llm_requests_per_minute, s.llm_requests_per_day):
            self.sleep(wait)
        if wait is None:
            return self.fail(ErrorCode.LLM_UNAVAILABLE, "LLM_REQUESTS_PER_DAY reached")
        self.requests += 1
        if model not in self.tried:
            self.tried.append(model)
        try:
            response = litellm.completion(**self.options(litellm, model, messages))
        except litellm.Timeout:
            return _Outage(ErrorCode.TIMEOUT, f"{model} timed out", True)
        except litellm.RateLimitError as e:
            # Read only for quota hints: provider messages can contain URLs with keys.
            text = str(e)
            if re.search(r"per\s*day", text, re.I):
                return self.fail(ErrorCode.LLM_UNAVAILABLE, "provider daily quota exhausted")
            found = re.search(r'(?:retryDelay"?\s*:\s*"?|try again in )([\dhms.]+)', text)
            hint = _seconds(found[1]) if found else 0.0
            message = "provider rate limit or quota reached"
            return _Outage(ErrorCode.LLM_UNAVAILABLE, message, False, hint)
        except (
            litellm.ServiceUnavailableError,
            litellm.InternalServerError,
            litellm.APIConnectionError,
        ) as e:
            message = f"{model} unavailable ({type(e).__name__})"
            return _Outage(ErrorCode.LLM_UNAVAILABLE, message, True)
        except litellm.BadRequestError as e:
            refused_schema = re.search(r"response_format|json|schema", str(e), re.I)
            if refused_schema and model not in self.no_schema:
                self.no_schema.add(model)  # ask again with the schema in the prompt
                return self.send(litellm, model, messages)
            return self.fail(ErrorCode.INVALID_INPUT, f"{model} rejected the request")
        except Exception as e:  # bad key, unknown model, rejected request
            return self.fail(
                ErrorCode.INVALID_INPUT, f"{model} rejected the request ({type(e).__name__})"
            )
        self.model = model
        self.count(litellm, response)
        headers = (getattr(response, "_hidden_params", None) or {}).get("additional_headers") or {}
        left = str(headers.get("x-ratelimit-remaining-tokens", ""))
        reset = headers.get("llm_provider-x-ratelimit-reset-tokens")
        if left.isdigit() and reset:
            self.client._tokens[model] = (int(left), self.client._now() + _seconds(reset))
        self.cut_off = getattr(response.choices[0], "finish_reason", None) == "length"
        return response.choices[0].message.content or ""

    def count(self, litellm, response) -> None:
        usage = getattr(response, "usage", None)
        sent = getattr(usage, "prompt_tokens", 0) or 0
        received = getattr(usage, "completion_tokens", 0) or 0
        self.input_tokens += sent
        self.output_tokens += received
        try:
            # By model name: providers reply with a shortened name that has no listed price.
            price = sum(
                litellm.cost_per_token(
                    model=self.model, prompt_tokens=sent, completion_tokens=received
                )
            )
        except Exception:  # unknown price is reported as unknown, never as zero
            price = None
        if price is None or self.cost is None:
            self.cost = None
        else:
            self.cost += price
