#!/usr/bin/env python3
"""Check the heal rule. Inside the anybao dev shell:  python3 run_heal.py
One TLC at a time: each JVM takes up to 8G heap plus 24 worker stacks.
TLC exhaustive (whole reachable state space, no step bound) for N=2 and N=3;
for a violated invariant the shortest trace found by random simulation."""
import json, os, random, subprocess, sys, time
RENDER = sys.argv[1:] == ["render"]   # rebuild results-heal.txt from logs/ and itf/ without rerunning
os.makedirs("logs", exist_ok=True); os.makedirs("itf", exist_ok=True)
INVS = ["linesKept", "neverZero", "lineInSection", "healIdempotent", "endSafe", "noEmptyDouble", "noDouble", "allHold"]
src = open("heal.qnt").read()
# heal3: 3 devices, one heading (the two-heading space is ~100x larger); heal3w: 3 devices, two headings (slow)
open("heal3.qnt", "w").write(src.replace("module heal {", "module heal3 {").replace("pure val N = 2", "pure val N = 3").replace("HEADS = Set(1, 2)", "HEADS = Set(1)"))
open("heal3w.qnt", "w").write(src.replace("module heal {", "module heal3w {").replace("pure val N = 2", "pure val N = 3"))
def sh(a, log):
    p = subprocess.run(a, capture_output=True, text=True); t = p.stdout + p.stderr
    open(log, "w").write("$ " + " ".join(a) + "\n" + t); return t
def un(x):
    if isinstance(x, dict):
        if "#set" in x: return sorted((un(i) for i in x["#set"]), key=str)
        if "#map" in x: return {un(k): un(v) for k, v in x["#map"]}
        if "#tup" in x: return tuple(un(i) for i in x["#tup"])
        if "#bigint" in x: return int(x["#bigint"])
        return {k: un(v) for k, v in x.items() if k != "#meta"}
    return [un(i) for i in x] if isinstance(x, list) else x
def doc(r):
    hs = [h for h in r["heads"] if h not in r["htomb"]]; ls = [l for l in r["lines"] if l not in r["ltomb"]]
    out = []
    for h in sorted({x[0] for x in r["heads"]} | {l[0] for l in ls}):
        for k in range(0, 4):
            if k and (h, k) in hs: out.append(f"H{h}.{k}")
            out += [f"line{l[2]}(H{h})" for l in ls if l[0] == h and (l[1] == k or (k == 0 and False))]
    return " ".join(out) or "(blank)"
def trace(path):
    sts = [un(s) for s in json.load(open(path))["states"]]; out = []
    for i, s in enumerate(sts):
        m = {k: sorted({tuple(x) for r in s["rep"].values() for x in r[k]}) for k in ("heads", "htomb", "lines", "ltomb")}
        for r in s["rep"].values():
            for k in r: r[k] = [tuple(x) for x in r[k]]
        out.append(f"    {i}. " + " | ".join(f"dev{d}: {doc(r)}" + (" [seed read]" if s["pc"][d] == "read" else "") for d, r in sorted(s["rep"].items()))
                   + f"  || all synced: {doc(m)}")
    return "\n".join(out)
res = []
MODS = [m for m in [("heal", "heal.qnt"), ("heal3", "heal3.qnt"), ("heal3w", "heal3w.qnt")] if m[0] in os.environ.get("MODS", "heal,heal3").split(",")]
INITS = os.environ.get("INITS", "initImpl,initFirst,initFirstAll").split(",")
INVS = os.environ.get("INVS", ",".join(INVS)).split(",")
EP = ["--server-endpoint", os.environ["APALACHE"]] if os.environ.get("APALACHE") else []   # e.g. localhost:8833, to run beside another check
for mod, f in MODS:
    for init in INITS:
        for inv in INVS:
            tag = f"{mod}.{init}.{inv}"
            a = ["quint", "verify", f, "--main", mod, "--backend", "tlc", "--init", init, "--step", "step", "--invariant", inv] + EP
            for _ in range(15):
                if RENDER: t = open(f"logs/heal.{tag}.log").read() if os.path.exists(f"logs/heal.{tag}.log") else "NOTRUN"; break
                t = sh(a, f"logs/heal.{tag}.log")
                if "[ok]" in t or "[violation]" in t: break
                time.sleep(random.uniform(2, 12))
            st = next((l.strip() for l in t.splitlines() if "distinct states found" in l and "Progress" not in l), "")
            if "[ok]" in t: res.append(f"{mod:5s} {init:12s} {inv:15s} holds     [TLC exhaustive: {st}]"); print(res[-1], flush=True); continue
            if t == "NOTRUN": res.append(f"{mod:5s} {init:12s} {inv:15s} not run"); print(res[-1], flush=True); continue
            if "[violation]" not in t: res.append(f"{mod:5s} {init:12s} {inv:15s} ERROR {t[-300:]}"); print(res[-1], flush=True); continue
            line = f"{mod:5s} {init:12s} {inv:15s} VIOLATED  [TLC: {st}]"
            for n in range(3, 14):
                itf = f"itf/heal.{tag}.itf.json"
                if RENDER:
                    if os.path.exists(itf): line += f"\n  shortest trace found by simulation (H<heading>.<copy>; line<writer>(H<heading>); a line with no heading copy before it in its section has lost its heading):\n" + trace(itf)
                    break
                if os.path.exists(itf): os.remove(itf)
                o = sh(["quint", "run", f, "--main", mod, "--init", init, "--step", "step", "--invariant", inv, "--max-steps", str(n),
                        "--max-samples", "30000", "--out-itf", itf, "--seed", "0x1"], f"logs/healsim.{tag}.log")
                if "[violation]" in o and os.path.exists(itf):
                    line += f"\n  shortest trace found by simulation, {n} steps (H<heading>.<copy>; line<writer>(H<heading>)):\n" + trace(itf); break
            res.append(line); print(line, flush=True)
open(os.environ.get("OUT", "results-heal.txt"), "w").write("\n".join(res) + "\n")
