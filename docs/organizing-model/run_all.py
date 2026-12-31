#!/usr/bin/env python3
"""Run the whole check matrix. Inside the anybao dev shell:  python3 run_all.py
For each (model, invariant): TLC exhaustive check up to MAX_STEPS actions; for a
violated one, the shortest trace by random simulation (1 step, then 2, ...)."""
import json, os, subprocess, sys, concurrent.futures as cf
SPEC = "organizing.qnt"
MODELS = {"nested": ("nested", "init"), "flat": ("flat", "init"), "flat+conventions": ("flat", "initKept")}
INVS = ["nothingErased", "noSilentHiding", "noSilentHidingByMove", "noSilentHidingByDelete", "noSilentSurfacing",
        "blastWithinFiled", "blastWithinFamily", "oneOwnerPerAction", "oneOwnerPerDefinitionAction", "childInParent", "coherent",
        "reversible", "reversibleUnassign", "reversibleMove", "reversibleDeleteCollection",
        "reversibleDeleteProperty", "reversibleUnlessDelete"]
OWNER = {"industry": "Clients", "tier": "Clients", "sla": "Enterprise", "rep": "Key", "due": "Due"}
os.makedirs("logs", exist_ok=True); os.makedirs("itf", exist_ok=True)
def sh(args, log):
    p = subprocess.run(args, capture_output=True, text=True)
    open(log, "w").write("$ " + " ".join(args) + "\n" + p.stdout + p.stderr)
    return p.stdout + p.stderr
def un(x):
    if isinstance(x, dict):
        if "#set" in x: return sorted((un(i) for i in x["#set"]), key=str)
        if "#map" in x: return {un(k): un(v) for k, v in x["#map"]}
        if "#tup" in x: return tuple(un(i) for i in x["#tup"])
        if "#bigint" in x: return int(x["#bigint"])
        return {k: un(v) for k, v in x.items() if k != "#meta"}
    if isinstance(x, list): return [un(i) for i in x]
    return x
def chain(s, c):
    out = []
    while c and c not in out:
        out.append(c)
        c = s["parent"][c] if c in s["alive"] else ""
    return out
def eff(s, o): return sorted({x for c in s["direct"][o] for x in chain(s, c)})
def visible(s, o):
    e = eff(s, o)
    return sorted(p for (ob, p) in s["stored"] if ob == o and p in s["props"] and OWNER[p] in s["alive"] and OWNER[p] in e)
def fmt_act(a):
    k = a["kind"]
    if k in ("assign", "unassign"): return f'{k}({a["obj"]}, {a["coll"]})'
    if k == "setValue": return f'setValue({a["obj"]}, {a["coll"]}.{a["prop"]})'
    if k in ("addProperty", "deleteProperty"): return f'{k}({a["coll"]}.{a["prop"]})'
    if k == "setParent": return f'setParent({a["coll"]}, {a["to"] or "none"})'
    return f'{k}({a["coll"]})'
def fmt_trace(path):
    t = json.load(open(path)); lines = []
    sts = [un(st) for st in t["states"]]
    s0 = sts[0]["s"]
    nest = ", ".join(f"{c} in {p}" for c, p in sorted(s0["parent"].items()) if p) or "no nesting"
    lines.append("    start: " + nest + "; " + "; ".join(f"{o} filed in {s0['direct'][o]} shows {visible(s0, o)}" for o in sorted(s0["direct"])))
    for i, st in enumerate(sts[1:], 1):
        s, prev = st["s"], st["prev"]; ch = []
        for o in sorted(s["direct"]):
            h = sorted(set(visible(prev, o)) - set(visible(s, o))); u = sorted(set(visible(s, o)) - set(visible(prev, o)))
            if h: ch.append(f"{o} no longer shows {[OWNER[p]+'.'+p for p in h]}")
            if u: ch.append(f"{o} now shows {[OWNER[p]+'.'+p for p in u]}")
        lines.append(f"    {i}. {fmt_act(st['last'])}  ->  " + ("; ".join(ch) or "nothing shown changes"))
    s = sts[-1]["s"]
    lines.append("    end: " + "; ".join(f"{o} in {eff(s, o)}" for o in sorted(s["direct"])) + (f"; deleted: {s['dead']}" if s["dead"] else ""))
    return "\n".join(lines)
def check(job):
    label, inv = job; main, init = MODELS[label]; tag = f"{label.replace('+','_')}.{inv}"
    out = sh(["quint", "verify", SPEC, "--main", main, "--backend", "tlc", "--init", init, "--step", "go", "--invariant", inv], f"logs/tlc.{tag}.log")
    import time, random
    for _ in range(12):
        if "[ok]" in out or "[violation]" in out: break
        time.sleep(random.uniform(2, 15))
        out = sh(["quint", "verify", SPEC, "--main", main, "--backend", "tlc", "--init", init, "--step", "go", "--invariant", inv], f"logs/tlc.{tag}.log")
    states = next((l.strip() for l in out.splitlines() if "distinct states found" in l and "left on queue" in l and "Progress" not in l), "")
    if "[ok]" in out: return label, inv, "holds", states, ""
    if "[violation]" not in out: return label, inv, "ERROR", out[-300:], ""
    for n in range(1, 5):
        itf = f"itf/{tag}.itf.json"
        if os.path.exists(itf): os.remove(itf)
        o2 = sh(["quint", "run", SPEC, "--main", main, "--init", init, "--step", "go", "--invariant", inv,
                 "--max-steps", str(n), "--max-samples", "20000", "--out-itf", itf, "--seed", "0x1"], f"logs/sim.{tag}.log")
        if "[violation]" in o2 and os.path.exists(itf):
            return label, inv, f"VIOLATED in {n} step(s)", states, fmt_trace(itf)
    return label, inv, "VIOLATED (TLC), simulation found no short trace", states, ""
jobs = [(m, i) for m in MODELS for i in INVS]
with cf.ThreadPoolExecutor(3) as ex: res = list(ex.map(check, jobs))
with open("results.txt", "w") as f:
    for label in MODELS:
        f.write(f"\n===== model: {label} =====\n")
        for (l, inv, verdict, states, trace) in res:
            if l != label: continue
            f.write(f"{inv:28s} {verdict}" + (f"   [TLC, <=4 actions: {states}]" if verdict == "holds" else "") + "\n")
            if trace: f.write(trace + "\n")
print(open("results.txt").read())
