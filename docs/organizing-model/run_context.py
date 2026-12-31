#!/usr/bin/env python3
import subprocess, os
os.makedirs("logs", exist_ok=True)
out = []
for init in ["init", "initIfVersion", "initHeal", "initHealOwn"]:
    for inv in ["oneSkeleton", "doNotKept", "skeletonStays"]:
        a = ["quint", "verify", "context.qnt", "--main", "context", "--backend", "tlc", "--init", init, "--step", "step", "--invariant", inv]
        p = subprocess.run(a, capture_output=True, text=True); t = p.stdout + p.stderr
        open(f"logs/ctx.{init}.{inv}.log", "w").write("$ " + " ".join(a) + "\n" + t)
        st = next((l.strip() for l in t.splitlines() if "distinct states found" in l), "")
        out.append(f"{init:14s} {inv:14s} " + ("holds   [TLC exhaustive: " + st + "]" if "[ok]" in t else "VIOLATED" if "[violation]" in t else "ERROR " + t[-400:]))
open("results-context.txt", "w").write("\n".join(out) + "\n"); print("\n".join(out))
