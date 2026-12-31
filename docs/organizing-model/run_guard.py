#!/usr/bin/env python3
"""The nested model with the any@v1 guard, TLC exhaustive up to MAX_STEPS actions.
Inside the anybao dev shell:  python3 run_guard.py"""
import os, random, subprocess, time
os.makedirs("logs", exist_ok=True)
NAMES = {"init": "bao only, confirm=<n>", "initUi": "bao + app user, confirm=<n>",
         "initFix": "bao only, count token", "initUiFix": "bao + app user, count token"}
JOBS = [("initFix", "guardedExceptUnguarded"), ("init", "removeOneOwner"), ("init", "guardedNoSilentSurfacing"),
        ("init", "guardSound"), ("initUi", "confirmIsFresh"), ("initUiFix", "guardedExceptUnguarded"),
        ("init", "guardedNoSilentHiding"), ("init", "guardedExceptDeleteProperty"), ("init", "guardedExceptUnguarded"),
        ("initFix", "guardSound"), ("initFix", "confirmIsFresh"), ("initUiFix", "guardSound"), ("init", "nothingErased")]
out = []
for init, inv in JOBS:
    a = ["quint", "verify", "organizing.qnt", "--main", "guarded", "--backend", "tlc", "--init", init, "--step", "go", "--invariant", inv]
    for _ in range(12):
        p = subprocess.run(a, capture_output=True, text=True); t = p.stdout + p.stderr
        if "[ok]" in t or "[violation]" in t or "QNT" in t: break
        time.sleep(random.uniform(2, 15))
    open(f"logs/guard.{init}.{inv}.log", "w").write("$ " + " ".join(a) + "\n" + t)
    st = next((l.strip() for l in t.splitlines() if "distinct states found" in l and "Progress" not in l), "")
    out.append(f"{NAMES[init]:28s} {inv:28s} " + (f"holds    [TLC exhaustive: {st}]" if "[ok]" in t else f"VIOLATED [{st}]" if "[violation]" in t else "ERROR " + t[-300:]))
    print(out[-1], flush=True)
    open("results-guard.txt", "w").write("\n".join(out) + "\n")
