"""programs/applet@v1 (ADR-008 §6). The runtime-script guard is pure:
tested by exec-ing the guest source with the `use`/`span` globals
stubbed. The object surface runs under the real kernel with the real
any@v1; only the any server behind `http.*` is faked.
"""

import json
from pathlib import Path

import pytest
from kernelenv import load_kernel

SRC = (Path(__file__).resolve().parents[1]
       / "repos" / "_agent" / "programs" / "applet@v1" / "program.py").read_text()

CANONICAL = ('<script src="./react.js"></script>\n'
             '<script src="./react-dom.js"></script>\n'
             '<script src="./useAnytypeState.js"></script>\n'
             '<script src="./any.js"></script>\n')


def guard(html, fn="_guard"):
    g = {"use": lambda spec: None,
         "span": lambda *a, **k: (lambda fn: fn)}
    exec(compile(SRC, "applet@v1/program.py", "exec"), g)
    return g[fn](html)


def test_missing_tags_are_prepended_in_load_order():
    src = '<div id="app"></div><script>render();</script>'
    out, warnings = guard(src)
    assert out == CANONICAL + src
    assert warnings is None      # the source the help prescribes


def test_wrong_order_is_healed():
    # the standup-picker failure: react-dom loads before react
    src = ('<script src="./any.js"></script>\n'
           '<script src="./react-dom.js"></script>\n'
           '<div id="app"></div>\n'
           '<script src="./react.js"></script>\n'
           '<script src="./useAnytypeState.js"></script>\n'
           '<script>render();</script>')
    out, warnings = guard(src)
    assert out == CANONICAL + '<div id="app"></div>\n<script>render();</script>'
    assert warnings == ["moved runtime script tag(s) to canonical load "
                        "order: react.js, react-dom.js, useAnytypeState.js, any.js. "
                        "Leave them out of the source: they are preloaded"]


def test_leading_tags_in_order_gain_the_absent_one_silently():
    # a source stored before a runtime script joined the list
    src = CANONICAL.replace('<script src="./any.js"></script>\n', "") + "<p/>"
    assert guard(src) == (CANONICAL + "<p/>", None)


def test_canonical_source_is_untouched():
    src = CANONICAL + '<div id="app"></div>'
    out, warnings = guard(src)
    assert out == src and warnings is None


def test_guard_is_idempotent():
    once, _ = guard('<script src="./react-dom.js"></script><div></div>')
    twice, warnings = guard(once)
    assert twice == once and warnings is None


def test_only_the_four_owned_tags_are_touched():
    src = ('<script src="https://cdn.example/lib.js"></script>\n'
           '<script src="./react.js"></script>\n'
           '<script>inline();</script>')
    out, warnings = guard(src)
    assert out == (CANONICAL
                   + '<script src="https://cdn.example/lib.js"></script>\n'
                   + '<script>inline();</script>')
    assert warnings == [
        "moved runtime script tag(s) to canonical load order: react.js. "
        "Leave them out of the source: they are preloaded"]


def test_attributed_tags_are_stripped_too():
    src = ('<script defer src="./react.js" crossorigin></script>\n'
           '<script src="./react-dom.js"></script>\n'
           '<script src="./useAnytypeState.js"></script>\n'
           '<div></div>')
    out, warnings = guard(src)
    assert out == CANONICAL + "<div></div>"
    assert warnings is not None


def test_strip_keeps_the_regex_edges():
    # each runtime tag leaves with its indentation, trailing blanks and newline;
    # a tag whose src sits after its `>`, or one with a body, is left alone
    src = ('  \t<script src=\'./react.js"></script>  \n'
           '<script src="./react-dom.js">\n  </script>'
           '<script>x</script> src="./useAnytypeState.js"\n'
           '<script src="./useAnytypeState.js">go()</script>')
    out, _ = guard(src)
    assert out == (CANONICAL
                   + '<script>x</script> src="./useAnytypeState.js"\n'
                   + '<script src="./useAnytypeState.js">go()</script>')


def test_hostile_source_is_guarded_in_linear_time():
    # each shape drove `[ \t]*<script[^>]*src=` quadratic: minutes at the
    # server's body cap, inside a guest whose wall deadline then kills the edit
    import time
    for src in (" " * 100_000, "<script " * 12_500, "<script " * 12_500 + ">",
                '<script src="./react.js">' + " " * 100_000):
        start = time.perf_counter()
        guard(src)
        assert time.perf_counter() - start < 0.2
    for src in ("new " * 25_000, "new" + " " * 100_000, "window." * 14_000,
                "h(" + " " * 100_000, "<form" * 20_000, "onsubmit" + " " * 100_000):
        start = time.perf_counter()
        guard(src, "_blocked")
        assert time.perf_counter() - start < 0.2


# --- the object surface --------------------------------------------------------

SID = "bafyreibij6sy5ruc5qobzx3bbfznrsttptcd6rtxwb3i4sqebx3juopor4.28llrna4aa8p0"
DESC = "Counts down from a time the user picks; one screen; the time is in its state."
DESC2 = "Counts down and up; two screens, Timer and Stopwatch; both keep their state."
GLYPH = {"glyph": "timer"}
CATALOG = {"usecases": [
    {"id": "wiki", "name": "Wiki", "description": "Pages", "guide": "# Wiki",
     "bundles": [{"id": "system:wiki/v1", "miniapp": {}}]}]}


class Server:
    """The any routes the two programs use, over dicts."""

    def __init__(self):
        self.types, self.datasets, self.objects, self.records = {}, {}, {}, {}
        self.type_names = {}
        self.declared = []   # the dataset keys of every part that was posted
        self.reads = []      # the projection of every record read (None = whole)
        self.fail = None     # a path suffix the server refuses
        self.n = 0

    def new_id(self):
        self.n += 1
        return "bafyrei" + f"{self.n:02d}".translate(str.maketrans("0189", "abcd")) * 26

    def add(self, name, record=None, xkey="applet", **anyg):
        """An object as another writer left it."""
        if xkey == "applet" and not self.types:
            self.declare()
        oid = self.new_id()
        tid = next((t for t, x in self.types.items() if x == xkey), xkey)
        self.objects[oid] = {"id": oid, "any": {"name": name, "type": tid,
                                                "collections": [], **anyg}}
        if record is not None:
            self.records[oid] = {"id": "main", **record}
        return oid

    def declare(self):
        tid = self.new_id()
        self.types[tid] = "applet"
        self.datasets[tid] = [{"id": "d1", "key": "applet", "collection": f"{tid}_applet",
                               "fields": []}]

    def __call__(self, name, payload):
        if name == "runtime.get":
            if payload["key"] == "any.base_url":
                return {"value": "http://any"}
            raise KeyError(payload["key"])
        assert name.startswith("http."), name
        path = payload["url"].removeprefix("http://any").partition("?")[0]
        if self.fail and path.endswith(self.fail):
            return {"status": 500, "headers": {}, "body": "{}"}
        out = self.route(name[5:], path, payload.get("json") or {})
        return {"status": 200, "headers": {}, "body": json.dumps(out)}

    def route(self, verb, path, body):
        if path == "/v1/catalog":
            return CATALOG
        if path == f"/v1/spaces/{SID}":
            return {"id": SID, "name": "Garden"}
        seg = path.removeprefix(f"/v1/spaces/{SID}/").split("/")
        match (verb, *seg):
            case ("get", "types"):
                return {"types": [{"id": t, "xKey": x, "name": x} for t, x in self.types.items()]}
            case ("post", "types"):
                tid = self.new_id()
                self.types[tid] = body["xKey"]
                self.type_names[tid] = body["name"]
                self.datasets[tid] = []
                return {"typeId": tid}
            case ("get", "types", tid, "datasets"):
                return {"datasets": self.datasets.get(tid, [])}
            case ("post", "types", tid, "parts"):
                self.declared += [d["key"] for d in body["datasets"]]
                self.datasets[tid] += [{**d, "id": "d1", "collection": f"{tid}_{d['key']}"}
                                       for d in body["datasets"]]
                return {}
            case ("post", "types", tid, "datasets", did, "fields"):
                next(d for d in self.datasets[tid] if d["id"] == did)["fields"].append(body)
                return {}
            case ("get", "types" | "collections", _, "properties"):
                return {"properties": []}
            case ("get", "collections"):
                return {"collections": [{"id": x, "xKey": x, "hidden": True, "builtIn": True}
                                        for x in ("miniapp", "bin")]}
            case ("get", "bundles"):
                return {"bundles": []}
            case ("post", "objects"):
                oid = self.new_id()
                self.objects[oid] = {"id": oid, "any": {
                    "type": body["type"], "collections": body.get("collections", []),
                    **body["initialProperties"]["any"]}}
                return {"objectId": oid}
            case ("post", "objects", "query"):
                return {"records": self.query(body)}
            case ("post", "query"):
                proj = body.get("projection")
                self.reads.append(proj)
                rec = self.records.get(body["objectId"])
                if rec and proj:
                    rec = {k: v for k, v in rec.items() if k == "id" or proj.get(k) == 1}
                return {"records": [rec] if rec else []}
            case ("post", "modify"):
                rec = self.records.setdefault(body["objectId"], {"id": "main"})
                for op in body["records"][0]["ops"]:
                    if op["type"] == "$unset":
                        rec.pop(op["path"], None)
                        continue
                    # every declared field is a string; the server refuses a null
                    assert isinstance(op["value"], str), op
                    rec[op["path"]] = op["value"]
                return {}
            case ("post", "properties", oid, "set", group):
                self.objects[oid].setdefault(group, {}).update(body["patch"])
                return {}
            case ("post", "properties", oid, "collections", cid):
                self.objects[oid]["any"]["collections"].append(cid)
                return {}
        raise AssertionError((verb, path, body))

    def query(self, body):
        f = body.get("filter") or {}
        rows = list(self.objects.values())
        if "id" in f:
            return [r for r in rows if r["id"] == f["id"]]
        if "any.type" in f:
            return [r for r in rows if r["any"]["type"] == f["any.type"]]
        assert f == {"$and": [{"any.collections": "miniapp"},
                              {"any.collections": {"$nin": ["bin"]}}]}, f
        return sorted((r for r in rows if "miniapp" in r["any"]["collections"]
                       and "bin" not in r["any"]["collections"]),
                      key=lambda r: r.get("miniapp", {}).get("pos") or "")


@pytest.fixture
def world():
    srv = Server()
    app = load_kernel(effect=srv)
    return srv, app.use("applet@v1"), app.use("any@v1")


def make(ma, name="timer", source="<div>v1</div>", **kw):
    out = ma.create(SID, name, source, **{"description": DESC, "icon": GLYPH, **kw})
    assert out["ok"], out
    return out["id"]


def test_create_stores_title_description_icon_and_slug(world):
    srv, ma, _ = world
    oid = make(ma, title="Kitchen timer", state={"n": 1})
    anyg = srv.objects[oid]["any"]
    assert (anyg["name"], anyg["description"]) == ("Kitchen timer", DESC)
    assert json.loads(anyg["icon"].removeprefix("icon:v2:"))["assignment"] == {
        "kind": "pack", "ref": {"packId": "io.anyproto.lucide", "glyphId": "timer"}}
    assert srv.records[oid]["slug"] == "timer"
    got = ma.get(SID, "timer")
    assert {k: got[k] for k in ("id", "name", "title", "description", "descriptionStale",
                                "icon", "state")} == {
        "id": oid, "name": "timer", "title": "Kitchen timer", "description": DESC,
        "descriptionStale": False, "icon": GLYPH, "state": {"n": 1}}
    # the title is no address, and the error names the slug
    assert ma.get(SID, "Kitchen timer") is None
    assert '"timer"' in ma.edit(SID, "Kitchen timer", "v1", "v2")["error"]
    assert "already exists" in ma.create(SID, "timer", "<p/>", DESC, GLYPH)["error"]


@pytest.mark.parametrize("description", [None, "", "  ", "A timer", 7])
def test_create_refuses_a_missing_or_short_description(world, description):
    srv, ma, _ = world
    out = ma.create(SID, "timer", "<div></div>", description, GLYPH)
    assert out["ok"] is False
    for word in ("what the mini app is for", "screens", "flows", "data lives"):
        assert word in out["error"]
    assert not srv.objects


@pytest.mark.parametrize("icon", [None, "", {}, "🌱", {"glyph": ""}, {"glyph": "no spaces!"},
                                  {"glyph": "timer", "emoji": "🌱"}, {"emoji": "abc"}])
def test_create_refuses_a_missing_or_bad_icon(world, icon):
    srv, ma, _ = world
    out = ma.create(SID, "timer", "<div></div>", DESC, icon)
    assert out["ok"] is False and "icon" in out["error"]
    assert not srv.objects


@pytest.mark.parametrize("icon", [{"emoji": "🌱"}, {"picture": "any://f/s/f1"}])
def test_an_emoji_or_a_picture_is_an_icon_too(world, icon):
    _, ma, _ = world
    make(ma, icon=icon)
    assert ma.get(SID, "timer")["icon"] == icon
    assert ma.update(SID, "timer", icon=GLYPH)["ok"]
    assert ma.list(SID)[0]["icon"] == GLYPH


def test_the_icon_contract_of_plain_objects_does_not_widen(world):
    _, _, any_ = world
    with pytest.raises(ValueError, match="emoji"):
        any_.create_object(SID, {"name": "x", "icon": GLYPH})


def test_a_new_type_is_named_for_the_user_and_holds_private_data(world):
    srv, ma, _ = world
    make(ma)
    [tid] = srv.types
    assert srv.type_names[tid] == "Mini app"
    data = next(d for d in srv.datasets[tid] if d["key"] == "data")
    assert {k: v for k, v in data.items() if k not in ("id", "collection", "displayName")} == {
        "key": "data", "idRule": "user", "deleteBy": "anyone", "dynamic": True, "fields": []}
    make(ma, "second")
    assert srv.declared == ["applet", "data"]


@pytest.mark.parametrize("write", [
    lambda ma: make(ma, "new"),
    lambda ma: ma.update(SID, "old-app", source="<div>v2</div>"),
    lambda ma: ma.edit(SID, "old-app", "v1", "v2")])
def test_a_source_write_declares_data_on_a_type_that_lacks_it(world, write):
    srv, ma, _ = world
    srv.add("old-app", {"source": "<div>v1</div>"})
    # no source write: the type stays as it is
    ma.set_state(SID, "old-app", {"n": 1})
    ma.update(SID, "old-app", readme="hi")
    ma.list(SID)
    assert srv.declared == []
    write(ma)
    assert srv.declared == ["data"] and len(srv.types) == 1
    ma.update(SID, "old-app", source="<div>v3</div>")
    assert srv.declared == ["data"]


def test_layout_is_app_or_document(world):
    srv, ma, _ = world
    doc, app = make(ma, "doc"), make(ma, "app", layout="app")
    assert "layout" not in srv.records[doc] and srv.records[app]["layout"] == "app"
    srv.reads.clear()
    assert [(r["name"], r["layout"]) for r in ma.list(SID)] == [
        ("app", "app"), ("doc", "document")]
    assert all("source" not in p for p in srv.reads)
    assert ma.update(SID, "app", title="App")["ok"]         # untouched when omitted
    assert ma.get(SID, "app")["layout"] == "app"
    assert ma.update(SID, "app", layout="document")["ok"]
    assert srv.records[app]["layout"] == ""
    assert ma.get(SID, "app")["layout"] == "document"
    assert ma.update(SID, "doc", layout="app")["ok"]
    assert ma.get(SID, "doc")["layout"] == "app"


@pytest.mark.parametrize("layout", ["", "page", "App", 1, ["app"]])
def test_another_layout_is_refused(world, layout):
    srv, ma, _ = world
    out = ma.create(SID, "timer", "<div></div>", DESC, GLYPH, layout=layout)
    assert out == {"ok": False, "error": 'layout must be "app" or "document"'}
    assert not srv.objects
    oid = make(ma)
    before = json.dumps(srv.records[oid])
    assert ma.update(SID, "timer", source="<p/>", layout=layout)["ok"] is False
    assert json.dumps(srv.records[oid]) == before


@pytest.mark.parametrize("code,name", [
    ("fetch('/x')", "fetch"), ("await fetch(u)", "fetch"), ("window.fetch(u)", "fetch"),
    ("globalThis?.fetch(u)", "fetch"), ("(fetch(u))", "fetch"),
    ("var x = new XMLHttpRequest();", "XMLHttpRequest"),
    ("var X = window.XMLHttpRequest;", "XMLHttpRequest"),
    ("new WebSocket('wss://x')", "WebSocket"), ("new  EventSource(u)", "EventSource"),
    ("navigator.sendBeacon(u, d)", "sendBeacon")])
def test_a_source_that_uses_the_network_is_refused(world, code, name):
    srv, ma, _ = world
    bad = f"<div>v1</div><script>{code}</script>"
    out = ma.create(SID, "timer", bad, DESC, GLYPH)
    assert out["ok"] is False and name in out["error"] and "window.any" in out["error"]
    assert not srv.objects
    oid = make(ma)
    before = json.dumps([srv.records[oid], srv.objects[oid]])
    assert ma.update(SID, "timer", source=bad, title="T", description=DESC2)["ok"] is False
    out = ma.edit(SID, "timer", "<div>v1</div>", bad)
    assert out["ok"] is False and name in out["error"]
    assert json.dumps([srv.records[oid], srv.objects[oid]]) == before


@pytest.mark.parametrize("code", [
    "any.objects.query({type: 'task'})", "window.any.data.set('a', {n: 1})",
    "prefetch(1); refetch(); doFetch(x); $fetch(x)", "store.fetch(1)",
    "'We fetch (and prefetch) your tasks'", "'How a WebSocket differs from an EventSource'",
    "new WebSocketDiagram()", "var fetched = 1; // XMLHttpRequest is absent"])
def test_a_source_with_no_network_use_passes(world, code):
    _, ma, _ = world
    src = f"<div>v1</div><script>{code}</script>"
    make(ma, source=src)
    assert ma.update(SID, "timer", source=src + "<p/>")["ok"]
    assert ma.edit(SID, "timer", "v1", "v2")["ok"]


def test_the_network_guard_leaves_state_alone(world):
    _, ma, _ = world
    make(ma, state={"note": "x"})
    assert ma.edit(SID, "timer", '"x"', '"fetch(1)"', block="state")["ok"]


# the client's method table (any-ui `@any/miniapp-host`, protocol 1)
METHODS = ("me.get", "members.list", "properties.list", "types.list", "collections.list",
           "objects.query", "objects.subscribe", "objects.get", "objects.create", "objects.update",
           "objects.remove", "records.query", "records.modify", "data.query", "data.subscribe",
           "data.set", "data.remove", "chat.send", "open")


def test_help_of_create_carries_the_authoring_contract():
    app = load_kernel(effect=Server())
    text = app.describe(app.use("applet@v1").create)
    for method in METHODS:
        assert f"any.{method}(" in text, method
    for word in ("useAnytypeState", "no network", "<form>", "forbidden", "not_found", "unavailable",
                 "invalid_params", '"document"', '"app"', "none names a space",
                 "useAnyQuery(query)", "useAnyData(query)", "{rows, hasNext, loading, error}",
                 'get_skill("miniappStyles")', 'get_skill("miniappData")', "rate_limited",
                 "start an agent run", "never on load"):
        assert word in text, word
    # the hooks are taught before the one-off query
    assert text.index("useAnyQuery(") < text.index("any.objects.query(")
    # a cell shows a value whole up to INLINE_TOKEN_BUDGET (toolcaller@v1)
    assert (len(repr(text)) + 3) // 4 <= 1000


@pytest.mark.parametrize("code", [
    "<form>", "<form class='x'>", "<FORM\nid=a>", "<script>h('form', {}, x)</script>",
    '<script>React.createElement( "form", null)</script>',
    "<script>h(Row, {onSubmit: add})</script>", "<script>h(Row, {'onSubmit': add})</script>",
    '<div onsubmit="go()">', "<script>el.onsubmit = go</script>",
    "<script>el.addEventListener('submit', go)</script>"])
def test_a_source_with_a_form_is_refused(world, code):
    srv, ma, _ = world
    bad = f"<div>v1</div>{code}"
    out = ma.create(SID, "timer", bad, DESC, GLYPH)
    assert out["ok"] is False and "onClick" in out["error"] and "onKeyDown" in out["error"]
    assert not srv.objects
    oid = make(ma)
    before = json.dumps([srv.records[oid], srv.objects[oid]])
    assert ma.update(SID, "timer", source=bad)["ok"] is False
    assert ma.edit(SID, "timer", "<div>v1</div>", bad)["ok"] is False
    assert json.dumps([srv.records[oid], srv.objects[oid]]) == before


@pytest.mark.parametrize("code", [
    "Fill in the form, then submit", "transform(1); platform('x'); format('form')",
    "setView('form'); push('form')", "h('formula'); h('p', null, 'form')",
    "<form-field></form-field>", "const onSubmit = () => add(); h('button', {onClick: onSubmit})",
    "function onSubmit() {}", "h('button', {type: 'submit', onClick: add})"])
def test_a_source_with_no_form_passes(world, code):
    _, ma, _ = world
    make(ma, source=f"<div>v1</div>{code}")
    assert ma.edit(SID, "timer", "v1", "v2")["ok"]


def test_one_refusal_names_the_network_and_the_form(world):
    _, ma, _ = world
    error = ma.create(SID, "timer", "<form></form><script>fetch(1)</script>", DESC, GLYPH)["error"]
    assert "window.any" in error and "onClick" in error


def test_a_title_equal_to_another_slug_never_takes_its_address(world):
    srv, ma, _ = world
    a = make(ma, "notes", title="timer")
    b = make(ma, "timer", title="Timer two")
    ma._slugs.clear()      # a later run
    assert ma.get(SID, "timer")["id"] == b
    assert ma.get(SID, "notes")["id"] == a
    # a new title keeps the address
    assert ma.update(SID, "notes", title="Scratchpad")["ok"]
    assert ma.get(SID, "notes")["title"] == "Scratchpad"
    assert [(r["name"], r["title"]) for r in ma.list(SID)] == [
        ("notes", "Scratchpad"), ("timer", "Timer two")]


def test_a_lookup_reads_no_source(world):
    srv, ma, _ = world
    for n in ("a", "b", "c"):
        make(ma, n, title=f"App {n}")
    ma._slugs.clear()
    srv.reads.clear()
    assert ma.set_state(SID, "c", {"n": 1})["ok"]
    assert srv.reads and all(p and "source" not in p for p in srv.reads)
    # a slug is read once per run
    srv.reads.clear()
    assert ma.set_state(SID, "c", {"n": 2})["ok"]
    assert len(srv.reads) == 1


def test_a_listing_reads_no_source(world):
    srv, ma, any_ = world
    for n in ("a", "b", "c"):
        make(ma, n)
    ma.edit(SID, "b", "v1", "v2")
    ma.update(SID, "c", source="<div>v2</div>", description=DESC2)
    ma._slugs.clear()
    srv.reads.clear()
    assert [r["descriptionStale"] for r in ma.list(SID)] == [False, True, False]
    assert any_.describe_app(SID, "b")["descriptionStale"] is True
    assert srv.reads and all(p and "source" not in p for p in srv.reads)


def test_a_described_applet_with_no_source_digest_is_read_once_per_listing(world):
    srv, ma, any_ = world
    make(ma, "new")
    fresh = make(ma, "fresh")
    del srv.records[fresh]["sourceDigest"]
    srv.add("other", {"source": "<div>v1</div>"}, description=DESC)   # another writer
    srv.add("plain", {"source": "<div>v1</div>"})     # no description: never read
    srv.reads.clear()
    assert [(r["name"], r["descriptionStale"]) for r in ma.list(SID)] == [
        ("fresh", False), ("new", False), ("other", True), ("plain", False)]
    assert len([p for p in srv.reads if "source" in p]) == 2
    assert any_.describe_app(SID, "other")["descriptionStale"] is True
    # a description write stores the digest
    assert ma.update(SID, "other", description=DESC2)["ok"]
    srv.reads.clear()
    assert [r["descriptionStale"] for r in ma.list(SID)] == [False] * 4
    assert len([p for p in srv.reads if "source" in p]) == 1


def test_an_applet_with_no_slug_is_addressed_by_its_name(world):
    srv, ma, _ = world
    oid = srv.add("old-app", {"source": "<div>v1</div>", "readme": ""})
    assert ma.get(SID, "old-app")["id"] == oid
    row = {"id": oid, "name": "old-app", "title": "old-app", "description": "",
           "descriptionStale": False, "icon": None, "layout": "document"}
    assert ma.list(SID) == [row]
    # no description: nothing goes stale, nothing warns, nothing is backfilled
    out = ma.edit(SID, "old-app", "v1", "v2")
    assert out["ok"] and "description may be stale" not in out.get("warnings", [])
    assert "slug" not in srv.records[oid] and "descriptionFor" not in srv.records[oid]
    # a new title pins the address it had
    assert ma.update(SID, "old-app", title="New title")["ok"]
    assert ma.get(SID, "old-app")["title"] == "New title"
    assert ma.get(SID, "New title") is None


def test_a_source_write_marks_the_description_stale_and_a_description_clears_it(world):
    _, ma, _ = world
    make(ma)
    out = ma.edit(SID, "timer", "v1", "v2")
    assert out["ok"] and out["warnings"] == ["description may be stale"]
    assert ma.get(SID, "timer")["descriptionStale"] is True
    assert ma.list(SID)[0]["descriptionStale"] is True
    # a description alone is written for the current source
    assert ma.update(SID, "timer", description=DESC2) == {
        "ok": True, "id": ma.get(SID, "timer")["id"], "name": "timer",
        "link": f"any://o/{SID}/{ma.get(SID, 'timer')['id']}"}
    got = ma.get(SID, "timer")
    assert got["description"] == DESC2 and got["descriptionStale"] is False
    # update(source) warns too, and says nothing of the scripts it adds
    out = ma.update(SID, "timer", source="<div>v3</div>")
    assert out["ok"] and out["warnings"] == ["description may be stale"]
    # source and description in one call; an edit takes one too
    out = ma.update(SID, "timer", source="<div>v4</div>", description=DESC)
    assert "warnings" not in out
    assert ma.get(SID, "timer")["descriptionStale"] is False
    assert "warnings" not in ma.edit(SID, "timer", "v4", "v5", description=DESC2)
    assert ma.get(SID, "timer")["descriptionStale"] is False
    # state is not source
    assert "warnings" not in ma.update(SID, "timer", state={"n": 1})


def test_set_state_none_clears_the_state(world):
    srv, ma, _ = world
    oid = make(ma, state={"n": 1})
    assert ma.get_state(SID, "timer") == {"n": 1}
    assert ma.set_state(SID, "timer", None)["ok"]
    assert "state" not in srv.records[oid]
    assert ma.get_state(SID, "timer") is None and ma.get(SID, "timer")["state"] is None
    assert ma.set_state(SID, "timer", None)["ok"]      # already clear
    assert ma.set_state(SID, "timer", {"n": 2})["ok"]
    assert ma.get_state(SID, "timer") == {"n": 2}


def test_a_nul_in_the_source_is_not_a_change(world):
    _, ma, _ = world
    make(ma, source="<div>a\x00b</div>")
    assert ma.get(SID, "timer")["descriptionStale"] is False


def test_a_short_description_never_fails_a_source_write(world):
    _, ma, _ = world
    make(ma)
    for out in (ma.update(SID, "timer", source="<div>v2</div>", description="Timer"),
                ma.edit(SID, "timer", "v2", "v3", description="")):
        assert out["ok"]
        assert any(w.startswith("description not changed") for w in out["warnings"])
        assert "description may be stale" in out["warnings"]
    assert ma.get(SID, "timer")["description"] == DESC
    # with nothing else to write it is an error
    assert ma.update(SID, "timer", description="Timer")["ok"] is False


def test_a_failed_source_write_never_leaves_an_undescribed_source_fresh(world):
    srv, ma, _ = world
    make(ma)
    srv.fail = "/modify"
    with pytest.raises(Exception, match="500"):
        ma.update(SID, "timer", source="<div>v2</div>", description=DESC2)
    srv.fail = None
    assert "v1" in ma.get(SID, "timer")["source"]
    srv.fail = "/set/any"
    with pytest.raises(Exception, match="500"):
        ma.update(SID, "timer", source="<div>v2</div>", description=DESC2)
    srv.fail = None
    assert "v1" in ma.get(SID, "timer")["source"]


def test_create_puts_the_mini_app_in_the_sidebar(world):
    srv, ma, any_ = world
    first = srv.add("Notebook", xkey="page", collections=["miniapp"])
    srv.objects[first]["miniapp"] = {"pos": "a4"}
    hidden = srv.add("Old", xkey="page", collections=["miniapp"])
    srv.objects[hidden]["miniapp"] = {"pos": "z", "hidden": True}
    out = ma.create(SID, "timer", CANONICAL + "<p/>", DESC, GLYPH, title="Timer")
    oid = out["id"]
    assert out == {"ok": True, "id": oid, "name": "timer", "link": f"any://o/{SID}/{oid}",
                   "shown": True, "pos": "a5"}
    assert srv.objects[oid]["any"]["collections"] == ["miniapp"]
    assert srv.objects[oid]["miniapp"] == {"pos": "a5", "hidden": False}
    assert [(r["name"], r["kind"], r["hidden"]) for r in any_.list_apps(SID)] == [
        ("Notebook", "pinned", False), ("Timer", "applet", False), ("Old", "pinned", True)]


def test_create_with_sidebar_false_files_nothing(world):
    srv, ma, any_ = world
    out = ma.create(SID, "timer", CANONICAL + "<p/>", DESC, GLYPH, sidebar=False)
    assert out == {"ok": True, "id": out["id"], "name": "timer",
                   "link": f"any://o/{SID}/{out['id']}", "shown": False}
    row = srv.objects[out["id"]]
    assert row["any"]["collections"] == [] and "miniapp" not in row
    assert any_.list_apps(SID) == []


@pytest.mark.parametrize("step", ["/collections/miniapp", "/set/miniapp"])
def test_a_failed_filing_still_reports_the_mini_app_as_created(world, step):
    srv, ma, _ = world
    srv.fail = step
    out = ma.create(SID, "timer", "<p/>", DESC, GLYPH)
    assert out["ok"] is True and out["shown"] is False and "pos" not in out
    assert len(out["warnings"]) == 1
    assert out["warnings"][-1].startswith("created, but not placed in the sidebar")
    assert "show_in_sidebar(space, 'timer')" in out["warnings"][-1]
    assert srv.records[out["id"]]["slug"] == "timer"
    # the retry it names completes the entry
    srv.fail = None
    assert ma.show_in_sidebar(SID, "timer")["shown"] is True
    row = srv.objects[out["id"]]
    assert row["any"]["collections"] == ["miniapp"]
    assert row["miniapp"]["hidden"] is False and row["miniapp"]["pos"]


def test_show_in_sidebar_places_hides_and_never_unfiles(world):
    srv, ma, any_ = world
    srv.add("Notebook", xkey="page", collections=["miniapp"])
    srv.objects[next(iter(srv.objects))]["miniapp"] = {"pos": "a4"}
    hidden = srv.add("Old", xkey="page", collections=["miniapp"])
    srv.objects[hidden]["miniapp"] = {"pos": "z", "hidden": True}
    oid = make(ma, title="Timer", sidebar=False)
    assert ma.show_in_sidebar(SID, "timer") == {
        "ok": True, "id": oid, "name": "timer", "shown": True, "pos": "a5"}
    row = srv.objects[oid]
    assert row["any"]["collections"] == ["miniapp"]
    assert row["miniapp"] == {"pos": "a5", "hidden": False}      # no bundle
    assert [(r["name"], r["kind"], r["pinned"]) for r in any_.list_apps(SID)] == [
        ("Notebook", "pinned", True), ("Timer", "applet", True), ("Old", "pinned", True)]
    # the user moved it: hiding and showing keep the place and the filing
    row["miniapp"]["pos"] = "a1"
    assert ma.show_in_sidebar(SID, "timer", show=False)["shown"] is False
    assert row["miniapp"] == {"pos": "a1", "hidden": True}
    assert ma.show_in_sidebar(SID, "timer")["pos"] == "a1"
    assert row["miniapp"]["hidden"] is False and row["any"]["collections"] == ["miniapp"]
    # absent, and in the bin
    assert ma.show_in_sidebar(SID, "nope")["ok"] is False
    row["any"]["collections"].append("bin")
    assert "in the bin" in ma.show_in_sidebar(SID, "timer")["error"]


def test_describe_app_answers_for_an_applet(world):
    srv, ma, any_ = world
    oid = make(ma, title="Kitchen timer", sidebar=False)
    want = {"name": "Kitchen timer", "kind": "applet", "rootId": oid, "description": DESC,
            "guide": "", "descriptionStale": False}
    # out of the sidebar: by name (the slug), title, id or link
    for app in ("timer", "kitchen timer", oid, f"any://o/{SID}/{oid}"):
        assert any_.describe_app(SID, app) == want, app
    ma.show_in_sidebar(SID, "timer")
    ma.edit(SID, "timer", "v1", "v2")
    want["descriptionStale"] = True
    for app in (oid, "Kitchen timer", oid[7:17], "timer"):
        assert any_.describe_app(SID, app) == want, app
    assert any_.describe_app(SID, "wiki")["guide"] == "# Wiki"
    with pytest.raises(Exception, match="app.not_found"):
        any_.describe_app(SID, "nope")
