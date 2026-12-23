"""Compare the model price table with two public price lists (ADR-006 §8.4).

The rows of repos/_agent/programs/prices@v1.py against models.dev and
LiteLLM's list. A row fails when no list that has the model agrees with
it. One list that agrees is enough: the lists disagree with each other
for weeks at a time, so the other one is only a warning, and so is a
model that no list has. A list or a table that cannot be read fails
(exit 1). The table is parsed, never run. Needs network access.
--report writes the comparison as Markdown, for a CI run's summary.
"""

import argparse
import ast
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "repos/_agent/programs/prices@v1.py"
KINDS = ("in", "out", "cacheRead", "cacheWrite")

# backend → the provider's key on models.dev; LiteLLM's model id prefix
MODELS_DEV = {"anthropic": "anthropic", "openai": "openai", "gemini": "google"}
LITELLM = {"anthropic": "", "openai": "", "gemini": "gemini/"}
_MODELS_DEV_KINDS = ("input", "output", "cache_read", "cache_write")
_LITELLM_KINDS = ("input_cost_per_token", "output_cost_per_token",
                  "cache_read_input_token_cost", "cache_creation_input_token_cost")
_LITELLM_STEP = re.compile(r"input_cost_per_token_above_(\d+)k_tokens$")


def table(path=TABLE):
    """The PRICES literal of the program, read without running it."""
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign) and [getattr(t, "id", "") for t in node.targets] == [
                "PRICES"]:
            return ast.literal_eval(node.value)
    raise ValueError(f"no PRICES in {path.name}")


def price(numbers):
    """Four USD-per-million numbers, rounded; None where one is not given."""
    return tuple(None if n is None else round(float(n), 6) for n in numbers)


def of_row(row):
    """A price: {prompt tokens past which it applies: the four numbers}."""
    return {s.get("over", 0): price(s[k] for k in KINDS) for s in (row, *row["steps"])}


def of_models_dev(data, backend, model):
    cost = data[MODELS_DEV[backend]]["models"].get(model, {}).get("cost")
    if not cost:
        return None
    steps = {t["tier"]["size"]: t for t in cost.get("tiers", ())
             if t["tier"]["type"] == "context"}
    return {over: price(c.get(k) for k in _MODELS_DEV_KINDS)
            for over, c in {0: cost, **steps}.items()}


def of_litellm(data, backend, model):
    entry = data.get(LITELLM[backend] + model)
    if not entry or "input_cost_per_token" not in entry:
        return None

    def at(suffix):
        return price(None if entry.get(k + suffix) is None else entry[k + suffix] * 1e6
                     for k in _LITELLM_KINDS)
    steps = [m.group(1) for m in map(_LITELLM_STEP.match, entry) if m]
    return {0: at(""), **{int(k) * 1000: at(f"_above_{k}k_tokens") for k in steps}}


LISTS = {
    "models.dev": ("https://models.dev/api.json", of_models_dev),
    "LiteLLM": ("https://raw.githubusercontent.com/BerriAI/litellm/main/"
                "model_prices_and_context_window.json", of_litellm),
}


def agrees(row, listed):
    """The same steps and numbers; a number the list does not give is
    not compared.
    """
    return row.keys() == listed.keys() and all(
        theirs is None or ours == theirs
        for over in row for ours, theirs in zip(row[over], listed[over], strict=True))


def check(rows, lists):
    """[(row, {list name: price or None}, "ok" | "warning" | "drift", why)]"""
    out = []
    for row in rows:
        said = {name: LISTS[name][1](data, row["backend"], row["model"])
                for name, data in lists.items()}
        wrong = [n for n, p in said.items() if p is not None and not agrees(of_row(row), p)]
        right = [n for n, p in said.items() if p is not None and n not in wrong]
        if wrong and not right:
            state, why = "drift", f"{' and '.join(wrong)} no longer agree{'s' * (len(wrong) == 1)}"
        elif wrong:
            state, why = "warning", f"{wrong[0]} disagrees, {right[0]} agrees"
        elif not right:
            state, why = "warning", "on no list"
        else:
            state, why = "ok", ""
        out.append((row, said, state, why))
    return out


def fetch(url):
    """The JSON at `url`; a transient failure is retried."""
    req = urllib.request.Request(url, headers={"User-Agent": "price-check"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read())
        except OSError as error:
            gone = isinstance(error, urllib.error.HTTPError) and error.code < 500
            if gone or attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def shown(listed):
    if listed is None:
        return "-"
    return "; ".join((f"over {over}: " if over else "")
                     + " / ".join("-" if n is None else f"{n:g}" for n in numbers)
                     for over, numbers in sorted(listed.items()))


def report(results, unread):
    lines = ["## Model prices", "",
             "USD per million tokens: in / out / cache read / cache write.", ""]
    lines += [f"- **{name} could not be read:** {error}" for name, error in unread.items()]
    odd = [r for r in results if r[2] != "ok"]
    if odd:
        names = list(odd[0][1])
        lines += ["| model | row | " + " | ".join(names) + " | |",
                  "|---" * (len(names) + 3) + "|"]
        lines += [f"| {row['model']} | {shown(of_row(row))} | "
                  + " | ".join(shown(said[n]) for n in names) + f" | {state}: {why} |"
                  for row, said, state, why in odd]
        lines += ["", "Read the provider's price page, then edit the row in "
                  "`repos/_agent/programs/prices@v1.py` (ADR-006 §8.2)."]
    lines.append(f"\n{len(results) - len(odd)} of {len(results)} rows agree with every list "
                 "that has the model.")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--report", type=Path, help="write the comparison as Markdown")
    args = parser.parse_args()

    lists, unread = {}, {}
    for name, (url, _) in LISTS.items():
        try:
            lists[name] = fetch(url)
        except (OSError, ValueError) as error:
            unread[name] = f"{type(error).__name__}: {error}"
    results = check(table(), lists)
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    for name, error in unread.items():
        print(f"{'::error::' if in_ci else ''}{name} could not be read: {error}")
    for row, _said, state, why in results:
        if state != "ok":
            mark = {"drift": "::error::", "warning": "::warning::"}[state] if in_ci else ""
            print(f"{mark}{state}: {row['backend']} {row['model']}: {why}")
    if args.report:
        args.report.write_text(report(results, unread))
    failed = bool(unread) or any(state == "drift" for _, _, state, _ in results)
    print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
