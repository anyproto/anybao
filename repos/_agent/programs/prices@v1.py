"""What model providers charge per million tokens, in USD.

`llm@v1` reads this table to estimate what a call cost when the
provider's response does not say. `price_of(backend, model)` → the row,
or None. An estimate, never a bill.
"""

# ADR-006 §8.2. Data only, a program of its own: a price change edits
# this file alone. A row matches the backend and the EXACT model id (or
# the id plus a date, `-20260301`) — never a family prefix. `steps`: past
# `over` prompt tokens the step prices the whole call. No row = no
# estimate: OpenRouter sends the real cost, a subscription or a local
# server has no price per token.

import re


def _row(backend, model, prices, steps=(), source="models.dev", checked="2026-12-23"):
    keys = ("in", "out", "cacheRead", "cacheWrite")
    return {"backend": backend, "model": model, **dict(zip(keys, prices, strict=True)),
            "steps": [{"over": over, **dict(zip(keys, p, strict=True))} for over, p in steps],
            "source": source, "checked": checked}


# (in, out, cacheRead, cacheWrite)
PRICES = [
    _row("anthropic", "claude-fable-5-2", (8, 40, 0.20, 10)),
    _row("anthropic", "claude-fable-5-1", (10, 50, 0.25, 12.50)),
    _row("anthropic", "claude-fable-5", (10, 50, 1, 12.50)),
    _row("anthropic", "claude-opus-5-6", (4, 20, 0.20, 5)),
    _row("anthropic", "claude-opus-5-5", (4, 20, 0.20, 5)),
    _row("anthropic", "claude-opus-5", (5, 25, 0.50, 6.25)),
    _row("anthropic", "claude-opus-4-8", (5, 25, 0.50, 6.25)),
    _row("anthropic", "claude-sonnet-5-6", (2, 10, 0.10, 2.50)),
    _row("anthropic", "claude-sonnet-5-5", (2, 10, 0.10, 2.50)),
    _row("anthropic", "claude-sonnet-5", (2, 10, 0.20, 2.50)),
    _row("anthropic", "claude-haiku-5-5", (0.10, 0.50, 0.01, 0.125),
         steps=[(100_000, (0.50, 2.50, 0.05, 0.625))]),
    _row("anthropic", "claude-haiku-4-5", (1, 5, 0.10, 1.25)),
    _row("openai", "gpt-6-sol", (2, 10, 0.20, 2.50),
         steps=[(272_000, (4, 15, 0.40, 5))]),
    _row("openai", "gpt-6-luna", (0.10, 0.50, 0.01, 0.125),
         steps=[(272_000, (0.20, 0.75, 0.02, 0.25))]),
    _row("openai", "gpt-5.6-sol", (5, 30, 0.50, 6.25),
         steps=[(272_000, (10, 45, 1, 12.50))]),
    _row("openai", "gpt-5.6-terra", (2, 12, 0.20, 2.50),
         steps=[(272_000, (4, 18, 0.40, 5))]),
    _row("openai", "gpt-5.6-luna", (0.20, 1.20, 0.02, 0.25),
         steps=[(272_000, (0.40, 1.80, 0.04, 0.50))]),
    # the price from 2027-01-01; half of it until then
    _row("gemini", "gemini-3.8-flash", (1.50, 7.50, 0.15, 0), source="ai.google.dev"),
    _row("gemini", "gemini-4-argon", (4, 20, 0.20, 0)),
]


def price_of(backend, model):
    """The price row of `model` on `backend`, or None."""
    bare = re.sub(r"-20\d{6}$", "", model or "")
    for row in PRICES:
        if row["backend"] == backend and row["model"] in (model, bare):
            return row
    return None
