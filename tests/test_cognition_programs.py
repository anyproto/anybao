"""programs/extraction@v1 + linkgen@v1 — the ADR-007 background
cognition sweeps, tested host-side by exec-ing the guest sources with
fake any@v1 / llm@v1 / memory@v1 / recall@v1 modules injected through
the `use` seam.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from kernelenv import kernel_globals, load_kernel

PROGRAMS_DIR = Path(__file__).resolve().parents[1] / "repos" / "_agent" / "programs"


def run_main(src_name, fake, args):
    g = {"use": fake.use, **kernel_globals()}
    exec(compile((PROGRAMS_DIR / src_name).read_text(), src_name, "exec"), g)
    return g["main"](args)


_K = kernel_globals()
_MODULES = load_kernel().use   # the real programs, for their pure functions


def at(seconds):
    """A server instant for a fixture stamp (ADR-019)."""
    return _K["instant"](seconds)


def _cmp(v):
    s = _K["ts_s"](v) if isinstance(v, dict) else None
    return s if s is not None else v


def _matches(rec, flt):
    for k, cond in flt.items():
        v = rec.get(k)
        if isinstance(cond, dict):
            if "$gt" in cond and not (v is not None and _cmp(v) > _cmp(cond["$gt"])):
                return False
        elif v != cond:
            return False
    return True


class FakeGuest:
    """One object answering the whole module surface the sweeps use."""

    def __init__(self, *, turns=(), items=(), hits=(), llm_texts=(),
                 state=(), dedup_result=None):
        self.datasets = {"agent_turns": list(turns),
                         "agent_memory_items": list(items),
                         "agent_job_state": list(state)}
        self.hits = list(hits)
        self.llm_texts = list(llm_texts)
        self.llm_calls = []
        self.saves = []
        self.evolves = []
        self.state_writes = []
        self.dedup_result = dedup_result or {"itemId": "new", "action": "create"}

    # --- ADR-017: deterministic resolvers ---
    def get_brain(self):   # no space: memory has one home (ADR-017 §0)
        return {"objectId": "brain1"}

    def chat_log(self, space, chat_id):
        return {"objectId": chat_id}   # fake hosts both on one object

    # --- any@v1 client ---
    def query(self, space, object_id, dataset, filter=None, sort=None, limit=None):
        rows = [r for r in self.datasets[dataset] if _matches(r, filter or {})]
        for key in reversed(sort or []):
            rows = sorted(rows, key=lambda r: _cmp(r[key.lstrip("-")]),
                          reverse=key.startswith("-"))
        return rows[:limit] if limit else rows

    def upsert_record(self, space, object_id, dataset, record_id, value):
        self.state_writes.append({"space": space, "object_id": object_id,
                                  "dataset": dataset, "record_id": record_id,
                                  "value": value})
        return {"versionId": "v"}

    def search(self, space, query, scopes=None, limit=None, mode=None):
        return {"hits": self.hits, "mode": "hybrid"}

    # --- llm@v1 ---
    def chat(self, messages, system="", tier="codegen", tools=None):
        self.llm_calls.append({"messages": messages, "system": system,
                               "tier": tier, "tools": tools})
        return {"parts": [{"type": "text", "text": self.llm_texts.pop(0)}],
                "stop": "done", "usage": {"in": 1, "out": 1}}

    # --- memory@v1 ---
    def save_with_dedup(self, candidate, recall=None):
        self.saves.append(candidate)
        return self.dedup_result

    def evolve(self, item_id, **fields):
        self.evolves.append({"item_id": item_id, **fields})
        return {"itemId": item_id}

    def use(self, spec):
        if spec == "any@v1":
            return self   # flat module surface (ADR-010 §8)
        if spec == "llm@v1":
            return SimpleNamespace(chat=self.chat, json_values=_MODULES("llm@v1").json_values)
        if spec == "schemas@v1":
            return _MODULES(spec)
        if spec == "memory@v1":
            return SimpleNamespace(memory=lambda client: self)
        if spec == "recall@v1":
            return SimpleNamespace(recall=lambda client, space, **kw: self)
        raise AssertionError(f"unexpected module {spec}")


def turn(seq):
    return {"seq": seq, "userText": f"u{seq}", "replies": [f"r{seq}"],
            "createdAt": at(1000 + seq)}


# --- extraction ---------------------------------------------------------------

EXT_ARGS = {"space": "s1", "chatId": "chat1", "brainId": "brain1"}


def test_extraction_enforces_shapes_confidence_cap_and_provenance():
    raw = [
        {"category": "preference", "context": "prefers dark roast",
         "confidence": 9, "fromSeq": 2},
        {"category": "episode", "context": "we chatted about coffee"},   # shape ✗
        {"category": "lesson", "context": "   "},                        # empty ✗
        {"category": "decision", "context": "picked sqlite, simpler",
         "body": "over postgres", "confidence": 4, "fromSeq": 3},
    ]
    fake = FakeGuest(turns=[turn(1), turn(2), turn(3)],
                     llm_texts=[json.dumps(raw)])
    out = run_main("extraction@v1.py", fake, EXT_ARGS)
    assert out == {"scanned": 3, "saved": 2, "deduplicated": 0,
                   "skipped": 2, "errors": 0, "rejected": 0}
    first, second = fake.saves
    assert first["confidence"] == 6                       # capped ≤ 6
    assert first["provenance"] == {"fromSeq": 2}          # provenance kept
    assert first["source"] == "extraction"
    assert second["confidence"] == 4 and second["body"] == "over postgres"
    # cursor advanced to the last scanned turn
    assert fake.state_writes[-1]["value"] == {"lastSeq": 3}
    assert fake.state_writes[-1]["record_id"] == "extraction"


def test_extraction_resumes_from_cursor_and_counts_dedup():
    fake = FakeGuest(
        turns=[turn(1), turn(2), turn(3)],
        state=[{"id": "extraction", "lastSeq": 2}],
        llm_texts=[json.dumps([{"category": "fact", "context": "x", "fromSeq": 3}])],
        dedup_result={"deduplicated": True, "mergedInto": "m1", "action": "merge"})
    out = run_main("extraction@v1.py", fake, EXT_ARGS)
    assert out["scanned"] == 1 and out["deduplicated"] == 1 and out["saved"] == 0
    # only turn 3 reached the extractor prompt
    assert "u3" in fake.llm_calls[0]["messages"][0]["parts"][0]["text"]
    assert "u2" not in fake.llm_calls[0]["messages"][0]["parts"][0]["text"]


def test_extraction_empty_scan_is_free():
    fake = FakeGuest(turns=[turn(1)], state=[{"id": "extraction", "lastSeq": 1}])
    out = run_main("extraction@v1.py", fake, EXT_ARGS)
    assert out["scanned"] == 0 and fake.llm_calls == [] and fake.state_writes == []


GOOD_A = '{"category": "fact", "context": "a", "confidence": "high", "fromSeq": null}'
GOOD_B = '{"category": "lesson", "context": "b", "fromSeq": 2}'


def test_extraction_keeps_the_good_items_of_a_partly_broken_reply():
    reply = f'{GOOD_A}\n{{"category": "fact", "context": "trunc\n{GOOD_B}'
    fake = FakeGuest(turns=[turn(1), turn(2)], llm_texts=[reply])
    out = run_main("extraction@v1.py", fake, EXT_ARGS)
    assert out == {"scanned": 2, "saved": 2, "deduplicated": 0, "skipped": 0,
                   "errors": 0, "rejected": 1}
    assert [s["context"] for s in fake.saves] == ["a", "b"]
    assert fake.saves[0]["confidence"] == 6               # "high" is no number: the cap
    assert fake.saves[0]["provenance"] == {"fromSeq": 2}
    assert fake.state_writes[-1]["value"] == {"lastSeq": 2}


def test_extraction_finds_the_items_inside_a_wrapper():
    fake = FakeGuest(turns=[turn(1)], llm_texts=[f'{{"candidates": [{GOOD_A}, {GOOD_B}]}}'])
    assert run_main("extraction@v1.py", fake, EXT_ARGS)["saved"] == 2


def test_extraction_prompt_lists_the_categories_the_filter_accepts():
    """"category preference | decision" made the model answer the category
    "category preference", and the filter dropped it.
    """
    fake = FakeGuest(turns=[turn(1)], llm_texts=["NONE"])
    run_main("extraction@v1.py", fake, EXT_ARGS)
    system = fake.llm_calls[0]["system"]
    assert '"preference", "decision", "lesson", "fact".' in system
    assert "category preference" not in system


def test_extraction_none_advances_the_cursor():
    fake = FakeGuest(turns=[turn(1)], llm_texts=["NONE"])
    assert run_main("extraction@v1.py", fake, EXT_ARGS)["saved"] == 0
    assert fake.state_writes[-1]["value"] == {"lastSeq": 1}


def test_extraction_nothing_usable_keeps_the_cursor():
    fake = FakeGuest(turns=[turn(1)], llm_texts=['{"category": "fact", "context": "tr'])
    with pytest.raises(ValueError, match="no usable item"):
        run_main("extraction@v1.py", fake, EXT_ARGS)
    assert fake.state_writes == [] and fake.saves == []


# --- linkgen -------------------------------------------------------------------

LG_ARGS = {"space": "s1", "brainId": "brain1"}


def item(iid, ts, edges=None):
    return {"id": iid, "category": "fact", "context": f"ctx {iid}",
            "createdAt": at(ts), "edges": edges or []}


def test_linkgen_writes_only_curated_vocabulary_to_real_neighbors():
    proposals = [
        {"to": "n1", "type": "relates_to"},     # ok
        {"to": "n1", "type": "invented_type"},  # vocabulary ✗
        {"to": "n1", "type": "supersedes"},     # the dedup judge's edge ✗
        {"to": "ghost", "type": "caused_by"},   # not a neighbor ✗
        {"to": "m2", "type": "caused_by"},      # a target, not a key ✗
        {"to": "n1", "type": "relates_to"},     # duplicate ✗
    ]
    fake = FakeGuest(
        items=[item("m1", 100)],
        hits=[{"recordId": "m2", "scope": "agent", "data": "other\nfact"},
              {"recordId": "m1", "scope": "agent"}],     # self-hit dropped
        llm_texts=[json.dumps(proposals)])
    out = run_main("linkgen@v1.py", fake, LG_ARGS)
    assert out == {"swept": 1, "linked": 1, "errors": 0, "rejected": 0}
    assert fake.evolves == [{"item_id": "m1",
                             "edges": [{"to": "m2", "type": "relates_to"}]}]
    prompt = fake.llm_calls[0]["messages"][0]["parts"][0]["text"]
    # self was not offered as a neighbor
    assert "id=m1" not in prompt
    # the judge reads the neighbor's text, not only its id
    assert "- id=n1 [agent] other fact" in prompt
    assert fake.state_writes[-1]["value"] == {"lastCreatedAt": at(100)}


def test_linkgen_links_an_object_hit_to_the_object_not_its_record():
    page = "any://o/s1/bafyobj"
    fake = FakeGuest(
        items=[item("m1", 100)],
        hits=[
            # two records of ONE object: its name property and a body block
            {"recordId": "name", "scope": "basic", "uri": page,
             "title": "Trip plan", "data": "Trip plan"},
            {"recordId": "win_abc:2", "scope": "basic", "uri": page,
             "title": "Trip plan", "data": "day two: the\nmuseum"},
            {"recordId": "00000042", "scope": "history", "data": "we planned it"},
            {"recordId": "blk9", "scope": "basic", "data": "no object link"},
        ],
        llm_texts=[json.dumps([{"to": "n1", "type": "relates_to"},
                               {"to": "n2", "type": "discussed_in"},
                               {"to": "name", "type": "relates_to"}])])   # a record id ✗
    out = run_main("linkgen@v1.py", fake, LG_ARGS)
    assert out == {"swept": 1, "linked": 1, "errors": 0, "rejected": 0}
    prompt = fake.llm_calls[0]["messages"][0]["parts"][0]["text"]
    # one neighbor per object, titled; the hit with no object is not offered
    assert prompt.count("[basic]") == 1
    assert "- id=n1 [basic] Trip plan: Trip plan" in prompt
    assert "- id=n2 [history] we planned it" in prompt
    assert fake.evolves[0]["edges"] == [{"to": page, "type": "relates_to"},
                                        {"to": "00000042", "type": "discussed_in"}]


def test_linkgen_appends_to_existing_edges_and_respects_cursor():
    fake = FakeGuest(
        items=[item("m1", 50), item("m2", 150,
                                    edges=[{"to": "m9", "type": "part_of"}])],
        state=[{"id": "linkgen", "lastCreatedAt": 100}],
        hits=[{"recordId": "m7", "scope": "agent", "data": "s"}],
        llm_texts=[json.dumps([{"to": "n1", "type": "discussed_in"}])])
    out = run_main("linkgen@v1.py", fake, LG_ARGS)
    assert out["swept"] == 1     # m1 is behind the cursor
    assert fake.evolves[0]["edges"] == [{"to": "m9", "type": "part_of"},
                                        {"to": "m7", "type": "discussed_in"}]


def test_linkgen_no_neighbors_no_llm_call():
    fake = FakeGuest(items=[item("m1", 100)],
                     hits=[{"recordId": "m1", "scope": "agent"}])  # only self
    out = run_main("linkgen@v1.py", fake, LG_ARGS)
    assert out == {"swept": 1, "linked": 0, "errors": 0, "rejected": 0}
    assert fake.llm_calls == []


def test_llm_parse_failure_counts_error_and_sweep_continues():
    fake = FakeGuest(
        items=[item("m1", 100), item("m2", 110)],
        hits=[{"recordId": "m7", "scope": "agent", "data": "s"}],
        llm_texts=["no json here", json.dumps([{"to": "n1", "type": "part_of"}])])
    out = run_main("linkgen@v1.py", fake, LG_ARGS)
    assert out == {"swept": 2, "linked": 1, "errors": 1, "rejected": 0}
