"""Run cost (ADR-006 §8): what `llm@v1` records with a call, and the
form of the price table it estimates from.
"""

import ast
import json
from datetime import date
from pathlib import Path

import pytest
from kernelenv import use_prices
from test_llm_module import LLM, MSGS, FakeHost, load

PRICES = use_prices("prices@v1")
PROGRAMS = Path(__file__).resolve().parents[1] / "repos" / "_agent" / "programs"
ANTHROPIC = {"provider": "anthropic", "model": "claude-sonnet-5-6",
             "base_url": "https://api.anthropic.com", "api_key_ref": "k"}
OPENROUTER = {"provider": "openai-compat", "model": "z-ai/glm-5.3",
              "base_url": "https://openrouter.ai/api/v1", "api_key_ref": "k"}
OPENAI = {**OPENROUTER, "model": "gpt-6-sol", "base_url": "https://api.openai.com/v1"}
GEMINI = {**OPENROUTER, "model": "gemini-3.8-flash",
          "base_url": "https://generativelanguage.googleapis.com/v1beta/openai"}
UNKNOWN = {"usd": None, "source": "unknown"}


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


def test_a_step_prices_every_kind_of_token():
    row = {**ANTHROPIC, "model": "claude-haiku-5-5"}
    got = cost(row, anthropic(input_tokens=1000, output_tokens=2000,
                              cache_read_input_tokens=100_000,
                              cache_creation_input_tokens=10_000))
    # 1k × $0.50 + 2k × $2.50 + 100k × $0.05 + 10k × $0.625, per million
    assert got["usd"] == pytest.approx(0.01675)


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
    ({**OPENAI, "model": "gpt-6-sol-next"}, {}),
    # asked for a tier the row does not price, and the reply is silent
    ({**OPENAI, "options": {"service_tier": "priority"}}, {}),
    # the same wire on another host: another biller, another price
    ({**OPENAI, "base_url": "https://eu.api.openai.com/v1"}, {}),
])
def test_no_known_price_is_unknown_never_zero(row, usage):
    body = openai(prompt_tokens=10, completion_tokens=5, **usage)
    assert cost(row, body) == UNKNOWN


@pytest.mark.parametrize("said, priced", [
    ({"service_tier": "standard", "inference_geo": "global", "speed": "standard"}, True),
    ({"service_tier": "standard", "inference_geo": "not_available"}, True),
    ({"service_tier": "priority"}, False),
    ({"inference_geo": "us"}, False),       # 1.1x, a workspace default can set it
    ({"speed": "fast"}, False),
    ({"cache_creation": {"ephemeral_5m_input_tokens": 9, "ephemeral_1h_input_tokens": 0}}, True),
    ({"cache_creation": {"ephemeral_1h_input_tokens": 9}}, False),
])
def test_the_response_says_which_price_tier_was_billed(said, priced):
    got = cost(ANTHROPIC, anthropic(input_tokens=10, output_tokens=5, **said))
    assert got["source"] == ("estimate" if priced else "unknown")


def test_the_response_tier_wins_over_the_one_asked_for():
    def of(row, tier):
        body = {**openai(prompt_tokens=10, completion_tokens=5), "service_tier": tier}
        return cost(row, body)["source"]
    assert of(OPENAI, "default") == "estimate"
    assert of(OPENAI, "fast") == "unknown"      # a project setting, not in the request
    # asked for priority, served and billed at the standard tier
    assert of({**OPENAI, "options": {"service_tier": "priority"}}, "default") == "estimate"
    assert cost({**ANTHROPIC, "options": {"service_tier": "standard_only"}},
                anthropic(input_tokens=10, output_tokens=5,
                          service_tier="standard"))["source"] == "estimate"


@pytest.mark.parametrize("tier, source", [
    (None, "estimate"), ("standard", "estimate"), ("default", "estimate"),
    ("flex", "unknown"), ("priority", "unknown"),
])
def test_gemini_bills_thinking_as_output(tier, source):
    # the recorded shape: 21 thinking tokens only `total_tokens` counts
    body = {**openai(prompt_tokens=13, completion_tokens=0, total_tokens=34),
            "service_tier": tier}
    usage = load(FakeHost(GEMINI, body=body))["chat"](MSGS)["usage"]
    assert usage["out"] == 21 and usage["cost"]["source"] == source
    if source == "estimate":
        row = PRICES.price_of("gemini", GEMINI["model"])
        assert usage["cost"]["usd"] == pytest.approx((13 * row["in"] + 21 * row["out"]) / 1e6)


def test_gemini_without_a_total_keeps_its_count():
    body = openai(prompt_tokens=13, completion_tokens=5)
    assert load(FakeHost(GEMINI, body=body))["chat"](MSGS)["usage"]["out"] == 5


def test_a_stream_that_names_its_tier_late_is_heard():
    sse = "".join(f"data: {json.dumps(c)}\n\n" for c in (
        {"service_tier": None, "choices": [
            {"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]},
        {"service_tier": "priority", "choices": [],
         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})) + "data: [DONE]\n\n"
    assert cost(OPENAI, sse) == UNKNOWN


def test_a_longer_openai_cache_write_is_unknown():
    body = openai(prompt_tokens=10, completion_tokens=5)
    def of(ttl):
        return cost({**OPENAI, "options": {"prompt_cache_options": {"ttl": ttl}}}, body)
    assert of("30m")["source"] == "estimate" and of("12h") == UNKNOWN


def test_a_refusal_before_any_output_may_not_be_billed():
    refused = {**anthropic(input_tokens=1000, output_tokens=0), "stop_reason": "refusal"}
    assert cost(ANTHROPIC, {**refused, "content": []}) == UNKNOWN
    # partway through the reply it always is
    assert cost(ANTHROPIC, refused)["source"] == "estimate"


def test_no_price_table_fails_no_call():
    def broken(_spec):
        raise RuntimeError("no such program")
    host = FakeHost(ANTHROPIC, body=anthropic(input_tokens=10, output_tokens=5))
    assert load(host, use=broken)["chat"](MSGS)["usage"]["cost"] == UNKNOWN


def test_an_anthropic_wire_on_a_gateway_is_unknown():
    row = {**ANTHROPIC, "base_url": "https://gateway.example.com/anthropic"}
    assert cost(row, anthropic(input_tokens=10, output_tokens=5)) == UNKNOWN


def test_a_fault_while_pricing_never_fails_the_call():
    # tokens arrive, one number is not a number
    body = openai(prompt_tokens=10, completion_tokens=5, service_tier=None)
    assert cost(OPENAI, {**body, "service_tier": ["odd"]}) == UNKNOWN
    g = load(FakeHost(OPENAI, body=body))
    g["_price_of"] = lambda *_: {"steps": None}
    reply = g["chat"](MSGS)
    assert reply["usage"]["cost"] == UNKNOWN and reply["parts"][0]["text"] == "ok"


def test_a_reply_without_usage_is_unknown():
    no_usage = {**openai(), "usage": None}
    for row, body in ((ANTHROPIC, anthropic()),
                      (OPENAI, no_usage)):
        assert cost(row, body) == UNKNOWN


def test_a_row_matches_the_exact_id_or_its_dated_form():
    of = PRICES.price_of
    assert of("anthropic", "claude-haiku-4-5-20251001")["model"] == "claude-haiku-4-5"
    assert of("anthropic", "claude-opus-5-6")["model"] == "claude-opus-5-6"
    assert of("anthropic", "claude-opus-5-7") is None
    assert of("openai", "claude-opus-5-6") is None
    assert of("anthropic", None) is None


def test_the_table_is_a_plain_literal():
    # the drift job reads and writes it without running it (ADR-006 §8.2)
    tree = ast.parse((PROGRAMS / "prices@v1.py").read_text())
    [node] = [n for n in tree.body if isinstance(n, ast.Assign)]
    assert ast.literal_eval(node.value) == PRICES.PRICES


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
