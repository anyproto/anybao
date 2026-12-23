"""tools/check_prices.py, offline: what is drift, what is a warning, and
how each public list spells a price (shapes as fetched 2026-12-23).
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_prices", ROOT / "tools/check_prices.py")
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)

HAIKU = {"backend": "anthropic", "model": "claude-haiku-5-5",
         "in": 0.1, "out": 0.5, "cacheRead": 0.01, "cacheWrite": 0.125,
         "steps": [{"over": 100000, "in": 0.5, "out": 2.5,
                    "cacheRead": 0.05, "cacheWrite": 0.625}]}


def models_dev(**change):
    cost = {"input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125,
            "tiers": [{"input": 0.5, "output": 2.5, "cache_read": 0.05, "cache_write": 0.625,
                       "tier": {"type": "context", "size": 100000}}], **change}
    return {"anthropic": {"models": {"claude-haiku-5-5": {"cost": cost}}},
            "google": {"models": {}}}


def litellm(**change):
    return {"claude-haiku-5-5": {
        "input_cost_per_token": 1e-07, "output_cost_per_token": 5e-07,
        "cache_read_input_token_cost": 1e-08, "cache_creation_input_token_cost": 1.25e-07,
        "input_cost_per_token_above_100k_tokens": 5e-07,
        "output_cost_per_token_above_100k_tokens": 2.5e-06,
        "cache_read_input_token_cost_above_100k_tokens": 5e-08,
        "cache_creation_input_token_cost_above_100k_tokens": 6.25e-07,
        # other tiers and lifetimes are not the row's price
        "input_cost_per_token_above_100k_tokens_batches": 2.5e-07,
        "cache_creation_input_token_cost_above_1hr": 2e-07, **change}}


def state(md, ll, row=HAIKU):
    [(_, _, got, _)] = cp.check([row], {"models.dev": md, "LiteLLM": ll})
    return got


def test_both_lists_agree():
    assert state(models_dev(), litellm()) == "ok"


def test_one_list_alone_is_a_warning_both_are_drift():
    old, new = models_dev(), models_dev(input=0.2)
    assert state(new, litellm()) == "warning"
    assert state(old, litellm(input_cost_per_token=2e-07)) == "warning"
    assert state(new, litellm(input_cost_per_token=2e-07)) == "drift"
    # even when the two do not agree with each other
    assert state(new, litellm(input_cost_per_token=3e-07)) == "drift"
    # the only list that has the model decides alone
    assert state(new, {}) == "drift" and state(old, {}) == "ok"


def test_a_model_on_no_list_is_a_warning():
    assert state(models_dev(), {}, {**HAIKU, "model": "claude-new"}) == "warning"


def test_steps_are_part_of_the_price():
    dearer = [{"input": 0.6, "output": 2.5, "cache_read": 0.05, "cache_write": 0.625,
               "tier": {"type": "context", "size": 100000}}]
    assert state(models_dev(tiers=dearer), {}) == "drift"
    assert state(models_dev(tiers=[]), {}) == "drift"
    assert state({"anthropic": {"models": {}}}, litellm(), {**HAIKU, "steps": []}) == "drift"


def test_a_number_the_list_leaves_out_is_not_compared():
    md = models_dev()
    del md["anthropic"]["models"]["claude-haiku-5-5"]["cost"]["cache_write"]
    assert state(md, {}) == "ok"


def test_the_real_table_is_read_without_running_it():
    rows = cp.table()
    assert rows and all(r["backend"] in cp.MODELS_DEV and r["backend"] in cp.LITELLM
                        for r in rows)


@pytest.mark.parametrize("broken", [("LiteLLM",), ("models.dev", "LiteLLM")])
def test_a_list_that_cannot_be_read_fails(monkeypatch, tmp_path, capsys, broken):
    good = {cp.LISTS["models.dev"][0]: models_dev(), cp.LISTS["LiteLLM"][0]: litellm()}

    def fetch(url):
        if url in [cp.LISTS[n][0] for n in broken]:
            raise OSError("down")
        return good[url]
    monkeypatch.setattr(cp, "fetch", fetch)
    monkeypatch.setattr(cp, "table", lambda: [HAIKU])
    out = tmp_path / "report.md"
    monkeypatch.setattr("sys.argv", ["check_prices", "--report", str(out)])
    assert cp.main() == 1
    assert "LiteLLM could not be read" in capsys.readouterr().out
    assert "LiteLLM could not be read" in out.read_text()
    # with both lists back it passes
    broken = ()
    assert cp.main() == 0
