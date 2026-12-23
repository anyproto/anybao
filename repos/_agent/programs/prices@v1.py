"""What model providers charge per million tokens, in USD.

`llm@v1` reads this table to estimate what a call cost when the
provider's response does not say. `price_of(backend, model)` → the row,
or None. An estimate, never a bill.
"""

# ADR-006 §8.2. Data only, a program of its own: a price change edits
# this file alone. PRICES is one plain literal, which the drift check
# reads without running it. A row matches the backend and the EXACT model id (or
# the id plus a date, `-20260301`) — never a family prefix. It holds the
# price in force on its `checked` date, at the standard tier. `steps`:
# past `over` prompt tokens the step prices the whole call. No row = no
# estimate: OpenRouter sends the real cost, a subscription or a local
# server has no price per token.

import re

PRICES = [
    {"backend": "anthropic", "model": "claude-fable-5-2",
     "in": 8, "out": 40, "cacheRead": 0.2, "cacheWrite": 10,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-fable-5-1",
     "in": 10, "out": 50, "cacheRead": 0.25, "cacheWrite": 12.5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-fable-5",
     "in": 10, "out": 50, "cacheRead": 1, "cacheWrite": 12.5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-opus-5-6",
     "in": 4, "out": 20, "cacheRead": 0.2, "cacheWrite": 5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-opus-5-5",
     "in": 4, "out": 20, "cacheRead": 0.2, "cacheWrite": 5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-opus-5",
     "in": 5, "out": 25, "cacheRead": 0.5, "cacheWrite": 6.25,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-opus-4-8",
     "in": 5, "out": 25, "cacheRead": 0.5, "cacheWrite": 6.25,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-sonnet-5-6",
     "in": 2, "out": 10, "cacheRead": 0.1, "cacheWrite": 2.5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-sonnet-5-5",
     "in": 2, "out": 10, "cacheRead": 0.1, "cacheWrite": 2.5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-sonnet-5",
     "in": 2, "out": 10, "cacheRead": 0.2, "cacheWrite": 2.5,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-haiku-5-5",
     "in": 0.1, "out": 0.5, "cacheRead": 0.01, "cacheWrite": 0.125,
     "steps": [{"over": 100000, "in": 0.5, "out": 2.5, "cacheRead": 0.05, "cacheWrite": 0.625}],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "anthropic", "model": "claude-haiku-4-5",
     "in": 1, "out": 5, "cacheRead": 0.1, "cacheWrite": 1.25,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "openai", "model": "gpt-6-sol",
     "in": 2, "out": 10, "cacheRead": 0.2, "cacheWrite": 2.5,
     "steps": [{"over": 272000, "in": 4, "out": 15, "cacheRead": 0.4, "cacheWrite": 5}],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "openai", "model": "gpt-6-luna",
     "in": 0.1, "out": 0.5, "cacheRead": 0.01, "cacheWrite": 0.125,
     "steps": [{"over": 272000, "in": 0.2, "out": 0.75, "cacheRead": 0.02, "cacheWrite": 0.25}],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "openai", "model": "gpt-5.6-sol",
     "in": 5, "out": 30, "cacheRead": 0.5, "cacheWrite": 6.25,
     "steps": [{"over": 272000, "in": 10, "out": 45, "cacheRead": 1, "cacheWrite": 12.5}],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "openai", "model": "gpt-5.6-terra",
     "in": 2, "out": 12, "cacheRead": 0.2, "cacheWrite": 2.5,
     "steps": [{"over": 272000, "in": 4, "out": 18, "cacheRead": 0.4, "cacheWrite": 5}],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "openai", "model": "gpt-5.6-luna",
     "in": 0.2, "out": 1.2, "cacheRead": 0.02, "cacheWrite": 0.25,
     "steps": [{"over": 272000, "in": 0.4, "out": 1.8, "cacheRead": 0.04, "cacheWrite": 0.5}],
     "source": "models.dev", "checked": "2026-12-23"},
    {"backend": "gemini", "model": "gemini-3.8-flash",
     "in": 0.75, "out": 3.75, "cacheRead": 0.075, "cacheWrite": 0,
     "steps": [],
     "source": "ai.google.dev", "checked": "2026-12-23"},
    {"backend": "gemini", "model": "gemini-4-argon",
     "in": 4, "out": 20, "cacheRead": 0.2, "cacheWrite": 0,
     "steps": [],
     "source": "models.dev", "checked": "2026-12-23"},
]


def price_of(backend, model):
    """The price row of `model` on `backend`, or None."""
    bare = re.sub(r"-20\d{6}$", "", model or "")
    for row in PRICES:
        if row["backend"] == backend and row["model"] in (model, bare):
            return row
    return None
