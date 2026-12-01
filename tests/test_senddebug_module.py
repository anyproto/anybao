"""programs/sendDebug@v1 — the per-run debug package (ADR-023 §7,
Off-box, one run) under the real guest kernel. Pinned: the zip is built
from the trace views only, a spilled body is re-hydrated through
`trace.effect_get`, the file lands on the named chat and one message
links it, and config `debug.send: false` refuses before any read."""

import base64
import io
import json
import zipfile

import pytest
from kernelenv import load_kernel

RUN = "run_aaaa"


def _docs(run=RUN, n=3, spill_at=None):
    docs = [{"id": f"{run}:000000", "runId": run, "seq": 0, "kind": "header",
             "program": "agent:toolcaller@v1"}]
    for i in range(1, n + 1):
        d = {"id": f"{run}:{i:06}", "runId": run, "seq": i, "kind": "effect",
             "effect": "http.post", "meta": {"class": "mutate"},
             "input": {"n": i}, "output": {"ok": True}}
        if i == spill_at:
            d["input"] = {"__blob": "sha256:big", "bytes": 100_000}
        docs.append(d)
    return docs


class World:
    def __init__(self, docs=None, config=None, answering=False):
        self.docs = docs if docs is not None else _docs()
        self.config = config or {}
        self.answering = answering
        self.effects, self.files, self.posts, self.zips = [], [], [], []

    # the any@v1 fake (kernelenv dispatches test.any here)
    def attach_file(self, space, object_id, name, data, mime=None):
        self.files.append((space, object_id, name, data))
        return {"fileId": "F1", "uri": f"any://f/{space}/F1"}

    def chat_send(self, space, chat_id, body):
        if self.answering:
            raise ValueError("that is the chat you are answering in: your reply lands there")
        self.posts.append((space, chat_id, body))
        return {"recordIds": ["m1"]}

    def effect(self, name, p):
        self.effects.append(name)
        if name == "config.get":
            if p["key"] not in self.config:
                raise type("ConfigError", (Exception,), {})(f"no config value for {p['key']!r}")
            return {"value": self.config[p["key"]]}
        if name == "trace.runs":
            return {"runs": [{"id": RUN, "program": "agent:toolcaller@v1"}]}
        if name == "trace.query":
            match, _, limit = p["pipeline"]
            m = match["$match"]
            after = (m.get("id") or {}).get("$gt", "")
            rows = [d for d in self.docs if d["runId"] == m["runId"] and d["id"] > after]
            return {"records": rows[:limit["$limit"]]}
        if name == "trace.effect_get":
            return {"seq": p["seq"], "kind": "effect", "effect": "http.post",
                    "meta": {"class": "mutate"}, "input": {"resolved": "x" * 10},
                    "output": {"ok": True}}
        if name == "trace.stats":
            return {"run": {"id": p["run"], "program": "agent:toolcaller@v1",
                            "status": "ok", "model": "m", "durationMs": 5}}
        if name == "time.now":
            return {"epoch": 1000.0}
        if name == "blob.put":
            self.zips.append(base64.b64decode(p["data"]))
            return {"__blob": "sha256:zip", "bytes": len(p.get("data") or ""),
                    "mime": p.get("mime")}
        raise AssertionError(f"unexpected effect {name}: {p}")


def _load(w):
    app = load_kernel(effect=lambda name, p: w.effect(name, p), any_client=w)
    return app, app.use("sendDebug@v1")


def _zip(w):
    return zipfile.ZipFile(io.BytesIO(w.zips[-1]))


def test_off_refuses_before_any_read():
    w = World(config={"debug.send": False})
    _, dbg = _load(w)
    with pytest.raises(Exception, match="turned off"):
        dbg.send("sp1", "chat1")
    assert w.effects == ["config.get"] and not w.files and not w.posts


def test_unreadable_config_refuses():
    w = World()
    boom = type("ConfigError", (Exception,), {})("config store unreachable")

    def effect(name, p):
        raise boom
    w.effect = effect
    _, dbg = _load(w)
    with pytest.raises(Exception, match="unreachable"):
        dbg.send("sp1", "chat1")
    assert not w.files


def test_no_chat_named_is_refused():
    w = World()
    _, dbg = _load(w)
    with pytest.raises(ValueError, match="ask the user"):
        dbg.send("sp1", None)


def test_package_and_message():
    w = World()
    _, dbg = _load(w)
    out = dbg.send("sp1", "chat1", note="reply was wrong")
    assert out["sent"] is True and out["file"] == "any://f/sp1/F1"
    assert out["recordIds"] == ["m1"]
    assert out["name"] == f"{RUN}_trace.zip"
    z = _zip(w)
    assert set(z.namelist()) == {f"{RUN}/records.jsonl", f"{RUN}/summary.json",
                                 f"{RUN}/TIMELINE.md", "manifest.json"}
    recs = [json.loads(line) for line in z.read(f"{RUN}/records.jsonl").splitlines()]
    assert [r["seq"] for r in recs] == [0, 1, 2, 3]
    assert all("runId" not in r and "id" not in r for r in recs)
    assert json.loads(z.read("manifest.json"))["note"] == "reply was wrong"
    assert b"*http.post" in z.read(f"{RUN}/TIMELINE.md")
    # the file is on the chat object; ONE message links it
    assert [(f[0], f[1], f[2]) for f in w.files] == [("sp1", "chat1", f"{RUN}_trace.zip")]
    (space, chat, body), = w.posts
    assert (space, chat) == ("sp1", "chat1")
    assert body["attachments"] == {"a0": {"type": "link", "link": "any://f/sp1/F1"}}
    assert "reply was wrong" in body["text"] and RUN in body["text"]
    assert body["agent"] == {"name": "bao", "done": True}


def test_default_run_is_the_last_finished_conversation():
    w = World()
    _, dbg = _load(w)
    dbg.send("sp1", "chat1")
    assert "trace.runs" in w.effects
    w2 = World()
    _, dbg2 = _load(w2)
    dbg2.send("sp1", "chat1", run=RUN)
    assert "trace.runs" not in w2.effects


def test_pages_cover_a_long_run():
    w = World(docs=_docs(n=450))
    _, dbg = _load(w)
    out = dbg.send("sp1", "chat1", run=RUN)
    assert out["runs"][0]["records"] == 451
    assert w.effects.count("trace.query") == 3


def test_spilled_body_is_rehydrated():
    w = World(docs=_docs(spill_at=2))
    _, dbg = _load(w)
    out = dbg.send("sp1", "chat1", run=RUN)
    assert w.effects.count("trace.effect_get") == 1
    recs = [json.loads(line) for line in _zip(w).read(f"{RUN}/records.jsonl").splitlines()]
    assert recs[2]["input"] == {"resolved": "x" * 10}
    assert out["runs"][0]["unresolvedSpills"] == 0


def test_unknown_run_and_bad_run_arg():
    w = World(docs=[])
    _, dbg = _load(w)
    with pytest.raises(ValueError, match="unknown or expired"):
        dbg.send("sp1", "chat1", run="run_nope")
    with pytest.raises(ValueError, match="run id"):
        dbg.send("sp1", "chat1", run="nope")
    assert not w.files and not w.posts


def test_answering_chat_gets_the_file_and_a_link_for_the_reply():
    w = World(answering=True)
    _, dbg = _load(w)
    out = dbg.send("sp1", "chat1", run=RUN)
    assert out["sent"] is False and "any://f/sp1/F1" in out["next"]
    assert len(w.files) == 1 and not w.posts


def test_main_is_the_ui_entry():
    w = World()
    _, dbg = _load(w)
    out = dbg.main({"space": "sp1", "chatId": "chat1", "run": RUN})
    assert out["sent"] is True and len(w.posts) == 1
