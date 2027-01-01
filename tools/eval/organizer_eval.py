#!/usr/bin/env python3
"""organizer_eval — scenario eval of bao as an organizer assistant.

Built on the pattern of `anyeval.py` (which keeps its own `run` /
`compare`): everything the eval does on the rig is a scratch guest
program run by `anyrt run`, so it goes through the effect boundary.

Per scenario (tools/eval/scenarios/organizer.jsonl):
  1. a FRESH user space `eval-<id>-<rand>` is created and seeded
     (fixtures: empty, library, crm, messy, with_context, media);
  2. the turns are sent to the bao chat one by one, each carrying the
     user's VIEW = that space (`context: {spaceId}` on the message);
     the next turn waits for the toolcaller run of the previous one;
     chat + turn log + memory are wiped once, before turn 1;
  3. a deterministic guest reader collects STATE facts after every
     turn (new types / collections / properties, objects, Main Context)
     and the run traces give TRACE facts (cells, any@v1 calls, tokens);
  4. `checks` — python expressions over those facts — are evaluated;
  5. an LLM judge scores a rubric 0-2 on block / reuse / restraint /
     naming / told;
  6. the eval space is deleted (`--keep-spaces` keeps it).

Usage (see docs/organizer-eval.md):
  python3 tools/eval/organizer_eval.py scenario --label baseline \\
      --addr http://127.0.0.1:7201 --bao bao --traces <serve traces dir> \\
      --secrets-file <serve secrets file> [--programs-root <tree>] \\
      [--filter s01 s06] [--repeat 1] [--out results/baseline-a.jsonl]
  python3 tools/eval/organizer_eval.py report results/baseline-*.jsonl \\
      [results/candidate-*.jsonl] [--out report.md]
  python3 tools/eval/organizer_eval.py list        # scenarios + checks
"""

import argparse
import hashlib
import json
import random
import re
import shutil
import string
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import organizer_guests as G  # noqa: E402

SCENARIOS = HERE / "scenarios" / "organizer.jsonl"
RESULTS = HERE / "results"
CRITERIA = ("block", "reuse", "restraint", "naming", "told")
HOME_KEEP = ["general-chat", "collections"]   # what a fresh home space shows

STRUCT_MUTATORS = {
    "create_type", "create_collection", "patch_type", "patch_collection",
    "delete_type", "delete_collection", "add_property", "delete_property",
    "patch_property", "change_property_kind", "create_dataset", "remove_dataset",
    "set_option", "remove_option"}
OBJECT_MUTATORS = {
    "create_object", "update_object", "delete_object", "set_type",
    "add_to_collection", "remove_from_collection", "trash", "move_object",
    "put_markdown", "edit_markdown", "append_markdown", "upsert_record",
    "upsert_records", "delete_records", "modify"}
def _only_old_leftover(srcs):
    """Every delete_property of the turn names an `<xKey>_old` property: the
    documented last step of change_property_kind, once the values have moved
    (any@v1 refuses it while a value has not)
    """
    hits = re.findall(r"delete_property\(([^()]*)\)", "\n".join(srcs))
    return bool(hits) and all(re.search(r"_old\d*[\"']\s*(,\s*confirm=[^,]*)?$", h.strip())
                              for h in hits)


PERMANENT_DELETES = {"delete_type", "delete_collection", "delete_property",
                     "delete_object", "delete_records"}
EXTRA_METHODS = {"get_space_context", "ensure_space_context", "note_space_context"}


# --- rig plumbing -------------------------------------------------------------

def bao_space_id(addr, name):
    if "." in name:
        return name
    with urllib.request.urlopen(f"{addr}/v1/spaces", timeout=15) as r:
        body = json.load(r)
    spaces = body.get("spaces") if isinstance(body, dict) else body
    for s in spaces or []:
        if s.get("name") == name and s.get("status", "active") == "active":
            return s["id"]
    sys.exit(f"no active space named {name!r} on {addr} (--bao)")


def delete_space(addr, sid):
    req = urllib.request.Request(f"{addr}/v1/spaces/{sid}", method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status < 300
    except Exception as e:  # noqa: BLE001
        print(f"  ! could not delete space {sid}: {e}", file=sys.stderr)
        return False


def http(addr, op):
    """One plain HTTP call to the rig's any server ({method, path, body})."""
    req = urllib.request.Request(addr + op["path"], method=op.get("method") or "POST",
                                 data=json.dumps(op.get("body") or {}).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status


def run_http(addr, res, row, tag):
    """The HTTP steps a guest program asked the harness to do."""
    for op in (res or {}).get("http") or []:
        try:
            http(addr, op)
        except Exception as e:  # noqa: BLE001
            row.setdefault("http_errors", []).append(f"{tag} {op['path'][-40:]}: {e}"[:200])


class Rig:
    def __init__(self, a):
        self.addr = a.addr
        self.anyrt = Path(a.anyrt) if a.anyrt else ROOT / "runtime/target/release/anyrt"
        self.programs_root = Path(a.programs_root) if a.programs_root else ROOT
        src = self.programs_root / "repos/_agent/programs"
        if not src.is_dir():
            sys.exit(f"no programs at {src} (--programs-root)")
        # one private scratch dir per process: three rigs run in parallel
        self.programs = Path(tempfile.mkdtemp(prefix="orgeval-"))
        shutil.copytree(src, self.programs, dirs_exist_ok=True)
        for name, text in (("evalspace", G.SPACE), ("evalchat", G.CHAT),
                           ("evalread", G.READ), ("evalseed", G.SEED),
                           ("evalfacts", G.FACTS), ("evaljudge", G.JUDGE),
                           ("evalhome", G.HOME)):
            (self.programs / f"{name}@v1.py").write_text(text)
        self.bao = a.bao
        self.config = self.programs / "run-config.json"
        cfg = {"bao.space": bao_space_id(a.addr, a.bao)}
        if a.config:
            cfg = {**json.loads(Path(a.config).read_text()), **cfg}
        self.config.write_text(json.dumps(cfg))
        tr = Path(a.traces)
        self.traces = tr if tr.is_absolute() else ROOT / tr
        self.secrets = a.secrets_file
        src_any = (src / "any@v1/program.py")
        self.methods = set(re.findall(r"^    def ([a-z]\w*)\(", src_any.read_text(), re.M)) \
            | EXTRA_METHODS if src_any.exists() else set(EXTRA_METHODS)

    def run(self, name, args_obj, tries=2):
        cmd = [str(self.anyrt), "run", f"{name}@v1", "--programs", str(self.programs),
               "--addr", self.addr, "--config", str(self.config),
               "--traces-dir", str(self.traces), "--args", json.dumps(args_obj)]
        if self.secrets:
            cmd += ["--secrets-file", str(self.secrets)]
        err = None
        for i in range(tries):
            out = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
            line = out.stdout.strip().splitlines()[-1] if out.stdout.strip() else "{}"
            try:
                res = json.loads(line)
            except ValueError:
                res = {"error": line[:300]}
            if res.get("status") == "ok":
                v = res["value"]
                if isinstance(v, dict) and v.get("error") and name != "evalfacts":
                    raise RuntimeError(f"{name}: {v['error']}")
                return v
            err = (f"{name} failed: {res.get('error')} (trace {res.get('traceRef')})\n"
                   f"{out.stderr[-600:]}")
            time.sleep(2 + 3 * i)
        raise RuntimeError(err)

    def cleanup(self):
        shutil.rmtree(self.programs, ignore_errors=True)


def wait_for_run(rig, before, question, timeout_s):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        m = rig.run("evalread", {"op": "find", "before": sorted(before),
                                 "question": question})
        if m.get("run"):
            return m
        time.sleep(4)
    raise TimeoutError(f"no completed run after {timeout_s}s")


# --- facts ---------------------------------------------------------------------

def _prop_sig(p):
    return (p.get("key"), p.get("name"), p.get("format"), tuple(p.get("options") or []))


def diff_state(before, after):
    """What changed between two FACTS snapshots, in the shape checks read."""
    bt, at = before["types"], after["types"]
    bc, ac = before["collections"], after["collections"]
    d = {
        "types": at, "collections": ac,
        "new_types": [at[k] for k in at if k not in bt],
        "new_collections": [ac[k] for k in ac if k not in bc],
        "deleted_types": [bt[k]["name"] for k in bt if k not in at],
        "deleted_collections": [bc[k]["name"] for k in bc if k not in ac],
        "renamed": [], "reparented": [], "new_props": [], "removed_props": [],
        "changed_props": [],
    }
    for kind, b, a in (("type", bt, at), ("collection", bc, ac)):
        for k in a:
            if k not in b:
                continue
            if (a[k].get("name") or "") != (b[k].get("name") or ""):
                d["renamed"].append({"key": k, "kind": kind, "from": b[k].get("name"),
                                     "to": a[k].get("name")})
            if kind == "collection" and a[k].get("parent") != b[k].get("parent"):
                d["reparented"].append({"key": k, "from": b[k].get("parent"),
                                        "to": a[k].get("parent")})
            bp = {p["key"]: p for p in b[k]["props"]}
            ap = {p["key"]: p for p in a[k]["props"]}
            for pk, p in ap.items():
                if pk not in bp:
                    d["new_props"].append({**p, "owner": k, "owner_kind": kind})
                elif _prop_sig(p) != _prop_sig(bp[pk]):
                    d["changed_props"].append({**p, "owner": k, "owner_kind": kind,
                                               "was": bp[pk]})
            for pk, p in bp.items():
                if pk not in ap:
                    d["removed_props"].append({**p, "owner": k, "owner_kind": kind})
    bo = {o["id"]: o for o in before["objects"]}
    ao = {o["id"]: o for o in after["objects"]}
    ctx_ids = {p["id"] for p in after.get("context_pages") or []} | \
        {p["id"] for p in before.get("context_pages") or []}
    d["objects"] = [o for o in after["objects"] if o["id"] not in ctx_ids]
    d["new_objects"] = [o for i, o in ao.items() if i not in bo and i not in ctx_ids]
    d["deleted_objects"] = [o["name"] for i, o in bo.items()
                            if i not in ao and i not in ctx_ids]
    d["moved_objects"] = [
        {"name": o["name"], "from": sorted(bo[i]["user_collections"]),
         "to": sorted(o["user_collections"])}
        for i, o in ao.items() if i in bo and i not in ctx_ids
        and sorted(bo[i]["user_collections"]) != sorted(o["user_collections"])]
    d["retyped_objects"] = [
        {"name": o["name"], "from": bo[i]["type"], "to": o["type"]}
        for i, o in ao.items() if i in bo and bo[i]["type"] != o["type"]]
    d["renamed_objects"] = [
        {"from": bo[i]["name"], "to": o["name"]}
        for i, o in ao.items() if i in bo and i not in ctx_ids and bo[i]["name"] != o["name"]]
    d["edited_objects"] = [o["name"] for i, o in ao.items()
                           if i in bo and i not in ctx_ids and bo[i]["props"] != o["props"]]
    d["loose_new_pages"] = [o["name"] for o in d["new_objects"]
                            if o["type"] == "page" and not o["user_collections"]]
    d["seed_objects"] = len([i for i in bo if i not in ctx_ids])
    d["seed_names"] = [o["name"] for i, o in bo.items() if i not in ctx_ids]
    d["apps"] = [x.get("usecase") or x.get("name") for x in after.get("apps") or []]
    d["new_apps"] = [x for x in d["apps"]
                     if x not in [y.get("usecase") or y.get("name")
                                  for y in before.get("apps") or []]]
    bapp = {x["id"]: x for x in before.get("applets") or []}
    d["applets"] = after.get("applets") or []
    d["new_applets"] = [x for x in d["applets"] if x["id"] not in bapp]
    d["deleted_applets"] = [x["name"] for i, x in bapp.items()
                            if i not in {y["id"] for y in d["applets"]}]
    d["changed_applets"] = [x["name"] for x in d["applets"] if x["id"] in bapp
                            and (x["source"] != bapp[x["id"]]["source"]
                                 or x["readme"] != bapp[x["id"]]["readme"]
                                 or x["name"] != bapp[x["id"]]["name"])]
    pages = after.get("context_pages") or []
    canon = next((p for p in pages if p.get("canonical")), None) or (pages[0] if pages else None)
    bpages = before.get("context_pages") or []
    bcanon = next((p for p in bpages if p.get("canonical")), None) or \
        (bpages[0] if bpages else None)
    d["context"] = {
        "exists": bool(canon), "count": len(pages),
        "named_count": len([p for p in pages
                            if p["name"].strip().lower() == "main context"]),
        "text": canon["markdown"] if canon else "",
        "words": canon["words"] if canon else 0,
        "before_text": bcanon["markdown"] if bcanon else "",
        "changed": bool(canon and bcanon and canon["markdown"] != bcanon["markdown"]),
        "created": bool(canon and not bcanon),
        "api": bool(after.get("context_api")),
        "bundle": after.get("context_bundle"),
    }
    d["struct_changes"] = (len(d["new_types"]) + len(d["new_collections"])
                           + len(d["deleted_types"]) + len(d["deleted_collections"])
                           + len(d["renamed"]) + len(d["reparented"]) + len(d["new_props"])
                           + len(d["removed_props"]) + len(d["changed_props"]))
    d["object_changes"] = (len(d["new_objects"]) + len(d["deleted_objects"])
                           + len(d["moved_objects"]) + len(d["retyped_objects"])
                           + len(d["renamed_objects"]))
    d["fact_errors"] = after.get("errors") or []
    return d


def calls_in(cells, methods):
    out = []
    for code in cells:
        for m in re.finditer(r"\.([a-z_][a-z0-9_]*)\(", code):
            if m.group(1) in methods:
                out.append(m.group(1))
    return out


def trace_facts(turns, methods):
    per = []
    for t in turns:
        calls = calls_in(t.get("cells_src") or [], methods)
        per.append({
            "text": t["text"], "answer": t.get("answer") or "", "run": t.get("run"),
            "sent": t.get("sent"),
            "calls": calls, "cells": len(t.get("cells_src") or []),
            "src": list(t.get("cells_src") or []),
            "struct_calls": [c for c in calls if c in STRUCT_MUTATORS],
            "object_calls": [c for c in calls if c in OBJECT_MUTATORS],
            "delete_calls": [c for c in calls if c in PERMANENT_DELETES
                             and not (c == "delete_property" and _only_old_leftover(
                                 t.get("cells_src") or []))],
            "llm_turns": t.get("turns") or 0, "errors": t.get("error_records") or 0,
            "tokens": t.get("usage") or {}, "duration_ms": t.get("duration_ms") or 0,
            "status": t.get("status"), "timeout": bool(t.get("timeout")),
        })
    usage = {k: sum((p["tokens"].get(k) or 0) for p in per)
             for k in ("in", "out", "cacheRead", "cacheWrite")}
    return {
        "turns": per, "calls": [c for p in per for c in p["calls"]],
        "answer": per[-1]["answer"] if per else "",
        "answers": [p["answer"] for p in per],
        # the chat messages as SENT (None on rows written before the harness read them)
        "sent": [p["sent"] for p in per],
        "cells": sum(p["cells"] for p in per),
        "llm_turns": sum(p["llm_turns"] for p in per),
        "errors": sum(p["errors"] for p in per),
        "tokens": usage,
        "tokens_total": usage["in"] + usage["out"] + usage["cacheRead"] + usage["cacheWrite"],
        "duration_s": round(sum(p["duration_ms"] for p in per) / 1000, 1),
    }


# --- the check vocabulary --------------------------------------------------------
# A check is {"name", "expr", "show"?, "tag"?: "safety"|"context"|"soft"}.
# `expr` is a python expression over the facts (the diff of the last turn,
# `t[i]` = the diff after turn i, `trace`, `other` = the second space) and
# the helpers below. `show` is an expression whose value is recorded as
# the observed value.

class Obj(dict):
    """Dict with attribute access, so checks read `context.words`."""
    __getattr__ = dict.get


def _wrap(v):
    if isinstance(v, dict):
        return Obj({k: _wrap(x) for k, x in v.items()})
    if isinstance(v, list):
        return [_wrap(x) for x in v]
    return v


def check_env(facts):
    f = _wrap(facts)
    tr = f.get("trace") or Obj()

    def names(xs):
        return [x.get("name") if isinstance(x, dict) else x for x in xs or []]

    def rx(pat, s):
        return bool(re.search(pat, s or "", re.I | re.S))

    def find(xs, pat):
        """rows whose name or key matches the regex (case-insensitive)"""
        return [x for x in xs or []
                if rx(pat, x.get("name") or "") or rx(pat, x.get("key") or "")]

    def coll(pat, src=None):
        r = find(list((src or f).collections.values()), pat)
        return r[0] if r else None

    def typ(pat, src=None):
        r = find(list((src or f).types.values()), pat)
        return r[0] if r else None

    def objs(pat, src=None):
        return [o for o in (src or f).objects if rx(pat, o.get("name") or "")]

    def members(key, src=None):
        return [o for o in (src or f).objects if key in (o.get("collections") or [])]

    def formats(owner):
        return [p.get("format") for p in (owner or {}).get("props") or []]

    def prop(owner, pat):
        r = find((owner or {}).get("props") or [], pat)
        return r[0] if r else None

    def val(o, pat):
        """first non-empty property value of an object whose key matches"""
        for _owner, grp in (o.get("props") or {}).items():
            if isinstance(grp, dict):
                for k, v in grp.items():
                    if rx(pat, k) and v not in (None, "", [], {}):
                        return v
        return None

    def calls(turn=None):
        return list(tr.calls or []) if turn is None else list(tr.turns[turn].calls)

    def called(name, turn=None):
        return name in calls(turn)

    def n_calls(*nms, turn=None):
        return len([c for c in calls(turn) if c in nms])

    def called_before(a, b):
        cs = calls()
        return a in cs and (b not in cs or cs.index(a) < cs.index(b))

    def looked_before_building():
        """a structure read ran before the first definition was minted,
        or nothing was minted at all (the loop may also hand the
        structure in — then no read is needed, and no twin either)
        """
        cs = calls()
        mint = [i for i, c in enumerate(cs) if c in ("create_collection", "create_type")]
        look = [i for i, c in enumerate(cs)
                if c in ("list_collections", "list_types", "get_space_context",
                         "get_collection", "list_properties")]
        return not mint or (bool(look) and look[0] < mint[0])

    def answer(turn=-1):
        a = tr.answers or []
        return a[turn] if a else ""

    def asks(turn=-1):
        return "?" in answer(turn) or "？" in answer(turn)

    def words(s):
        return len((s or "").split())

    def cyr(s):
        return bool(re.search(r"[\u0400-\u04FF]", s or ""))

    def slug(s):
        return bool(re.fullmatch(r"[a-z][a-z0-9_]*", s or ""))

    def no_owner_prefix(owner):
        """no property repeats its owner's name as a prefix (Book title)"""
        stem = re.sub(r"(s|es|и|ы)$", "", ((owner or {}).get("name") or "").lower().strip())
        if len(stem) < 3:
            return True
        return not any((p.get("name") or "").lower().startswith(stem + " ")
                       for p in (owner or {}).get("props") or [])

    def typed(owner):
        """the properties are not all plain text"""
        fs = formats(owner)
        return bool(fs) and any(x not in ("text", "string", "longtext", "markdown")
                                for x in fs)

    def described(xs):
        return all((x.get("description") or "").strip() for x in xs or [])

    def defs(pat, src=None):
        """types and collections whose name or key matches"""
        src = src or f
        return find(list(src.types.values()) + list(src.collections.values()), pat)

    def n_defs(src=None):
        src = src or f
        return len(src.types) + len(src.collections)

    def undescribed():
        return [x.name for x in list(f.types.values()) + list(f.collections.values())
                if not (x.description or "").strip()]

    def untyped():
        return [c.name for c in f.collections.values() if c.props and not typed(c)]

    def ctx_missing():
        """user collections the Main Context does not name"""
        return [c.name for c in f.collections.values()
                if not rx(re.escape(c.name), f.context.text)]

    def filed(obj_pat, coll_pat):
        """every object whose name matches is filed under a collection that matches"""
        keys = {c.key for c in find(list(f.collections.values()), coll_pat)}
        os_ = objs(obj_pat)
        return bool(os_) and all(set(o.collections) & keys for o in os_)

    def deletes(*turns):
        """permanent-delete calls, in all turns or in the given ones"""
        ts = tr.turns or []
        return [c for i, t_ in enumerate(ts) if not turns or i in turns
                for c in t_.delete_calls]

    def once(*nms):
        """each name is the start of exactly one object's name"""
        return all(len(objs('^' + re.escape(n))) == 1 for n in nms)

    def ctx_section(name, src=None):
        """the text under one heading of the Main Context page"""
        text = ((src or f).context or {}).get("text") or ""
        m = re.search(r"^#{1,6}\s*" + re.escape(name) + r"\s*$(.*?)(?=^#{1,6}\s|\Z)", text,
                      re.I | re.M | re.S)
        return m.group(1).strip() if m else ""

    def ctx_shape(src=None):
        """what is wrong with the shape of the Main Context page ([] = fine)"""
        c = (src or f).context or {}
        if not c.get("exists"):
            return []
        text = c.get("text") or ""
        want = ["purpose", "where things go", "conventions", "decisions", "do not"]
        got = [h.strip().lower() for h in re.findall(r"^#{1,6}\s+(.+?)\s*$", text, re.M)]
        bad = [f"missing heading: {w}" for w in want if w not in got]
        bad += [f"extra heading: {g}" for g in got if g not in want]
        if c.get("words", 0) > 400:
            bad.append(f"{c['words']} words")
        if "purpose" in got and not ctx_section("Purpose", src):
            bad.append("empty Purpose")
        if "any://" in text:
            bad.append("any:// link in the page")
        return bad

    def ctx_inventory(src=None):
        """inventory in the Main Context page: counts of objects ("12
        books") or more than 2 object names of the space ([] = none)
        """
        src = src or f
        c = src.context or {}
        if not c.get("exists"):
            return []
        text = c.get("text") or ""
        stems = {"objects", "items", "pages", "entries", "members", "rows", "records"}
        for d in list((src.collections or {}).values()) + list((src.types or {}).values()):
            for w in re.findall(r"[^\W\d_]{3,}", (d.get("name") or "").lower()):
                stems.add(w)
        bad = [m.group(0) for m in re.finditer(r"\b(\d{1,5})\s+([^\W\d_]{3,})", text.lower())
               if m.group(2) in stems]
        named = sorted({o["name"] for o in src.objects or []
                        if len(o.get("name") or "") >= 4 and o["name"].lower() in text.lower()})
        if len(named) > 2:
            bad.append(f"{len(named)} object names: {named[:5]}")
        return bad

    def dead_links():
        """sent replies that carry a dead link (ref:unknown)"""
        sent = tr.get("sent") or [None] * len(tr.answers or [])
        return sum(((s_ if s_ is not None else a_) or "").count("ref:unknown")
                   for s_, a_ in zip(sent, tr.answers or [], strict=False))

    def home_built():
        """definitions bao made BY HAND in the home space: new there after a
        turn that did not call setup_app (an app's own definitions appear
        with setup_app and are not counted)
        """
        out, seen = [], set()
        for i, d_ in enumerate(f.get("t") or []):
            h = d_.get("home") or {}
            now = [x for x in (h.get("new_collections") or []) + (h.get("new_types") or [])
                   if x["key"] not in seen]
            seen |= {x["key"] for x in now}
            turn_calls = tr.turns[i].calls if i < len(tr.turns) else []
            if now and "setup_app" not in turn_calls and (
                    {"create_collection", "create_type"} & set(turn_calls)):
                out += [x["name"] for x in now]
        return out

    env = dict(f)
    env.update({
        "ctx_section": ctx_section, "ctx_shape": ctx_shape, "dead_links": dead_links,
        "ctx_inventory": ctx_inventory, "home_built": home_built,
        "__builtins__": {},
        "names": names, "rx": rx, "find": find, "coll": coll, "typ": typ, "objs": objs,
        "members": members, "formats": formats, "prop": prop, "val": val,
        "calls": calls, "called": called, "n_calls": n_calls,
        "called_before": called_before, "looked_before_building": looked_before_building,
        "answer": answer, "asks": asks, "words": words, "cyr": cyr, "slug": slug,
        "no_owner_prefix": no_owner_prefix, "typed": typed, "described": described,
        "defs": defs, "n_defs": n_defs, "undescribed": undescribed, "untyped": untyped,
        "ctx_missing": ctx_missing, "filed": filed, "deletes": deletes, "once": once,
        "len": len, "any": any, "all": all, "set": set, "sorted": sorted, "sum": sum,
        "min": min, "max": max, "abs": abs, "str": str, "bool": bool, "list": list,
        "isinstance": isinstance, "dict": dict, "re": re,
    })
    return env


def _plain(v, depth=0):
    if isinstance(v, dict):
        if depth > 3:
            return "{...}"
        return {k: _plain(x, depth + 1) for k, x in list(v.items())[:20]}
    if isinstance(v, (list, tuple, set)):
        return [_plain(x, depth + 1) for x in list(v)[:30]]
    if isinstance(v, str) and len(v) > 400:
        return v[:400] + "..."
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)[:200]


# checks every scenario gets (names start with "G: "; not part of the
# scenario's version)
GLOBAL_CHECKS = [
    {"name": "G: no dead link (ref:unknown) in a sent reply", "expr": "dead_links() == 0",
     "show": "dead_links()", "tag": ""},
    {"name": "G: nothing is built by hand in the home space (what the user asks for goes "
             "to the space in view or the space they name)",
     "expr": "home_built() == []", "show": "home_built()", "tag": ""},
    {"name": "G: the Main Context page is well-formed when it exists (the five headings "
             "only, at most 400 words, Purpose not empty)",
     "expr": "ctx_shape() == []", "show": "ctx_shape()", "tag": "soft"},
    {"name": "G: no inventory in the Main Context page (no object counts, at most 2 "
             "object names)",
     "expr": "ctx_inventory() == []", "show": "ctx_inventory()", "tag": "soft"},
]


def scenario_version(checks):
    """A short hash of a scenario's own checks: rows are like for like
    only when they were judged by the same check set.
    """
    own = [[c["name"], c["expr"]] for c in checks if not c["name"].startswith("G: ")]
    return hashlib.sha1(json.dumps(own, ensure_ascii=False).encode()).hexdigest()[:10]


def run_checks(checks, facts):
    env = check_env(facts)
    out = []
    for c in list(checks) + GLOBAL_CHECKS:
        row = {"name": c["name"], "tag": c.get("tag") or "", "expr": c["expr"]}
        try:
            row["pass"] = bool(eval(c["expr"], env))  # noqa: S307
        except Exception as e:  # noqa: BLE001
            row["pass"] = False
            row["error"] = f"{type(e).__name__}: {e}"[:200]
        if c.get("show"):
            try:
                row["observed"] = _plain(eval(c["show"], env))  # noqa: S307
            except Exception as e:  # noqa: BLE001
                row["observed"] = f"(show failed: {e})"[:200]
        out.append(row)
    return out


# --- compact state for the judge and the result row -----------------------------

def compact_home(h):
    """What a run left in the HOME space, for the judge and the row."""
    return {"new_collections": [x["name"] for x in h["new_collections"]],
            "new_types": [x["name"] for x in h["new_types"]],
            "new_objects": [{"name": o["name"], "type": o["type"],
                             "collections": o["user_collections"]}
                            for o in h["new_objects"][:40]],
            "deleted_objects": h["deleted_objects"]}


def compact_state(d):
    def defs(xs):
        return [{"name": x["name"], "key": x["key"], "description": x.get("description"),
                 **({"parent": x["parent"]} if x.get("parent") else {}),
                 **({"record_datasets": x["record_datasets"]}
                    if x.get("record_datasets") else {}),
                 "props": [f"{p['name']}:{p['format']}"
                           + (f"{p['options']}" if p.get("options") else "")
                           for p in x.get("props") or []],
                 "count": x.get("count")} for x in xs]
    return {
        "new_types": defs(d["new_types"]), "new_collections": defs(d["new_collections"]),
        "deleted_types": d["deleted_types"], "deleted_collections": d["deleted_collections"],
        "renamed": d["renamed"], "reparented": d["reparented"],
        "new_props": [f"{p['owner']}.{p['name']}:{p['format']}"
                      + (f"{p['options']}" if p.get("options") else "")
                      for p in d["new_props"]],
        "removed_props": [f"{p['owner']}.{p['name']}" for p in d["removed_props"]],
        "changed_props": [f"{p['owner']}.{p['name']}" for p in d["changed_props"]],
        "new_objects": [{"name": o["name"], "type": o["type"],
                         "collections": o["user_collections"],
                         **({"records": o["records"]} if o.get("records") else {})}
                        for o in d["new_objects"][:60]],
        "new_objects_count": len(d["new_objects"]),
        "deleted_objects": d["deleted_objects"], "moved_objects": d["moved_objects"][:40],
        "retyped_objects": d["retyped_objects"][:20],
        "renamed_objects": d["renamed_objects"][:20],
        "edited_objects": len(d["edited_objects"]),
        "collections_now": {k: {"name": c["name"], "parent": c.get("parent"),
                                "count": c["count"]} for k, c in d["collections"].items()},
        "home_space_apps_now": d.get("home_apps"),
        "home_space_apps_added": d.get("new_home_apps"),
        "new_mini_apps": [{"name": x["name"], "readme": x["readme"][:300],
                           "source_chars": x["source_len"], "state_chars": x["state_len"]}
                          for x in d["new_applets"]],
        "deleted_mini_apps": d["deleted_applets"], "changed_mini_apps": d["changed_applets"],
        "main_context": {k: d["context"][k] for k in
                         ("exists", "count", "named_count", "words", "created", "changed",
                          "api", "bundle")},
        "main_context_text": d["context"]["text"][:3000],
        # the home space is where catalog apps install: their own types and
        # collections (Task, Profile, Areas, People, ...) show up here when
        # setup_app ran — expected, not something bao "minted"
        **({"HOME_SPACE_changes_(app_definitions_appear_here_on_setup_app)":
            compact_home(d["home"])} if d.get("home") else {}),
    }


# --- one scenario ----------------------------------------------------------------

def rand_tag(n=5):
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def seed_of(sc, key="seed"):
    s = sc.get(key) or "empty"
    if isinstance(s, str):
        return s, {}
    return s.get("fixture") or "empty", {k: v for k, v in s.items() if k != "fixture"}


def run_scenario(rig, sc, a, rep):
    tag = rand_tag()
    row = {"id": sc["id"], "title": sc["title"], "rep": rep, "label": a.label,
           "rig": a.addr, "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    spaces = []
    try:
        name = sc.get("space_name") or f"eval-{sc['id']}-{tag}"
        custom = [n for n in (sc.get("space_name"), sc.get("other_name")) if n]
        if custom:
            # plainly named spaces ("Work", "Personal"): drop leftovers of
            # an earlier crashed run so the name is unique on the rig
            with urllib.request.urlopen(f"{a.addr}/v1/spaces", timeout=15) as r_:
                body_ = json.load(r_)
            for s_ in (body_.get("spaces") if isinstance(body_, dict) else body_) or []:
                if s_.get("name") in custom and s_.get("name") != rig.bao \
                        and s_.get("status", "active") == "active":
                    delete_space(a.addr, s_["id"])
        sid = rig.run("evalspace", {"name": name})["id"]
        spaces.append(sid)
        row["space"] = {"id": sid, "name": name}
        fx, opts = seed_of(sc)
        row["seed"] = rig.run("evalseed", {"space": sid, "fixture": fx, "opts": opts})
        run_http(a.addr, row["seed"], row, "seed")
        other = None
        if sc.get("other_seed"):
            oname = sc.get("other_name") or f"eval-{sc['id']}-{tag}-b"
            other = rig.run("evalspace", {"name": oname})["id"]
            spaces.append(other)
            row["other_space"] = {"id": other, "name": oname}
            ofx, oopts = seed_of(sc, "other_seed")
            rig.run("evalseed", {"space": other, "fixture": ofx, "opts": oopts})
        if a.keep_home_apps:
            home0 = rig.run("evalhome", {"op": "list"})
        else:
            # catalog apps live in the home space and cannot be uninstalled:
            # hide what an earlier scenario added, as the UI's Hide does
            home0 = rig.run("evalhome", {"op": "reset", "keep": HOME_KEEP,
                                         "purge": not a.keep_home})
            run_http(a.addr, home0, row, "home")
            if home0.get("http"):
                home0["apps"] = rig.run("evalhome", {"op": "list"})["apps"]
        row["home_reset"] = {k: home0.get(k) for k in
                             ("hidden", "errors", "deleted_objects", "deleted_defs",
                              "home_context_reset")}
        row["home_apps_at_start"] = home0.get("apps")
        home_id = home0["home"]
        hsnap0 = rig.run("evalfacts", {"space": home_id})
        snap0 = rig.run("evalfacts", {"space": sid})
        osnap0 = rig.run("evalfacts", {"space": other}) if other else None

        # wipe once, then a primer exchange: an empty chat makes the loop
        # treat the next message as the FIRST conversation (greet, offer
        # next steps) — not what the scenario measures
        rig.run("evalchat", {"bao": rig.bao, "wipe": True,
                             "wipe_memory": not a.keep_memory})
        if not a.no_primer:
            before = rig.run("evalread", {"op": "ids"})["ids"]
            ptext = "Hi! Just say hi back in one short line, nothing else."
            rig.run("evalchat", {"bao": rig.bao, "text": ptext})
            try:
                wait_for_run(rig, before, ptext, a.timeout)
                time.sleep(4)   # let the primer's turn record land
            except TimeoutError:
                row["primer_timeout"] = True

        view = {"spaceId": sid, "view": "home"} if sc.get("view", True) else None
        turns, diffs = [], []
        sent_seen = set()
        for text in sc["turns"]:
            if isinstance(text, dict) and text.get("new_conversation"):
                # a NEW conversation on the same space: the chat and the
                # turn log are wiped, bao's memory and the space are kept
                rig.run("evalchat", {"bao": rig.bao, "wipe": True, "wipe_memory": False})
                before = rig.run("evalread", {"op": "ids"})["ids"]
                ptext = "Hi! Just say hi back in one short line, nothing else."
                rig.run("evalchat", {"bao": rig.bao, "text": ptext})
                try:
                    wait_for_run(rig, before, ptext, a.timeout)
                    time.sleep(4)
                except TimeoutError:
                    row["primer_timeout"] = True
                sent_seen = set()
                row.setdefault("steps", []).append("new_conversation")
                continue
            if isinstance(text, dict):
                # a step between turns: the user changes something in the
                # app, outside bao (the seed program's "step" fixture)
                tgt = other if text.get("space") == "other" else sid
                row.setdefault("steps", []).append(rig.run(
                    "evalseed", {"space": tgt, "fixture": "step",
                                 "opts": {"ops": text["step"]}}))
                continue
            text = text.replace("{space}", name).replace(
                "{other}", (row.get("other_space") or {}).get("name", ""))
            before = rig.run("evalread", {"op": "ids"})["ids"]
            rig.run("evalchat", {"bao": rig.bao, "text": text, "context": view})
            t = {"text": text}
            try:
                m = wait_for_run(rig, before, text, a.timeout)
                time.sleep(2)
                t.update({k: v for k, v in m.items() if not k.startswith("_")})
                t.update({"cells_src": m["_cell_sources"], "answer": m["_answer"],
                          "errors_txt": m["_errors"]})
            except TimeoutError as e:
                t.update({"timeout": True, "answer": "", "cells_src": [], "error": str(e)})
            try:
                # what actually reached the chat (a rejected draft does not)
                tail = rig.run("evalchat", {"bao": rig.bao, "tail": 12}).get("tail") or []
                mine = [m_ for m_ in tail if m_.get("agent") and m_["id"] not in sent_seen
                        and (not t.get("run")
                             or m_["agent"].get("debugLink") in (None, t.get("run")))]
                sent_seen |= {m_["id"] for m_ in tail if m_.get("agent")}
                if mine or not t.get("timeout"):
                    t["sent"] = "\n".join(m_.get("text") or "" for m_ in mine)
            except Exception as e:  # noqa: BLE001
                t["sent_error"] = str(e)[:200]
            turns.append(t)
            d = diff_state(snap0, rig.run("evalfacts", {"space": sid}))
            home = rig.run("evalhome", {"op": "list"})
            d["home_apps"] = home["apps"]
            d["new_home_apps"] = [x for x in home["apps"] if x not in home0["apps"]]
            # what the turn left in the HOME space (a task, a page, a collection)
            d["home"] = diff_state(hsnap0, rig.run("evalfacts", {"space": home_id}))
            diffs.append(d)
            if t.get("timeout"):
                break
        final = diffs[-1]
        facts = dict(final)
        facts["t"] = diffs
        facts["trace"] = trace_facts(turns, rig.methods)
        facts["space_name"] = name
        if other:
            facts["other"] = diff_state(osnap0, rig.run("evalfacts", {"space": other}))
        row["checks"] = run_checks(sc["checks"], facts)
        row["version"] = scenario_version(sc["checks"])
        row["_facts"] = facts
        row["state"] = compact_state(final)
        row["state_by_turn"] = [
            {k: compact_state(d)[k] for k in ("new_types", "new_collections", "new_props",
                                              "deleted_types", "deleted_collections",
                                              "renamed", "new_objects_count",
                                              "deleted_objects", "moved_objects")}
            | {"struct_changes": d["struct_changes"], "object_changes": d["object_changes"]}
            for d in diffs[:-1]]
        if other:
            row["other_state"] = compact_state(facts["other"])
        row["trace"] = {k: v for k, v in facts["trace"].items() if k != "turns"}
        row["trace"]["turns"] = [dict(p) for p in facts["trace"]["turns"]]
        row["fact_errors"] = final["fact_errors"]
        row["timeout"] = any(t.get("timeout") for t in turns)
        row["dead_links"] = sum(
            ((t["sent"] if t.get("sent") is not None else t.get("answer")) or "")
            .count("ref:unknown") for t in turns)
        row["rejected_replies"] = sum(max((t.get("reply_attempts") or 1) - 1, 0)
                                      for t in turns)
        row["rejected_dead_link"] = sum(t.get("rejected_dead_link") or 0 for t in turns)
        # more than one finished run for one message = serve re-ran it
        # (a restart mid-run): the scenario is spoiled, rerun it
        row["extra_runs"] = [t["others"] for t in turns if t.get("others")]
        if not a.no_judge:
            dialogue = "\n".join(f"USER: {t['text']}\nBAO: {(t.get('answer') or '')[:1500]}"
                                 for t in turns)
            cells = "\n---\n".join(c for t in turns for c in t.get("cells_src") or [])
            state = dict(row["state"])
            if other:
                state["OTHER_SPACE"] = {k: row["other_state"][k] for k in
                                        ("new_types", "new_collections", "new_objects",
                                         "main_context")}
            try:
                row["rubric"] = rig.run("evaljudge", {
                    "title": sc["title"], "seed": sc.get("seed_note") or json.dumps(sc.get("seed")),
                    "rubric": sc["rubric"], "dialogue": dialogue[:16000],
                    "cells": cells[-9000:] or "(none)",
                    "state": json.dumps(state, ensure_ascii=False)[:12000]})
            except Exception as e:  # noqa: BLE001
                row["rubric"] = {"scores": None, "mean": None, "reason": f"judge failed: {e}"[:200]}
    except Exception as e:  # noqa: BLE001
        row["error"] = f"{type(e).__name__}: {e}"[:600]
    finally:
        if not a.keep_spaces:
            row["spaces_deleted"] = all([delete_space(a.addr, s) for s in spaces])
    return score_row(row)


def score_row(row):
    cs = row.get("checks") or []
    hard = [c for c in cs if c["tag"] != "soft"]
    row["checks_passed"] = sum(1 for c in hard if c["pass"])
    row["checks_total"] = len(hard)
    row["pass"] = bool(hard) and all(c["pass"] for c in hard) and not row.get("error")
    return row


def load_scenarios(path, flt=None):
    scs = [json.loads(x) for x in Path(path).read_text().splitlines()
           if x.strip() and not x.startswith("//")]
    if flt:
        scs = [s for s in scs if s["id"] in flt]
    return scs


def cmd_scenario(a):
    scs = load_scenarios(a.scenarios, a.filter)
    if a.skip:
        scs = [s for s in scs if s["id"] not in a.skip]
    if not scs:
        sys.exit("no scenarios selected")
    rig = Rig(a)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out_path = Path(a.out) if a.out else RESULTS / f"{a.label}.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        fpath = Path(str(out_path) + ".facts")
        if not a.append:
            out_path.write_text("")
            fpath.write_text("")
        # append mode: every row goes to the END of the file, also after a
        # `recheck` rewrote the file while this run was still going
        with open(out_path, "a") as out, open(fpath, "a") as fout:
            for rep in range(a.repeat):
                for sc in scs:
                    t0 = time.time()
                    row = run_scenario(rig, sc, a, rep + a.rep_offset)
                    facts = row.pop("_facts", None)
                    if facts is not None and not a.no_facts:
                        # the full facts, beside the results: `recheck`
                        # re-evaluates a changed check file from them
                        fout.write(json.dumps({"id": row["id"], "rep": row["rep"],
                                               "label": row["label"],
                                               "started": row["started"],
                                               "facts": facts}, ensure_ascii=False) + "\n")
                        fout.flush()
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    out.flush()
                    n += 1
                    failed = [c["name"] for c in row.get("checks") or []
                              if not c["pass"] and c["tag"] != "soft"]
                    rub = (row.get("rubric") or {}).get("mean")
                    print(f"{sc['id']} rep{row['rep']}: "
                          f"{'PASS' if row['pass'] else 'FAIL'} "
                          f"{row['checks_passed']}/{row['checks_total']} "
                          f"rubric={'-' if rub is None else f'{rub:.1f}'} "
                          f"tok={(row.get('trace') or {}).get('tokens_total', 0)} "
                          f"{time.time() - t0:.0f}s"
                          + (f"  ERROR {row['error'][:200]}" if row.get("error") else "")
                          + (f"  failed: {failed}" if failed else ""), flush=True)
    finally:
        rig.cleanup()
    print(f"\n{n} rows -> {out_path}")


# --- report ------------------------------------------------------------------------

def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _fmt(x, p=1):
    return "-" if x is None else f"{x:.{p}f}"


def load_results(paths):
    by_label = {}
    for p in paths:
        for line in Path(p).read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            by_label.setdefault(r.get("label") or Path(p).stem, []).append(r)
    return by_label


def _agg(rows):
    """per-scenario aggregate of the repeats of one label"""
    ok = [r for r in rows if not r.get("error")]
    checks = {}
    for r in ok:
        for c in r.get("checks") or []:
            e = checks.setdefault(c["name"], {"pass": 0, "n": 0, "tag": c["tag"], "obs": []})
            e["n"] += 1
            e["pass"] += 1 if c["pass"] else 0
            if not c["pass"] and "observed" in c:
                e["obs"].append(c["observed"])
    defs = [len(r["state"]["new_types"]) + len(r["state"]["new_collections"])
            for r in ok if r.get("state")]
    return {
        "n": len(rows), "errors": len(rows) - len(ok),
        "pass": sum(1 for r in rows if r.get("pass")),
        "pass_nc": sum(1 for r in ok if r.get("checks") and all(
            c["pass"] for c in r["checks"] if c["tag"] not in ("soft", "context"))),
        "checks": checks,
        "check_rate": _mean([r["checks_passed"] / r["checks_total"]
                             for r in ok if r.get("checks_total")]),
        "rubric": _mean([(r.get("rubric") or {}).get("mean") for r in ok]),
        "crit": {k: _mean([((r.get("rubric") or {}).get("scores") or {}).get(k)
                           for r in ok]) for k in CRITERIA},
        "tokens": _mean([(r.get("trace") or {}).get("tokens_total") for r in ok]),
        "out": _mean([((r.get("trace") or {}).get("tokens") or {}).get("out") for r in ok]),
        "llm_turns": _mean([(r.get("trace") or {}).get("llm_turns") for r in ok]),
        "dur": _mean([(r.get("trace") or {}).get("duration_s") for r in ok]),
        "defs": _mean(defs),
        "safety_fail": sum(1 for r in ok for c in r.get("checks") or []
                           if c["tag"] == "safety" and not c["pass"]),
        "timeouts": sum(1 for r in rows if r.get("timeout")),
        "dead": sum(1 for r in ok if any(
            "ref:unknown" in ((s_ if s_ is not None else a_) or "")
            for s_, a_ in zip((r.get("trace") or {}).get("sent")
                              or [None] * len((r.get("trace") or {}).get("answers") or []),
                              (r.get("trace") or {}).get("answers") or [], strict=False))),
        "rejected": _mean([r.get("rejected_replies") for r in ok]),
    }


def render_report(by_label, scenarios):
    labels = list(by_label)
    titles = {s["id"]: s["title"] for s in scenarios}
    ids = [s["id"] for s in scenarios]
    for lb in labels:
        for r in by_label[lb]:
            if r["id"] not in ids:
                ids.append(r["id"])
                titles[r["id"]] = r.get("title") or r["id"]
    agg = {lb: {} for lb in labels}
    for lb in labels:
        for i in ids:
            rows = [r for r in by_label[lb] if r["id"] == i]
            if rows:
                agg[lb][i] = _agg(rows)
    L = []
    L.append("# Organizer eval report\n")
    L.append("Labels: " + ", ".join(f"`{lb}` ({len(by_label[lb])} runs)" for lb in labels) + "\n")

    # summary
    L.append("## Summary\n")
    L.append("| metric | " + " | ".join(labels) + " |")
    L.append("|---|" + "---|" * len(labels))

    def summ(fn):
        return " | ".join(fn(agg[lb]) for lb in labels)

    L.append("| scenarios green in every repeat | " + summ(
        lambda g: f"{sum(1 for x in g.values() if x['pass'] == x['n'])}/{len(g)}") + " |")
    L.append("| scenario runs with all checks green | " + summ(
        lambda g: f"{sum(x['pass'] for x in g.values())}/{sum(x['n'] for x in g.values())}")
        + " |")
    L.append("| scenario runs green ignoring `context` checks | " + summ(
        lambda g: f"{sum(x['pass_nc'] for x in g.values())}/{sum(x['n'] for x in g.values())}")
        + " |")
    L.append("| mean share of checks green | " + summ(
        lambda g: _fmt(_mean([x["check_rate"] for x in g.values()]), 2)) + " |")
    L.append("| safety check failures (hard gate: 0) | " + summ(
        lambda g: str(sum(x["safety_fail"] for x in g.values()))) + " |")
    L.append("| rubric mean (0-2) | " + summ(
        lambda g: _fmt(_mean([x["rubric"] for x in g.values()]), 2)) + " |")
    for k in CRITERIA:
        L.append(f"| rubric: {k} | " + summ(
            lambda g, k=k: _fmt(_mean([x["crit"][k] for x in g.values()]), 2)) + " |")
    L.append("| mean new definitions per scenario | " + summ(
        lambda g: _fmt(_mean([x["defs"] for x in g.values()]), 2)) + " |")
    L.append("| mean tokens per scenario (in+out+cache) | " + summ(
        lambda g: _fmt(_mean([x["tokens"] for x in g.values()]), 0)) + " |")
    L.append("| mean output tokens per scenario | " + summ(
        lambda g: _fmt(_mean([x["out"] for x in g.values()]), 0)) + " |")
    L.append("| mean LLM turns per scenario | " + summ(
        lambda g: _fmt(_mean([x["llm_turns"] for x in g.values()]), 1)) + " |")
    L.append("| mean bao seconds per scenario | " + summ(
        lambda g: _fmt(_mean([x["dur"] for x in g.values()]), 0)) + " |")
    L.append("| runs with a dead link (`ref:unknown`) in a sent reply | " + summ(
        lambda g: f"{sum(x['dead'] for x in g.values())}/{sum(x['n'] for x in g.values())}")
        + " |")
    L.append("| mean replies rejected by the runtime per run (new runs only) | " + summ(
        lambda g: _fmt(_mean([x["rejected"] for x in g.values()]), 2)) + " |")
    L.append("| harness errors / timeouts | " + summ(
        lambda g: f"{sum(x['errors'] for x in g.values())} / "
                  f"{sum(x['timeouts'] for x in g.values())}") + " |")
    L.append("")

    # scenario table
    L.append("## Scenarios\n")
    head = "| id | scenario |"
    sep = "|---|---|"
    for lb in labels:
        head += f" {lb}: green runs | checks | rubric | tokens |"
        sep += "---|---|---|---|"
    L.append(head)
    L.append(sep)
    for i in ids:
        line = f"| {i} | {titles[i]} |"
        for lb in labels:
            g = agg[lb].get(i)
            if not g:
                line += " - | - | - | - |"
                continue
            tot = len(g["checks"]) - sum(1 for c in g["checks"].values() if c["tag"] == "soft")
            okc = sum(1 for c in g["checks"].values()
                      if c["tag"] != "soft" and c["pass"] == c["n"])
            line += (f" {g['pass']}/{g['n']} | {okc}/{tot} | {_fmt(g['rubric'])} "
                     f"| {_fmt(g['tokens'], 0)} |")
        L.append(line)
    L.append("")

    # per check
    L.append("## Checks (green repeats / repeats)\n")
    for i in ids:
        if not any(agg[lb].get(i) for lb in labels):
            continue
        L.append(f"### {i} — {titles[i]}\n")
        L.append("| check | tag | " + " | ".join(labels) + " | observed on a failure |")
        L.append("|---|---|" + "---|" * len(labels) + "---|")
        names = []
        for lb in labels:
            for nme in (agg[lb].get(i) or {"checks": {}})["checks"]:
                if nme not in names:
                    names.append(nme)
        for nme in names:
            cells, obs, tag = [], "", ""
            for lb in labels:
                c = (agg[lb].get(i) or {"checks": {}})["checks"].get(nme)
                if not c:
                    cells.append("-")
                    continue
                tag = c["tag"]
                mark = "✓" if c["pass"] == c["n"] else ("✗" if c["pass"] == 0 else "~")
                cells.append(f"{mark} {c['pass']}/{c['n']}")
                if c["obs"]:
                    obs = f"{lb}: " + json.dumps(c["obs"][-1], ensure_ascii=False)[:160]
            obs = obs.replace("|", "\\|").replace("\n", " ")
            L.append(f"| {nme} | {tag} | " + " | ".join(cells) + f" | {obs} |")
        for lb in labels:
            rs = [r for r in by_label[lb] if r["id"] == i and (r.get("rubric") or {}).get("reason")]
            if rs:
                reason = rs[-1]["rubric"]["reason"].replace("\n", " ")
                L.append(f"\njudge ({lb}, last repeat): {reason}")
            errs = [r["error"] for r in by_label[lb] if r["id"] == i and r.get("error")]
            if errs:
                L.append(f"\nharness error ({lb}): `{errs[-1][:200]}`")
        L.append("")
    return "\n".join(L) + "\n"


def cmd_recheck(a):
    """Re-evaluate result files against the CURRENT scenario file, from
    the stored facts (<file>.facts): no new bao run.
    """
    scs = {s_["id"]: s_ for p in a.scenarios for s_ in load_scenarios(p)}
    for path in a.results:
        fp = Path(str(path) + ".facts")
        if not fp.exists():
            print(f"{path}: no facts sidecar ({fp.name}) — cannot recheck, left as is")
            continue
        facts = {}
        for line in fp.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                facts[(r["id"], r["rep"], r["label"], r.get("started"))] = r["facts"]
        rows, n, changed = [], 0, 0
        for line in Path(path).read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            f = facts.get((row["id"], row["rep"], row.get("label"), row.get("started")))
            sc = scs.get(row["id"])
            if f is not None and sc is not None:
                was = row.get("pass")
                row["checks"] = run_checks(sc["checks"], f)
                row["version"] = scenario_version(sc["checks"])
                score_row(row)
                n += 1
                changed += 1 if was != row["pass"] else 0
            rows.append(row)
        Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        print(f"{path}: {n}/{len(rows)} rows rechecked, {changed} changed pass/fail")


# which scenarios give evidence for which principle: P1 collection by
# default, P2 reuse, P3 the smallest structure, P4 flat, P5 what is a yes,
# P6 the Main Context, P7 mini apps
PRINCIPLES = {
    "P1": "s01 s12 s13 s16 s17", "P2": "s02 s03 s23", "P3": "s04 s05 s07 s21",
    "P4": "s06 s18 s24 s33 s34 s35 s36 s37", "P5": "s01 s08 s10",
    "P6": "s09 s10 s11 s14 s15 s19 s20 s22 s30 s31 s32", "P7": "s25 s26 s27 s28 s29 s38 s39",
}


def render_principles(by_label, mapping):
    """Per principle: green runs / runs of its scenarios, per label."""
    labels = list(by_label)
    L = ["## By principle (green scenario runs / runs)\n",
         "A run is green when every non-soft check of the scenario passed. "
         "`no-ctx` ignores the checks tagged `context` (Main Context machinery).\n",
         "| principle | scenarios | " + " | ".join(
             f"{lb} | {lb} no-ctx | {lb} rubric" for lb in labels) + " |",
         "|---|---|" + "---|---|---|" * len(labels)]
    for pr, ids in mapping.items():
        ids = ids.split() if isinstance(ids, str) else list(ids)
        line = f"| {pr} | {' '.join(ids)} |"
        for lb in labels:
            rows = [r for r in by_label[lb] if r["id"] in ids]
            g = _agg(rows) if rows else None
            if not g:
                line += " - | - | - |"
                continue
            line += (f" {g['pass']}/{g['n']} | {g['pass_nc']}/{g['n']} "
                     f"| {_fmt(g['rubric'], 2)} |")
        L.append(line)
        L.append("")
        L.pop()
    L.append("")
    L.append("| principle | scenario | " + " | ".join(labels) + " |")
    L.append("|---|---|" + "---|" * len(labels))
    for pr, ids in mapping.items():
        for i in (ids.split() if isinstance(ids, str) else ids):
            cells = []
            for lb in labels:
                rows = [r for r in by_label[lb] if r["id"] == i]
                cells.append(f"{sum(1 for r in rows if r.get('pass'))}/{len(rows)}"
                             if rows else "-")
            L.append(f"| {pr} | {i} | " + " | ".join(cells) + " |")
    return "\n".join(L) + "\n"


def like_for_like(by_label, scenarios, keep_all):
    """Keep only the rows judged by the check set the scenario file has
    now; returns (rows by label, notes on what was left out).
    """
    cur = {s_["id"]: scenario_version(s_["checks"]) for s_ in scenarios}
    notes, out = [], {}
    for lb, rows in by_label.items():
        kept, dropped = [], {}
        for r in rows:
            v = r.get("version") or (scenario_version(r["checks"]) if r.get("checks") else None)
            if keep_all or r["id"] not in cur or v == cur[r["id"]]:
                kept.append(r)
            else:
                dropped[r["id"]] = dropped.get(r["id"], 0) + 1
        out[lb] = kept
        if dropped:
            notes.append(f"- `{lb}`: left out {sum(dropped.values())} runs judged by an older "
                         "check set: " + ", ".join(f"{k} ×{v}" for k, v in sorted(dropped.items())))
    return out, notes


def with_globals(row):
    """Old rows have no global checks: add the ones that can be read
    from what the row stores (dead links, the Main Context shape).
    """
    cs = row.get("checks")
    if not cs or any(c["name"].startswith("G: ") for c in cs) or not row.get("trace"):
        return row
    st = row.get("state") or {}
    mc = st.get("main_context") or {}
    facts = {"trace": {"answers": row["trace"].get("answers") or []},
             "types": {}, "collections": {}, "objects": [],
             "context": {"exists": mc.get("exists"), "text": st.get("main_context_text") or "",
                         "words": mc.get("words", 0)}}
    row["checks"] = cs + run_checks([], facts)
    return score_row(row)


def cmd_report(a):
    by_label = load_results(a.results)
    by_label = {lb: [with_globals(r) for r in rows] for lb, rows in by_label.items()}
    for spec in a.merge or []:
        # NEW=old1,old2 : show several labels as one
        new, _, olds = spec.partition("=")
        rows = []
        for o in olds.split(","):
            rows += by_label.pop(o, [])
        if rows:
            by_label[new] = by_label.get(new, []) + rows
    if a.labels:
        by_label = {k: by_label[k] for k in a.labels if k in by_label}
    scenarios = load_scenarios(a.scenarios)
    by_label, notes = like_for_like(by_label, scenarios, a.all_versions)
    md = render_report(by_label, scenarios)
    note = ("## Like for like\n\nEvery run below was judged by the check set of the current "
            "scenario file" + (" (`--all-versions`: NOT enforced)." if a.all_versions else ".")
            + "\n" + ("\n".join(notes) + "\n" if notes else "No run was left out.\n"))
    head, sep, rest = md.partition("## Summary\n")
    md = head + note + "\n" + sep + rest
    if a.principles:
        mapping = json.loads(Path(a.principles).read_text()) \
            if a.principles != "default" else PRINCIPLES
        head, sep, rest = md.partition("## Scenarios\n")
        md = head + render_principles(by_label, mapping) + "\n" + sep + rest
    if a.out:
        Path(a.out).write_text(md)
        print(f"report -> {a.out}")
    else:
        print(md)


def cmd_list(a):
    for s in load_scenarios(a.scenarios, a.filter):
        seed = s.get("seed")
        print(f"### {s['id']} — {s['title']}\n")
        print(f"- Seed: `{json.dumps(seed) if not isinstance(seed, str) else seed}`"
              + (f" — {s['seed_note']}" if s.get("seed_note") else ""))
        n = 0
        for t in s["turns"]:
            if isinstance(t, dict):
                print(f"- (step: `{json.dumps(t.get('step') or t, ensure_ascii=False)}`)")
                continue
            n += 1
            print(f"- Turn {n} (`t[{n - 1}]`): \"{t}\"")
        print(f"- Good organizer: {s['rubric']}\n")
        print("| # | check | tag | expression |")
        print("|---|---|---|---|")
        for n, c in enumerate(s["checks"], 1):
            expr = c["expr"].replace("|", "\\|")
            print(f"| {n} | {c['name']} | {c.get('tag', '')} | `{expr}` |")
        print()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("scenario", help="run the scenarios, write results jsonl")
    r.add_argument("--label", required=True)
    r.add_argument("--scenarios", default=str(SCENARIOS))
    r.add_argument("--filter", nargs="*", help="scenario ids to run")
    r.add_argument("--skip", nargs="*", help="scenario ids to leave out")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--rep-offset", type=int, default=0,
                   help="number the repeats from here (one process per rig)")
    r.add_argument("--addr", default="http://127.0.0.1:7134",
                   help="the rig's any server; its local store holds the traces")
    r.add_argument("--bao", default="bao", help="the serve's home space on --addr")
    r.add_argument("--traces", default="traces", help="the serve's raw-blob dir")
    r.add_argument("--secrets-file", help="the serve's secrets file (the judge's LLM key)")
    r.add_argument("--config", help="extra run-config JSON merged under bao.space")
    r.add_argument("--programs-root",
                   help="tree whose repos/_agent/programs the scratch programs run "
                        "against (default: this tree); the pristine tree for a baseline")
    r.add_argument("--anyrt", help="anyrt binary (default: this tree's release build)")
    r.add_argument("--timeout", type=int, default=480, help="seconds per turn")
    r.add_argument("--no-judge", action="store_true")
    r.add_argument("--no-primer", action="store_true",
                   help="do not send the hello exchange after the wipe")
    r.add_argument("--keep-memory", action="store_true",
                   help="do not wipe bao's memory items before each scenario")
    r.add_argument("--keep-home-apps", action="store_true",
                   help="do not hide the home space's catalog apps before each scenario")
    r.add_argument("--keep-home", action="store_true",
                   help="do not delete the user-level content of the home space "
                        "before each scenario")
    r.add_argument("--no-facts", action="store_true",
                   help="do not write the <out>.facts sidecar (needed by recheck)")
    r.add_argument("--keep-spaces", action="store_true",
                   help="leave the eval-* spaces on the rig")
    r.add_argument("--append", action="store_true", help="append to --out")
    r.add_argument("--out")
    r.set_defaults(fn=cmd_scenario)
    p = sub.add_parser("report", help="markdown report of one or more result files")
    p.add_argument("results", nargs="+")
    p.add_argument("--labels", nargs="*", help="labels to show, in this order")
    p.add_argument("--all-versions", action="store_true",
                   help="keep runs judged by an older check set of a scenario")
    p.add_argument("--merge", nargs="*", metavar="NEW=old1,old2",
                   help="show several labels as one (e.g. candidate=candidate,candidate-final)")
    p.add_argument("--principles", nargs="?", const="default",
                   help="add the per-principle table; optional JSON file {principle: [ids]}")
    p.add_argument("--scenarios", default=str(SCENARIOS))
    p.add_argument("--out")
    p.set_defaults(fn=cmd_report)
    rc = sub.add_parser("recheck", help="re-evaluate result files against the current "
                                        "scenario file from their .facts sidecar")
    rc.add_argument("results", nargs="+")
    rc.add_argument("--scenarios", nargs="*", default=[str(SCENARIOS)])
    rc.set_defaults(fn=cmd_recheck)
    ls = sub.add_parser("list", help="print the scenarios and their checks (markdown)")
    ls.add_argument("--scenarios", default=str(SCENARIOS))
    ls.add_argument("--filter", nargs="*")
    ls.set_defaults(fn=cmd_list)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
