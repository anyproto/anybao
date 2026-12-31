#!/usr/bin/env python3
"""Shared-space checks, TLC exhaustive (no step bound: the state space is finite).
Inside the anybao dev shell:  python3 run_sharing.py"""
import os, random, subprocess, time
os.makedirs("logs", exist_ok=True)
JOBS = [("fieldsharing", i, "oneDueDate") for i in ("initDup", "initAtomic", "initNestedParent")] + \
       [("nowinner", i, v) for i in ("initLww2", "initAsk2", "initAsk3")
        for v in ("noSilentReplace", "noBlindAct", "noSilentWinner", "noSilentWinnerAfterTurn", "oneRuleActed")]
import sys
if len(sys.argv) > 1: JOBS = [j for j in JOBS if j[2] in sys.argv[1:]]
out = []
for main, init, inv in JOBS:
    a = ["quint", "verify", "sharing2.qnt", "--main", main, "--backend", "tlc", "--init", init, "--step", "step", "--invariant", inv]
    for _ in range(12):
        p = subprocess.run(a, capture_output=True, text=True); t = p.stdout + p.stderr
        if "[ok]" in t or "[violation]" in t or "QNT" in t: break
        time.sleep(random.uniform(2, 15))
    open(f"logs/share.{main}.{init}.{inv}.log", "w").write("$ " + " ".join(a) + "\n" + t)
    st = next((l.strip() for l in t.splitlines() if "distinct states found" in l and "Progress" not in l), "")
    depth = next((l.strip() for l in t.splitlines() if "depth of the complete state graph" in l), "")
    out.append(f"{main:12s} {init:16s} {inv:24s} " + (f"holds    [TLC exhaustive: {st} {depth}]" if "[ok]" in t else f"VIOLATED [{st}]" if "[violation]" in t else "ERROR " + t[-300:]))
    print(out[-1], flush=True)
open("results-sharing.txt" if len(sys.argv) == 1 else "results-sharing.part.txt", "w").write("\n".join(out) + "\n")
