import json
from types import SimpleNamespace

import litellm
import pytest
from pydantic import BaseModel

from procurement_core.config import Settings
from procurement_core.llm import client as module
from procurement_core.llm.client import LLMClient, LLMResponse
from procurement_core.observability import tracing
from procurement_core.schemas.common import ErrorCode, Failure


class Answer(BaseModel):
    n: int


def reply(text):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


def rate_limit(text="429 RESOURCE_EXHAUSTED"):
    return litellm.RateLimitError(message=text, llm_provider="gemini", model="m")


@pytest.fixture
def make(monkeypatch, tmp_path):
    def build(script, **changes):
        options = {
            "llm_model": "gemini/test",
            "gemini_api_key": "secret-key",
            "llm_api_key": None,
            "llm_api_base": None,
            "llm_fallback_models": [],
            "llm_cache_dir": tmp_path / "llm",
            "cache_dir": tmp_path,
            "traces_dir": tmp_path / "traces",
            "llm_requests_per_minute": None,
            "llm_requests_per_day": None,
            **changes,
        }
        settings = Settings(_env_file=None, **options)
        monkeypatch.setattr(tracing, "get_settings", lambda: settings)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        seen, sleeps, clock = [], [], [1000.0]
        steps = iter(script)

        def completion(**kwargs):
            seen.append(kwargs)
            step = next(steps)
            if isinstance(step, Exception):
                raise step
            return reply(step)

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        monkeypatch.setattr(litellm, "completion", completion)
        monkeypatch.setattr(litellm, "supports_response_schema", lambda **_: True)
        monkeypatch.setattr(litellm, "cost_per_token", lambda **_: (0.005, 0.005))
        client = LLMClient(settings, sleep=sleep, now=lambda: clock[0])
        return SimpleNamespace(client=client, seen=seen, sleeps=sleeps, tmp=tmp_path)

    return build


def ask(t, user="u", **kwargs):
    return t.client.complete(system="s", user=user, schema=Answer, trace_id="t", **kwargs)


def trace(t, name="t"):
    text = (t.tmp / "traces" / f"{name}.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines()]


def test_native_schema_cache_and_trace(make):
    t = make(['{"n": 1}'])
    first, second = ask(t, run_id="run", step="tool"), ask(t, run_id="run", step="tool")
    assert first.value.n == second.value.n == 1
    assert (first.requests_used, second.requests_used, second.from_cache) == (1, 0, True)
    assert t.seen[0]["response_format"]["json_schema"]["schema"] == Answer.model_json_schema()
    lines = trace(t, "run")
    assert lines[0]["tool"] == "tool" and lines[0]["models"] == ["gemini/test"]
    assert (lines[0]["input_tokens"], lines[0]["cost_usd"], lines[0]["requests_used"]) == (
        10,
        0.01,
        1,
    )
    assert lines[1]["from_cache"] and lines[1]["cost_usd"] == 0
    assert "secret-key" not in (t.tmp / "traces" / "run.jsonl").read_text()


def test_cache_off(make):
    t = make(['{"n": 1}', '{"n": 2}'], llm_cache_enabled=False)
    assert (ask(t).value.n, ask(t).value.n) == (1, 2)


def test_schema_goes_in_prompt_when_not_supported(make, monkeypatch):
    t = make(['```json\n{"n": 1}\n```'])
    monkeypatch.setattr(litellm, "supports_response_schema", lambda **_: False)
    assert ask(t).value.n == 1
    assert "response_format" not in t.seen[0]
    assert '"properties"' in t.seen[0]["messages"][0]["content"]


def test_validation_error_is_sent_back(make):
    t = make(['{"n": "x"}', '{"n": 3}'])
    result = ask(t)
    assert result.value.n == 3 and result.requests_used == 2 and result.stats.cost_usd == 0.02
    assert "Invalid output" in t.seen[1]["messages"][-1]["content"]


def test_three_bad_replies_fail_and_are_not_cached(make):
    t = make(["bad"] * 3)
    result = ask(t)
    assert isinstance(result, Failure) and len(t.seen) == 3
    assert not list((t.tmp / "llm").glob("*"))
    line = trace(t)[0]
    assert line["requests_used"] == 3 and line["error_code"] == "LLM_UNAVAILABLE"


def test_backoff_grows_and_respects_provider_hint(make):
    t = make([rate_limit(), rate_limit('{"retryDelay": "30s"}'), '{"n": 1}'])
    assert isinstance(ask(t), LLMResponse)
    assert 1 <= t.sleeps[0] < 2 and t.sleeps[1] == 30


def test_quota_exhausted_is_retryable_failure(make):
    t = make([rate_limit()] * 4)
    error = ask(t).error
    assert error.code is ErrorCode.LLM_UNAVAILABLE and error.retryable and len(t.seen) == 4


def test_daily_provider_quota_does_not_wait(make):
    t = make([rate_limit("GenerateRequestsPerDayPerProject")])
    assert ask(t).error.code is ErrorCode.LLM_UNAVAILABLE and t.sleeps == []


def test_timeout_and_rejected_request(make):
    slow = litellm.Timeout(message="x", model="m", llm_provider="gemini")
    assert ask(make([slow] * 4)).error.code is ErrorCode.TIMEOUT
    error = ask(make([ValueError("https://x?key=secret-key")])).error
    assert error.code is ErrorCode.INVALID_INPUT and "secret" not in error.message


def test_missing_settings(make):
    assert ask(make([], llm_model=None)).error.code is ErrorCode.INVALID_INPUT
    assert ask(make([], gemini_api_key=None)).error.code is ErrorCode.INVALID_INPUT


def test_minute_limit_waits(make):
    t = make(['{"n": 1}'] * 3, llm_requests_per_minute=2)
    for user in "abc":
        ask(t, user)
    assert t.sleeps == [60]


def test_day_limit_survives_a_new_client(make):
    ask(make(['{"n": 1}'], llm_requests_per_day=1), "a")
    t = make([], llm_requests_per_day=1)
    error = ask(t, "b").error
    assert error.code is ErrorCode.LLM_UNAVAILABLE and "PER_DAY" in error.message and not t.seen


def test_batches_must_answer_every_id(make):
    def out(*ids):
        return json.dumps({"items": [{"id": i, "results": [{"n": 1}]} for i in ids]})

    t = make([out("a"), out("a", "b"), out("c")])
    results = t.client.complete_batches(
        system="s", items={"a": "1", "b": "2", "c": "3"}, schema=Answer, size=2, trace_id="t"
    )
    assert [r.ids for r in results] == [["a", "b"], ["c"]]
    assert results[0].response.requests_used == 2
    assert module.BatchOutput[Answer] is type(results[0].response.value)


def overloaded():
    return litellm.ServiceUnavailableError(message="503", llm_provider="gemini", model="m")


def slow():
    return litellm.Timeout(message="x", llm_provider="gemini", model="m")


@pytest.mark.parametrize("problem", [overloaded, slow])
def test_fallback_answers_at_once_and_is_traced(make, problem):
    t = make([problem(), '{"n": "bad"}', '{"n": 1}'], llm_fallback_models="gemini/second")
    result = ask(t)
    assert result.value.n == 1 and t.sleeps == []
    # The correction goes to the model that answered.
    assert [c["model"] for c in t.seen] == ["gemini/test", "gemini/second", "gemini/second"]
    line = trace(t)[0]
    assert line["model_answered"] == "gemini/second" and line["requests_used"] == 3
    assert line["models"] == ["gemini/test", "gemini/second"]
    assert ask(t).from_cache and trace(t)[1]["model_answered"] == "gemini/second"


def test_all_models_down(make):
    t = make([overloaded(), overloaded()], llm_fallback_models="gemini/b", llm_max_retries=0)
    assert ask(t).error.code is ErrorCode.LLM_UNAVAILABLE and len(t.seen) == 2
    assert trace(t)[0]["model_answered"] is None


def test_rate_limit_does_not_fall_back(make):
    t = make([rate_limit(), '{"n": 1}'], llm_fallback_models="gemini/b")
    ask(t)
    assert [c["model"] for c in t.seen] == ["gemini/test", "gemini/test"]


def test_limits_cap_all_models_together(make):
    t = make([overloaded()], llm_fallback_models="gemini/b", llm_requests_per_day=1)
    assert "PER_DAY" in ask(t).error.message and len(t.seen) == 1


def test_each_provider_gets_only_its_own_key_and_endpoint(make, monkeypatch):
    monkeypatch.setattr(module, "env_key", lambda p: "groq-key" if p == "groq" else None)
    t = make(
        [overloaded(), '{"n": 1}'],
        llm_fallback_models="other/x,groq/b",
        llm_api_key="general-key",
        llm_api_base="https://example.test",
    )
    assert ask(t).value.n == 1
    assert [(c["model"], c["api_key"], c["api_base"]) for c in t.seen] == [
        ("gemini/test", "secret-key", "https://example.test"),
        ("groq/b", "groq-key", None),
    ]
    assert trace(t)[0]["models_skipped"] == ["other/x"]


def test_general_key_is_for_the_main_provider(make, monkeypatch):
    monkeypatch.setattr(module, "env_key", lambda p: None)
    t = make(['{"n": 1}'], llm_model="acme/a", llm_api_key="general-key")
    ask(t)
    assert t.seen[0]["api_key"] == "general-key"


def test_env_key_name(monkeypatch):
    monkeypatch.setenv("SOME_PROVIDER_API_KEY", "k")
    assert module.env_key("some-provider") == "k"


def test_model_without_native_schema(make, monkeypatch):
    monkeypatch.setattr(module, "env_key", lambda p: "groq-key")
    wrapped = '<think>{maybe}</think>Here you go:\n```json\n{"n": 2}\n```'
    t = make([overloaded(), '{"n": "x"}', wrapped], llm_fallback_models="groq/b")
    monkeypatch.setattr(litellm, "supports_response_schema", lambda model: "groq" not in model)
    result = ask(t)
    assert result.value.n == 2 and result.requests_used == 3
    assert all("response_format" not in c for c in t.seen[1:])
    assert all('"properties"' in c["messages"][0]["content"] for c in t.seen[1:])


def test_refused_native_schema_moves_to_the_prompt(make):
    def refused(text):
        return litellm.BadRequestError(message=text, model="m", llm_provider="groq")

    t = make([refused("response_format not supported"), '{"n": 1}'])
    assert ask(t).value.n == 1 and "response_format" not in t.seen[1]
    assert ask(make([refused("too long")]), "other").error.code is ErrorCode.INVALID_INPUT


def test_fallback_list_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "gemini/a, gemini/b,")
    assert Settings(_env_file=None).llm_fallback_models == ["gemini/a", "gemini/b"]
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "")
    assert Settings(_env_file=None).llm_fallback_models == []


def test_next_call_skips_a_model_that_was_just_overloaded(make):
    t = make([overloaded(), '{"n": 1}', '{"n": 2}'], llm_fallback_models="gemini/b")
    ask(t, "a")
    ask(t, "b")
    assert [c["model"] for c in t.seen] == ["gemini/test", "gemini/b", "gemini/b"]


def test_busy_model_is_tried_again_later(make):
    t = make([overloaded(), '{"n": 1}', '{"n": 2}'], llm_fallback_models="gemini/b")
    ask(t, "a")
    t.client._sleep(module.BUSY_SECONDS + 1)
    ask(t, "b")
    assert t.seen[-1]["model"] == "gemini/test"


def test_waits_for_provider_tokens_and_reports_the_wait(make, monkeypatch):
    t = make([])
    answer = reply('{"n": 1}')
    answer._hidden_params = {
        "additional_headers": {
            "x-ratelimit-remaining-tokens": "5",
            "llm_provider-x-ratelimit-reset-tokens": "12.5s",
        }
    }
    monkeypatch.setattr(litellm, "completion", lambda **_: answer)
    ask(t, "a", max_tokens=100)
    ask(t, "b", max_tokens=100)
    assert t.sleeps == [12.5]
    assert [line["waited_seconds"] for line in trace(t)] == [0, 12.5]


def test_wait_hints():
    assert module._seconds("1m2.5s") == 62.5 and module._seconds("120ms") == 0.12


def test_groq_style_wait_hint_is_used(make):
    t = make([rate_limit("Please try again in 7.66s. Need more?"), '{"n": 1}'])
    ask(t)
    assert t.sleeps == [7.66]


def test_cut_off_reply_is_split_never_accepted(make, monkeypatch):
    def out(*ids):
        return json.dumps({"items": [{"id": i, "results": []} for i in ids]})

    t = make([])
    # The first reply is valid JSON with every id, but it was cut off.
    replies = [(out("a", "b"), "length"), (out("a"), "stop"), (out("b"), "length")]

    def completion(**_):
        text, reason = replies.pop(0)
        answer = reply(text)
        answer.choices[0].finish_reason = reason
        return answer

    monkeypatch.setattr(litellm, "completion", completion)
    results = t.client.complete_batches(
        system="s", items={"a": "1", "b": "2"}, schema=Answer, size=2, trace_id="t"
    )
    assert [r.ids for r in results] == [["a"], ["b"]]
    assert isinstance(results[0].response, LLMResponse)
    assert "cut off" in results[1].response.error.message
    assert len(list((t.tmp / "llm").glob("*.json"))) == 1
