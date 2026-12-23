"""Run cost (ADR-006 §8): what `llm@v1` records with a call, and the
form of the price table it estimates from.
"""

import json
from datetime import date

import pytest
from kernelenv import use_prices
from test_llm_module import LLM, MSGS, FakeHost, load

PRICES = use_prices("prices@v1")
ANTHROPIC = {"provider": "anthropic", "model": "claude-sonnet-5-6",
             "base_url": "https://api.anthropic.com", "api_key_ref": "k"}
OPENROUTER = {"provider": "openai-compat", "model": "z-ai/glm-5.3",
              "base_url": "https://openrouter.ai/api/v1", "api_key_ref": "k"}


def anthropic(**usage):
    return {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
            "usage": usage}


def openai(**usage):
    return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": usage}


def cost(row, body):
    return load(FakeHost(row, body=body))["chat"](MSGS)["usage"]["cost"]


def test_tokens_times_the_row_is_an_estimate():
    got = cost(ANTHROPIC, anthropic(input_tokens=1000, output_tokens=2000,
                                    cache_read_input_tokens=100_000,
                                    cache_creation_input_tokens=10_000))
    # 1k × $2 + 2k × $10 + 100k × $0.10 + 10k × $2.50, per million
    assert got == {"usd": pytest.approx(0.057), "source": "estimate",
                   "prices": PRICES.price_of("anthropic", "claude-sonnet-5-6")["checked"]}


@pytest.mark.parametrize("cached, usd", [
    (99_999, 0.0010005),   # 1 in + 99 999 read = the limit: the base price
    (100_000, 0.0050005),  # one more: the step prices the whole prompt
])
def test_a_step_prices_the_whole_call_past_its_limit(cached, usd):
    row = {**ANTHROPIC, "model": "claude-haiku-5-5"}
    got = cost(row, anthropic(input_tokens=1, output_tokens=0, cache_read_input_tokens=cached))
    assert got["usd"] == pytest.approx(usd, rel=1e-3)


def test_the_providers_own_number_wins():
    body = openai(prompt_tokens=10, completion_tokens=5, cost=0.00123)
    assert cost(OPENROUTER, body) == {"usd": 0.00123, "source": "provider"}
    # a free model costs nothing, and the provider says so
    free = openai(prompt_tokens=10, completion_tokens=5, cost=0)
    assert cost(OPENROUTER, free) == {"usd": 0, "source": "provider"}


def test_the_cost_of_a_streamed_call_is_read_from_its_last_chunk():
    sse = "".join(f"data: {json.dumps(c)}\n\n" for c in (
        {"choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                  "cost": 0.5}})) + "data: [DONE]\n\n"
    assert cost(OPENROUTER, sse) == {"usd": 0.5, "source": "provider"}


@pytest.mark.parametrize("row, usage", [
    ({**OPENROUTER}, {"cost": 0.5, "is_byok": True}),
    ({**OPENROUTER}, {}),                                       # it did not say
    ({**OPENROUTER, "backend": "anyai", "model": "claude/claude-opus-5-5"}, {}),
    ({**OPENROUTER, "backend": "ollama", "model": "qwen3:8b"}, {}),
    # only a declared field is a cost
    ({**OPENROUTER, "backend": "generic", "model": "m"}, {"cost": 0.5}),
    # a newer model never takes the price of its family
    ({**OPENROUTER, "backend": "openai", "model": "gpt-6-sol-next"}, {}),
    # a tier the row does not price
    ({**OPENROUTER, "backend": "openai", "model": "gpt-6-sol",
      "options": {"service_tier": "priority"}}, {}),
])
def test_no_known_price_is_unknown_never_zero(row, usage):
    body = openai(prompt_tokens=10, completion_tokens=5, **usage)
    assert cost(row, body) == {"usd": None, "source": "unknown"}


def test_a_reply_without_usage_is_unknown():
    no_usage = {**openai(), "usage": None}
    for row, body in ((ANTHROPIC, anthropic()),
                      ({**OPENROUTER, "backend": "openai", "model": "gpt-6-sol"}, no_usage)):
        assert cost(row, body) == {"usd": None, "source": "unknown"}


def test_a_row_matches_the_exact_id_or_its_dated_form():
    of = PRICES.price_of
    assert of("anthropic", "claude-haiku-4-5-20251001")["model"] == "claude-haiku-4-5"
    assert of("anthropic", "claude-opus-5-6")["model"] == "claude-opus-5-6"
    assert of("anthropic", "claude-opus-5-7") is None
    assert of("openai", "claude-opus-5-6") is None
    assert of("anthropic", None) is None


def test_the_table_is_well_formed():
    keys = [(r["backend"], r["model"]) for r in PRICES.PRICES]
    assert len(keys) == len(set(keys))
    for r in PRICES.PRICES:
        assert r["backend"] in LLM["BACKENDS"] and r["source"]
        date.fromisoformat(r["checked"])
        limits = [s["over"] for s in r["steps"]]
        assert limits == sorted(limits)   # the last step passed is the price
        for p in (r, *r["steps"]):
            assert p["in"] > 0 and p["out"] > 0
            assert 0 <= p["cacheRead"] < p["in"] and p["cacheWrite"] >= 0
