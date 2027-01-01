"""programs/any@v1 — the guest space-data client, tested host-side by
exec-ing the module source with a fake `effect` global answering
http.* (json wire replies) and config.get.
"""

import inspect
import json
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[1] / "repos" / "_agent" / "programs" / "any@v1"
       / "program.py").read_text()


def wire(replies=None, status=200, config=None):
    """Fake effect: http.* answers by longest-suffix match on the url
    path; every http call is captured as (VERB, path, json-body).
    """
    calls = []

    def fx(name, payload):
        if name in ("config.get", "runtime.get"):
            return {"value": {"agent.name": "bao", **(config or {})}[payload["key"]]}
        assert name.startswith("http."), name
        url = payload["url"].removeprefix("http://any")
        path, _, query = url.partition("?")
        fx.urls.append(url)
        calls.append((name.removeprefix("http.").upper(), path, payload.get("json")))
        reply = {}
        for suffix, r in (replies or {}).items():
            if path.endswith(suffix):
                reply = r
                break
        return {"status": status, "headers": {}, "body": json.dumps(reply)}

    fx.calls = calls
    fx.urls = []
    return fx


BLOBS = {}   # the fake blob directory behind the kernel's blob.* effects


def _kernel_effect(name, payload, now, offset_s=0):
    import base64
    import hashlib
    if name == "blob.put":
        raw = base64.b64decode(payload["data"])
        h = "sha256:" + hashlib.sha256(raw).hexdigest()
        BLOBS[h] = raw
        return {"__blob": h, "bytes": len(raw), "mime": payload["mime"]}
    if name == "blob.read":
        raw = BLOBS[payload["hash"]][payload["offset"]:payload["offset"] + payload["length"]]
        return {"data": base64.b64encode(raw).decode(), "bytes": len(raw)}
    return {"epoch": now, "offset_s": offset_s}


def load(fx, now=1_787_673_600.0, offset_s=0):
    # ts_s / instant / now / tz_offset are kernel globals (ADR-019 §1) —
    # the real implementations, loaded from the guest kernel source
    from kernelenv import load_kernel
    k = load_kernel(effect=lambda n, p: _kernel_effect(n, p, now, offset_s))
    g = {"effect": fx, "span": lambda name=None, kind=None, label=None: (lambda f: f),
         "use": None, "ts_s": k.ts_s, "instant": k.instant, "now": k.now,
         "tz_offset": k.tz_offset,
         "Blob": k.Blob, "blob": k.blob}
    exec(compile(SRC, "any@v1.py", "exec"), g)
    return g


# The behavior tests below drive the internal _Client with short fixture
# space ids; the flat module functions (the public surface, ADR-010 §8)
# validate spaceConfig shape and are covered by the flat-surface tests
# with an id-shaped space.
def client(fx, base="http://any", bao=None, nudge=False):
    # the `contextPage` nudge of the structural mutators (one extra
    # registry read, one extra result key) is off unless a test asks
    c = load(fx)["_Client"](base, bao)
    c._quiet_defs = 0 if nudge else 1
    return c


# id-shaped (dotted, long, no spaces) — passes the module _sid guard
SID = "bafytestspace0000000000000000.tsuffix"


# --- construction / transport --------------------------------------------------

def test_base_url_comes_from_config():
    fx = wire(config={"any.base_url": "http://any/"})
    g = load(fx)
    g["list_types"](SID)              # no explicit url — _c() reads config
    assert fx.calls == [("GET", f"/v1/spaces/{SID}/types", None)]  # trailing / stripped
    # hidden types (the built-ins, the harness's) always list (ADR-027 §2)
    assert fx.urls == [f"/v1/spaces/{SID}/types?includeHidden=true"]


def test_error_envelope_maps_to_anyerror():
    fx = wire(status=404, replies={
        "": {"error": {"code": "space.not_found", "message": "no"}}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as ei:
        g["_Client"]("http://any").query("s", "o", "d")
    assert ei.value.status == 404 and ei.value.code == "space.not_found"
    assert ei.value.message == "no"
    assert "hint" not in str(ei.value)          # no hint for unlisted codes


def test_known_codes_carry_recovery_hint_verbatim_message():
    server_msg = 'unknown field "tokensIn"; accepted fields: seq, llm'
    fx = wire(status=400, replies={
        "": {"error": {"code": "request.unknown_field",
                       "message": server_msg}}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as ei:
        g["_Client"]("http://any").query("s", "o", "d")
    text = str(ei.value)
    assert server_msg in text                   # server message verbatim
    assert "(hint:" in text and "strict body" in text


def test_error_details_reason_reaches_the_agent():
    # The server names the rule a write broke in details.reason. The
    # model reads str(e); without the reason it guessed for minutes.
    reason = 'member "A82Z" must be an "any://u/<identity>" URI'
    fx = wire(status=400, replies={
        "": {"error": {"code": "property.format_violation",
                       "message": "value does not fit the property's descriptor",
                       "details": {"format": "member", "propId": "p1",
                                   "reason": reason}}}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as ei:
        g["_Client"]("http://any").query("s", "o", "d")
    text = str(ei.value)
    assert "value does not fit the property's descriptor" in text
    assert reason in text
    assert ei.value.details["format"] == "member"


def test_error_details_without_reason_are_compact_and_bounded():
    fx = wire(status=400, replies={
        "": {"error": {"code": "x.y", "message": "m",
                       "details": {"big": "z" * 5000}}}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as ei:
        g["_Client"]("http://any").query("s", "o", "d")
    assert len(str(ei.value)) < 450
    # no details, no suffix
    fx = wire(status=404, replies={"": {"error": {"code": "a.b", "message": "no"}}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as ei:
        g["_Client"]("http://any").query("s", "o", "d")
    assert str(ei.value) == "404 a.b: no"


def test_nul_sanitized_on_write():
    fx = wire()
    client(fx).modify("s1", {"body": "before\x00after", "nested": {"x": ["a\x00b"]}})
    _, _, sent = fx.calls[0]
    assert "\x00" not in sent["body"]
    assert "\x00" not in sent["nested"]["x"][0]


def test_sanitize_leaves_clean_strings_identical():
    obj = {"a": "clean", "b": [1, 2]}
    assert load(wire())["_sanitize_nuls"](obj) == obj


# --- queries -------------------------------------------------------------------

def test_query_wire_shape_and_unwrap():
    # a canonical module collection passes through, no resolution
    fx = wire(replies={"/query": {"records": [{"id": "1"}]}})
    assert client(fx).query("s", "o", "chat_messages") == [{"id": "1"}]
    assert fx.calls == [("POST", "/v1/spaces/s/query",
                         {"objectId": "o", "dataset": "chat_messages"})]


def test_query_drops_none_opts():
    fx = wire(replies={"/query": {"records": []}})
    client(fx).query("s", "o", "editor_blocks", filter=None, sort=None, limit=5)
    _, _, body = fx.calls[0]
    assert body == {"objectId": "o", "dataset": "editor_blocks", "limit": 5}


# A store: the `agent_trigger` type declares `agent_triggers`, whose
# records live in the collection the server minted (ADR-027 §2)
_TRG = {
    "/types": {"types": [{"id": "bafyTRG", "name": "Agent Trigger",
                          "xKey": "agent_trigger", "hidden": True}]},
    "/types/bafyTRG/datasets": {"datasets": [
        {"id": "d1", "key": "agent_triggers", "collection": "bafyTRG_agent_triggers",
         "module": "records", "partId": "p1"}]},
    "/objects/query": {"records": [{"id": "obj1", "any": {"type": "bafyTRG"}}]},
}


def test_dataset_keys_resolve_to_the_objects_collection():
    # the model names the store by KEY; the wire carries the collection
    # the declaration reports — never a composed string
    fx = wire(replies={**_TRG, "/query": {"records": [{"id": "t1"}]}})
    c = client(fx)
    assert c.query("s1", "obj1", "agent_triggers") == [{"id": "t1"}]
    q = next(b for v, p, b in fx.calls if p.endswith("/spaces/s1/query"))
    assert q == {"objectId": "obj1", "dataset": "bafyTRG_agent_triggers"}
    # an already-resolved collection passes through
    c.query("s1", "obj1", "bafyTRG_agent_triggers")
    assert fx.calls[-1][2]["dataset"] == "bafyTRG_agent_triggers"
    # a key the object's type does not declare errors with the list
    with pytest.raises(ValueError, match='declares no dataset "ghost".*agent_triggers'):
        c.query("s1", "obj1", "ghost")
    assert c.collection("s1", "agent_trigger", "agent_triggers") == "bafyTRG_agent_triggers"
    assert c.collection("s1", "agent_trigger", "nope") is None


def test_query_objects_wire_shape_and_unwrap():
    fx = wire(replies={"/objects/query": {"records": [{"id": "r"}]}})
    # normalize=False = pure passthrough: exact wire shape, no catalog fetch
    assert client(fx).query_objects("s1", filter={"id": "x"}, limit=1,
                                    normalize=False) == [{"id": "r"}]
    assert fx.calls == [("POST", "/v1/spaces/s1/objects/query",
                         {"filter": {"id": "x"}, "limit": 1})]


def test_aggregate_wraps_pipeline():
    fx = wire()
    client(fx).aggregate("s1", [{"$match": {}}])
    assert fx.calls == [("POST", "/v1/spaces/s1/objects/aggregate",
                         {"pipeline": [{"$match": {}}]})]


# --- writes ---------------------------------------------------------------------

def test_upsert_record_builds_whole_value_set_on_modify():
    fx = wire(replies=_TRG)
    client(fx).upsert_record("s1", "obj1", "agent_triggers", "t1", {"k": "v"})
    assert fx.calls[-1] == ("POST", "/v1/spaces/s1/modify", {
        "objectId": "obj1", "dataset": "bafyTRG_agent_triggers",
        "records": [{"id": "t1", "upsert": True,
                     "ops": [{"type": "$set", "path": "", "value": {"k": "v"}}]}]})


def test_object_type_property_creation_paths():
    fx = wire(replies={"/types": {"types": [{"id": "t1"}], "typeId": "t2"}})
    c = client(fx)
    c.create_object("s1", {})
    c.create_type("s1", {"name": "T", "icon": {"glyph": "flask-conical"}})
    c.add_property("s1", "t1", {"name": "P"})
    # the catalog spans BOTH definition surfaces (one handle namespace,
    # ADR-029 §2): every catalog read is a types + a collections GET
    assert [(v, p) for v, p, _ in fx.calls] == [
        ("GET", "/v1/spaces/s1/types"),          # the default type `page` resolves
        ("GET", "/v1/spaces/s1/collections"),
        ("POST", "/v1/spaces/s1/objects"),
        ("GET", "/v1/spaces/s1/types"),          # idempotency probe, both surfaces
        ("GET", "/v1/spaces/s1/collections"),
        ("GET", "/v1/catalog"),                  # catalog handles are reserved (once per run)
        ("GET", "/v1/spaces/s1/types/any/properties"),  # record-root keys are reserved (BOB-68)
        ("POST", "/v1/spaces/s1/types"),
        ("GET", "/v1/spaces/s1/types/t2/datasets"),     # the default type: a body (ADR-029 §3)
        ("POST", "/v1/spaces/s1/types/t2/parts"),
        ("GET", "/v1/spaces/s1/bundles"),        # collections app probe (§5)
        ("POST", "/v1/catalog/collections/setup"),
        ("GET", "/v1/spaces/s1/types"),          # add_property owner resolution
        ("GET", "/v1/spaces/s1/collections"),
        ("GET", "/v1/spaces/s1/types/t1/properties"),   # xFormat.pos append (ADR-027 §4)
        ("POST", "/v1/spaces/s1/types/t1/properties")]
    part = next(b for v, p, b in fx.calls if p.endswith("/parts"))
    assert part == {"key": "body", "datasets": [{"module": "editor"}]}


# --- create_type: the anyHelper composite --------------------------------------

def test_create_type_composite_fans_out_properties():
    fx = wire(replies={
        "/types": {"types": [], "typeId": "t9"},
        "/bundles": {"bundles": [{"id": "system:collections/v1"}], "synced": True},
        "/types/t9/properties": {"properties": [], "propId": "p1"}})
    r = client(fx).create_type("s1", {
        "name": "Comic Book", "icon": {"glyph": "book-open"},
        "properties": [{"name": "Author"}, {"name": "year", "kind": "number"}]})
    assert r == {"typeId": "t9", "xKey": "comic_book", "created": True,
                 "addedProps": {"author": "p1", "year": "p1"}}
    posts = [(p, b) for v, p, b in fx.calls if v == "POST"]
    # slugged xKey on the type, no inline properties on the wire
    assert posts[0] == ("/v1/spaces/s1/types",
                        {"name": "Comic Book", "xKey": "comic_book",
                         "iconCid": 'icon:v2:{"assignment":{"kind":"pack","ref":'
                                    '{"packId":"io.anyproto.lucide","glyphId":'
                                    '"book-open"}},"color":"grey"}'})
    # each property appended to the display order (xFormat.pos, ADR-027 §4)
    assert posts[1][1] == {"name": "Author", "xKey": "author", "kind": "string",
                           "xFormat": {"pos": "a0"}}
    assert posts[2][1] == {"name": "year", "xKey": "year", "kind": "number",
                           "xFormat": {"pos": "a0"}}   # fake lists no props → a0
    # the space already has the collections app: no setup
    assert not any(p.endswith("/collections/setup") for v, p, _ in fx.calls)


def test_create_type_refuses_catalog_types():
    # a catalog app's type (wiki, person, …) is reserved: never created
    # or reshaped by create_type — `setup_app` installs the app
    fx = wire(replies={
        "/types": {"types": [{"id": "tw", "xKey": "wiki", "name": "Wiki"}], "typeId": "t9"},
        "/catalog": {"usecases": [{"id": "wiki", "bundles": [
            {"id": "system:wiki/v1", "type": {"xKey": "wiki"}}]}]},
        "/bundles": {"bundles": [{"id": "system:collections/v1"}]}})
    c = client(fx)
    with pytest.raises(ValueError, match="catalog app") as e:
        c.create_type("s1", {"name": "Wiki", "properties": [{"name": "Extra"}]})
    assert '"xKey": "my_wiki"' in str(e.value)      # a free handle to retry with
    assert not any(v == "POST" for v, _, _ in fx.calls)      # nothing minted or reshaped
    # a server without a catalog reserves nothing
    fx = wire(replies={"/types": {"types": [], "typeId": "t9"},
                       "/bundles": {"bundles": [{"id": "system:collections/v1"}]}},
              status=404)
    fx404 = fx
    ok = wire(replies={"/types": {"types": [], "typeId": "t9"},
                       "/bundles": {"bundles": [{"id": "system:collections/v1"}]}})

    def fx_mixed(name, payload):   # the catalog 404s, everything else answers
        if payload.get("url", "").endswith("/v1/catalog"):
            return fx404(name, payload)
        return ok(name, payload)
    fx_mixed.calls = ok.calls
    r = client(fx_mixed).create_type("s1", {"name": "Plant", "icon": {"glyph": "sprout"}})
    assert r["created"] is True


def test_collection_key_is_shape_based_and_offline():
    c = client(wire())
    assert c._collection_key("bafyreibrain0000000000000_agent_memory_items") == "agent_memory_items"
    # another multibase prefix — the id is recognised by shape, not by "bafy"
    assert c._collection_key("zb2rhXYZabc0123456789abcdef_agent_turns") == "agent_turns"
    assert c._collection_key("editor_blocks") == "editor_blocks"          # canonical
    assert c._collection_key("chat_messages") == "chat_messages"
    assert c._collection_key("agent_turns") == "agent_turns"              # a bare key


def test_aggregate_over_records_needs_object_and_dataset():
    c = client(wire(replies={"/aggregate": {"records": []}}))
    with pytest.raises(ValueError, match="BOTH object_id and dataset"):
        c.aggregate("s1", [{"$count": "n"}], dataset="email_messages")
    with pytest.raises(ValueError, match="BOTH object_id and dataset"):
        c.aggregate("s1", [{"$count": "n"}], object_id="o1")


def test_create_type_needs_an_icon_on_a_listed_type():
    # a listed type is minted with its glyph (`iconCid` = `any.icon`,
    # the client's icon:v2 string) or not at all; a hidden one needs
    # none; the shape is checked before any wire write
    fx = wire(replies={"/types": {"types": [], "typeId": "t9"},
                       "/types/any/properties": {},
                       "/bundles": {"bundles": [{"id": "system:collections/v1"}]}})
    c = client(fx)
    with pytest.raises(ValueError, match='needs an "icon".*"Plant" object.*Lucide'):
        c.create_type("s1", {"name": "Plant"})
    assert not [p for v, p, _ in fx.calls if v == "POST"]
    # no colour: that is the user's, in the client's picker
    with pytest.raises(ValueError, match='takes only "glyph" .got ..color..'):
        c.create_type("s1", {"name": "Plant", "icon": {"glyph": "leaf", "color": "green"}})
    with pytest.raises(ValueError, match='"icon.glyph" must be a Lucide icon name'):
        c.create_type("s1", {"name": "Plant", "icon": {"glyph": "leaf icon"}})
    # an emoji is an OBJECT's icon — the client's type picker has none
    with pytest.raises(ValueError, match='a type.s "icon" must be .*"glyph"'):
        c.create_type("s1", {"name": "Plant", "icon": {"emoji": "🌱"}})
    with pytest.raises(ValueError, match='a type.s "icon" must be'):
        c.create_type("s1", {"name": "Plant", "icon": "🌱"})
    with pytest.raises(ValueError, match='a type.s "icon" must be'):
        c.create_type("s1", {"name": "Plant", "icon": {"color": "green"}})
    assert not [p for v, p, _ in fx.calls if v == "POST"]
    c.create_type("s1", {"name": "Plant", "icon": {"glyph": "leaf"}})
    c.create_type("s1", {"name": "Agent Thing", "hidden": True})
    posts = [b for v, p, b in fx.calls if v == "POST" and p.endswith("/types")]
    assert posts == [
        {"name": "Plant", "xKey": "plant",
         "iconCid": 'icon:v2:{"assignment":{"kind":"pack","ref":{"packId":'
                    '"io.anyproto.lucide","glyphId":"leaf"}},"color":"grey"}'},
        {"name": "Agent Thing", "xKey": "agent_thing", "hidden": True}]


def test_create_type_heals_a_missing_icon_only():
    # an existing row without an icon takes the caller's (one PATCH); a
    # row that has one keeps it — the user's pick is never overwritten;
    # a caller without an icon leaves the row alone (no refuse on reuse)
    def fx_for(row):
        return wire(replies={"/types": {"types": [row]},
                             "/types/t9/datasets": _TASK_BODY,
                             "/types/t9/properties": {"properties": [], "propId": "p1"}})
    bare = {"id": "t9", "name": "Task", "xKey": "task"}
    fx = fx_for(bare)
    client(fx).create_type("s1", {"name": "Task", "icon": {"glyph": "circle-check"}})
    assert [(v, p, b) for v, p, b in fx.calls if v == "PATCH"] == [
        ("PATCH", "/v1/spaces/s1/types/t9",
         {"iconCid": 'icon:v2:{"assignment":{"kind":"pack","ref":{"packId":'
                     '"io.anyproto.lucide","glyphId":"circle-check"}},"color":"grey"}'})]
    fx = fx_for({**bare, "iconCid": "icon:v2:{}"})
    client(fx).create_type("s1", {"name": "Task", "icon": {"glyph": "circle-check"}})
    assert not [p for v, p, _ in fx.calls if v == "PATCH"]
    fx = fx_for(bare)
    client(fx).create_type("s1", {"name": "Task", "properties": [{"name": "due"}]})
    assert not [p for v, p, _ in fx.calls if v == "PATCH"]


def test_set_type_icon():
    fx = wire(replies={"/types": {"types": [
        {"id": "t9", "name": "Task", "xKey": "task", "iconCid": "icon:v2:{}"},
        {"id": "page", "name": "Page", "xKey": "page", "builtIn": True}]}})
    c = client(fx)
    r = c.set_type_icon("s1", "task", {"glyph": "circle-check"})
    assert r == {"typeId": "t9",
                 "icon": 'icon:v2:{"assignment":{"kind":"pack","ref":{"packId":'
                         '"io.anyproto.lucide","glyphId":"circle-check"}},'
                         '"color":"grey"}'}
    assert fx.calls[-1] == ("PATCH", "/v1/spaces/s1/types/t9", {"iconCid": r["icon"]})
    with pytest.raises(ValueError, match="builtin or catalog type"):
        c.set_type_icon("s1", "page", {"glyph": "file"})
    with pytest.raises(ValueError, match='"nope" is not a type'):
        c.set_type_icon("s1", "nope", {"glyph": "file"})
    with pytest.raises(ValueError, match='a type.s "icon" must be'):
        c.set_type_icon("s1", "task", "📄")


def test_object_icon_is_an_emoji_or_a_picture():
    # an object's own mark rides `any.icon`: an emoji as the client's
    # icon:v2 string, a picture as its any://f/ link verbatim, None
    # clears; a glyph is a TYPE's icon and is refused here
    fx = wire(replies={"/types": {"types": [{"id": "page", "xKey": "page", "builtIn": True}]},
                       "/objects": {"objectId": "o1"}})
    c = client(fx)
    c.create_object("s1", {"name": "Basil", "icon": "🌱"})
    post = next(b for v, p, b in fx.calls if v == "POST" and p.endswith("/objects"))
    assert post["initialProperties"]["any"] == {
        "name": "Basil",
        "icon": 'icon:v2:{"assignment":{"kind":"emoji","grapheme":"🌱"},"color":"grey"}'}
    c.update_object("s1", "o1", {"icon": {"picture": "any://f/s1/fid9"}})
    assert fx.calls[-1] == ("POST", "/v1/spaces/s1/properties/o1/set/any",
                            {"patch": {"icon": "any://f/s1/fid9"}})
    c.update_object("s1", "o1", {"icon": None})
    assert fx.calls[-1][2] == {"patch": {"icon": ""}}
    with pytest.raises(ValueError, match='an object.s "icon" must be'):
        c.create_object("s1", {"name": "Basil", "icon": {"glyph": "sprout"}})
    with pytest.raises(ValueError, match='"icon.picture" must be the any://f/'):
        c.update_object("s1", "o1", {"icon": {"picture": "https://x/y.png"}})
    with pytest.raises(ValueError, match='"icon.emoji" must be ONE emoji'):
        c.update_object("s1", "o1", {"icon": {"emoji": "basil"}})


def test_create_type_sets_up_the_collections_app_once():
    # a listed user type is invisible in the client until the space
    # has the collections app (ADR-027 §5): minted once per space
    fx = wire(replies={"/types": {"types": [], "typeId": "t9"},
                       "/bundles": {"bundles": [], "synced": True},
                       "/types/t9/properties": {"properties": []}})
    c = client(fx)
    c.create_type("s1", {"name": "Plant", "icon": {"glyph": "sprout"}})
    c.create_type("s1", {"name": "Pot", "icon": {"glyph": "flower-2"}})
    c.create_type("s1", {"name": "Agent Thing", "hidden": True})   # hidden: never
    setups = [(v, p, b) for v, p, b in fx.calls if p.endswith("/collections/setup")]
    assert setups == [("POST", "/v1/catalog/collections/setup", {"spaceId": "s1"})]


def test_create_type_idempotent_adds_only_missing():
    fx = wire(replies={
        "/types": {"types": [{"id": "t9", "name": "Task", "xKey": "task"}]},
        "/types/t9/properties": {
            "properties": [{"id": "p1", "xKey": "status", "kind": "string"}],
            "propId": "p2"}})
    r = client(fx).create_type("s1", {
        "name": "Task",
        "properties": [{"name": "status"}, {"name": "priority"}]})
    assert r == {"typeId": "t9", "xKey": "task", "created": False,
                 "addedProps": {"priority": "p2"}}
    posts = [p for v, p, _ in fx.calls if v == "POST"]
    # no type POST, one prop; the body part is healed onto the existing
    # type that lacks it (ADR-029 §3)
    assert posts == ["/v1/spaces/s1/types/t9/properties", "/v1/spaces/s1/types/t9/parts"]
    # a type that already declares a body is left alone
    fx2 = wire(replies={
        "/types": {"types": [{"id": "t9", "name": "Task", "xKey": "task"}]},
        "/types/t9/datasets": _TASK_BODY,
        "/types/t9/properties": {"properties": [{"id": "p1", "xKey": "status"}]}})
    client(fx2).create_type("s1", {"name": "Task", "properties": [{"name": "status"}]})
    assert not [p for v, p, _ in fx2.calls if v == "POST"]
    # `"body": False` keeps a store bodiless (no datasets read at all)
    fx3 = wire(replies={"/types": {"types": [], "typeId": "t1"},
                        "/types/any/properties": {}})
    client(fx3).create_type("s1", {"name": "Agent Log", "xKey": "agent_log",
                                   "hidden": True, "body": False})
    assert not any(p.endswith("/datasets") or p.endswith("/parts") for _, p, _ in fx3.calls)
    # the record-root guard gates minting only: ensuring an existing type
    # reads no `any` catalog (the fixture would 404 it)
    assert "/v1/spaces/s1/types/any/properties" not in [p for _, p, _ in fx.calls]


def test_create_type_existing_root_key_handle_is_reused():
    # a type minted before the BOB-68 rule keeps its handle: ensure reuses
    # it (and can still reshape it) instead of refusing
    fx = wire(replies={
        "/types": {"types": [{"id": "tA", "name": "Author", "xKey": "author"}]},
        "/types/tA/properties": {"properties": [], "propId": "p1"}})
    r = client(fx).create_type("s1", {"name": "Author",
                                      "properties": [{"name": "bio"}]})
    assert r == {"typeId": "tA", "xKey": "author", "created": False,
                 "addedProps": {"bio": "p1"}}


def test_create_type_builtin_handle_errors():
    fx = wire(replies={
        "/types": {"types": [{"id": "type", "name": "Type", "xKey": "type"}]}})
    with pytest.raises(ValueError, match="builtin"):
        client(fx).create_type("s1", {"name": "Type"})
    with pytest.raises(ValueError, match="builtin"):
        client(fx).create_type("s1", {"name": "My Meta", "xKey": "type"})
    assert [v for v, _, _ in fx.calls if v == "POST"] == []


def test_create_type_row_root_key_errors():
    # BOB-68: derived `any` props are row-root keys; a type group under
    # the same xKey would shadow them on normalized reads.
    fx = wire(replies={"/types": {"types": []}, "/types/any/properties": {
        "properties": [{"id": "author", "scope": "derived"},
                       {"id": "pinned", "scope": "derived"}]}})
    with pytest.raises(ValueError, match='record-root.*"author_type"'):
        client(fx).create_type("s1", {"name": "Author"})
    with pytest.raises(ValueError, match="record-root"):
        client(fx).create_type("s1", {"name": "Created", "xKey": "createdAt"})
    with pytest.raises(ValueError, match="record-root"):   # live catalog slice
        client(fx).create_type("s1", {"name": "Pinned"})
    assert [v for v, _, _ in fx.calls if v == "POST"] == []
    fx = wire(replies={"/types/any/properties": {},
                       "/types": {"types": [], "typeId": "tA"}})
    r = client(fx).create_type("s1", {"name": "Author", "xKey": "author_type",
                                      "icon": {"glyph": "pen-line"}})
    assert r["xKey"] == "author_type" and r["created"]
    assert ("POST", "/v1/spaces/s1/types",
            {"name": "Author", "xKey": "author_type",
             "iconCid": 'icon:v2:{"assignment":{"kind":"pack","ref":{"packId":'
                        '"io.anyproto.lucide","glyphId":"pen-line"}},"color":"grey"}'}
            ) in fx.calls


def test_create_object_rejects_synthetic_types():
    fx = wire()
    with pytest.raises(ValueError, match="synthetic"):
        client(fx).create_object("s1", {"type": "type"})
    with pytest.raises(ValueError, match="synthetic"):
        client(fx).create_object("s1", {"type": "page", "collections": ["spaceIndex"]})
    assert fx.calls == []


def test_add_property_defaults_xkey_and_kind():
    fx = wire(replies={"/types": {"types": [{"id": "t1"}]},
                       "/types/t1/properties": {"propId": "p1"}})
    client(fx).add_property("s1", "t1", {"name": "Due Date"})
    assert fx.calls[-1][2] == {"name": "Due Date", "xKey": "due_date",
                               "kind": "string", "xFormat": {"pos": "a0"}}


# --- xKey normalization (ADR-006 §6) -------------------------------------------

# A catalog with one user type `task` (CID id) + the hidden built-in
# `page` (id == xKey, builtIn). Builtin groups carry their own property
# catalogs (mirrors the server): filter paths under any resolve against
# them (A19).
_ANY_PROPS = {"properties": [
    {"id": "id", "kind": "string", "scope": "derived"},
    {"id": "createdAt", "kind": "datetime", "scope": "derived"},
    {"id": "name", "name": "Name", "kind": "string", "scope": "synced"},
    {"id": "description", "kind": "string", "scope": "synced"},
    {"id": "types", "kind": "array", "scope": "synced"}]}
# `task` has a body: every type bao mints declares the editor part
# (ADR-029 §3)
_TASK_BODY = {"datasets": [
    {"id": "dBODY", "key": "editor_blocks", "collection": "editor_blocks",
     "module": "editor", "partId": "pBODY"}]}
_CAT = {
    "/types": {"types": [
        {"id": "bafyTASK", "name": "Task", "xKey": "task"},
        {"id": "page", "name": "page", "xKey": "page", "hidden": True, "builtIn": True}]},
    "/types/bafyTASK/datasets": _TASK_BODY,
    "/types/any/properties": _ANY_PROPS,
    "/types/bafyTASK/properties": {"properties": [
        {"id": "bafySTATUS", "name": "Status", "xKey": "status"},
        {"id": "bafyPRIO", "name": "Priority", "xKey": "priority"}]}}


def test_query_objects_normalizes_user_groups_keeps_builtins():
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": "o1", "any": {"name": "Ship", "type": "bafyTASK"},
         "bafyTASK": {"bafySTATUS": "open", "bafyPRIO": 3}}]}})
    [rec] = client(fx).query_objects("s1", filter={"any.type": "task"})
    # user group + its props rekeyed to xKeys; the any.type VALUE too;
    # builtins (page, id) verbatim
    assert rec == {"id": "o1", "any": {"name": "Ship", "type": "task"},
                   "task": {"status": "open", "priority": 3}}


def test_query_objects_omits_the_space_index_object():
    # the space's own index object carries ONLY its spaceIndex part (no
    # `any` block): an unfiltered read drops it (ADR-029 §4), the raw
    # passthrough keeps the wire shape
    rows = [{"id": "idx", "spaceIndex": {"name": "", "spaceType": "any.space"}},
            {"id": "o1", "any": {"name": "Ship", "type": "bafyTASK"}}]
    fx = wire(replies={**_CAT, "/objects/query": {"records": rows}})
    assert [r["id"] for r in client(fx).query_objects("s1", filter={})] == ["o1"]
    assert client(fx).query_objects("s1", filter={}, normalize=False) == rows


def test_query_objects_resolves_filter_and_sort_xkey_paths():
    fx = wire(replies={**_CAT, "/objects/query": {"records": []}})
    client(fx).query_objects("s1", filter={"any.type": "task",
                                           "task.status": "open"},
                             sort=["-task.priority"])
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    # any.type VALUE + dotted xKey paths resolved to server ids; builtin passthrough
    assert body["filter"] == {"any.type": "bafyTASK",
                              "bafyTASK.bafySTATUS": "open"}
    assert body["sort"] == ["-bafyTASK.bafyPRIO"]


def test_create_object_resolves_types_and_property_groups():
    fx = wire(replies={**_CAT, "/objects": {"objectId": "o9"}})
    client(fx).create_object("s1", {
        "type": "task",
        "initialProperties": {"any": {"name": "Ship it"},
                              "task": {"status": "open", "priority": 3}}})
    body = next(b for v, p, b in fx.calls if p == "/v1/spaces/s1/objects")
    # one type, no collections key when filed under none
    assert body == {"type": "bafyTASK", "initialProperties": {
        "any": {"name": "Ship it"},                    # reserved: literal
        "bafyTASK": {"bafySTATUS": "open", "bafyPRIO": 3}}}


def test_create_object_returns_the_link_to_paste():
    sid = "bafyreispace0000000000000.abc"
    fx = wire(replies={**_CAT, "/objects": {"objectId": "o9"}})
    r = client(fx).create_object(sid, {"type": "task"})
    assert r == {"objectId": "o9", "link": f"any://o/{sid}/o9"}
    # the link is first: a text that shows the result shows it before
    # the bare id (ADR-035 §5)
    assert list(r) == ["link", "objectId"]


def test_an_object_link_is_an_object_id_argument():
    # a handle reaches a cell as the link of the object (ADR-035 §5)
    g = load(wire(replies={**_CAT, "/editor/editor_blocks/markdown": {"markdown": "hi"}}))
    f = g["_object_id_of"]
    assert f("any://o/bafyspace.abc/bafyobj") == "bafyobj"
    assert f("bafyobj") == "bafyobj"
    # a record link names a record, not the object: as written
    assert f("any://o/bafyspace.abc/bafyobj/editor_blocks/b1") == \
        "any://o/bafyspace.abc/bafyobj/editor_blocks/b1"


def test_query_objects_rows_start_with_their_link():
    sid = "bafyreispace0000000000000.abc"
    rows = [{"id": "o1", "any": {"name": "Ship", "type": "bafyTASK"}}]
    fx = wire(replies={**_CAT, "/objects/query": {"records": rows}})
    [row] = client(fx).query_objects(sid, filter={})
    assert list(row)[:2] == ["uri", "id"] and row["uri"] == f"any://o/{sid}/o1"
    # the raw passthrough keeps the wire shape
    assert client(fx).query_objects(sid, filter={}, normalize=False) == rows


def test_an_object_link_in_an_id_filter_is_the_object_id():
    # the model filters by the handle of a row; the cell gets the link
    sid = "bafyreispace0000000000000.abc"
    fx = wire(replies={**_CAT, "/objects/query": {"records": []}})
    c = client(fx)
    sent = lambda: [b for v, p, b in fx.calls if p.endswith("/objects/query")][-1]["filter"]  # noqa: E731
    c.query_objects(sid, filter={"id": f"any://o/{sid}/o1"})
    assert sent() == {"id": "o1"}
    c.query_objects(sid, filter={"id": {"$in": [f"any://o/{sid}/o1", "o2"]}})
    assert sent() == {"id": {"$in": ["o1", "o2"]}}
    c.query_objects(sid, filter={"$or": [{"id": {"$ne": f"any://o/{sid}/o1"}}]})
    assert sent() == {"$or": [{"id": {"$ne": "o1"}}]}
    # a record link names a record, not the object: as written
    c.query_objects(sid, filter={"id": f"any://o/{sid}/o1/editor_blocks/b1"})
    assert sent() == {"id": f"any://o/{sid}/o1/editor_blocks/b1"}


def test_search_hits_start_with_the_link_of_their_object():
    sid = "bafyreispace0000000000000.abc"
    fx = wire(replies={"/search": {"hits": [
        {"objectId": "o1", "dataset": "editor_blocks", "recordId": "b1"},
        {"dataset": "editor_blocks"}], "mode": "fts"}})
    hits = client(fx).search(sid, "q", enrich=False)["hits"]
    assert list(hits[0])[:2] == ["uri", "objectId"]
    assert hits[0]["uri"] == f"any://o/{sid}/o1"
    assert "uri" not in hits[1]               # no object id: nothing to link


def test_link_edges_start_with_the_link_of_the_referencing_object():
    sid, other = "bafyreispace0000000000000.abc", "bafyreiother0000000000000.xyz"
    edges = [
        {"source": {"spaceId": sid, "objectId": "pg", "dataset": "editor_blocks",
                    "recordId": "blk1"},
         "kind": "link", "target": {"uri": f"any://o/{sid}/o1"}},
        # an edge from another space links into ITS space
        {"source": {"spaceId": other, "objectId": "far", "dataset": "chat_messages",
                    "recordId": "m1"},
         "kind": "link", "target": {"uri": f"any://o/{sid}/o1"}}]
    fx = wire(replies={**_CAT, "/objects/o1/backlinks": {"object": edges, "parts": []},
                       "/objects/o1/links": {"links": edges[:1]}})
    c = client(fx)
    near, far = c.backlinks(sid, "o1")["object"]
    assert list(near)[:2] == ["uri", "objectId"]
    assert near["uri"] == f"any://o/{sid}/pg"
    assert far["uri"] == f"any://o/{other}/far" and far["spaceId"] == other
    assert c.links(sid, "o1")[0]["uri"] == f"any://o/{sid}/pg"


def test_create_object_unknown_property_raises_never_drops():
    fx = wire(replies={**_CAT, "/objects": {"objectId": "o9"}})
    with pytest.raises(ValueError, match='unknown property "nope" on "task"'):
        client(fx).create_object("s1", {
            "type": "task", "initialProperties": {"task": {"nope": 1}}})
    # nothing was written — the object POST never fired
    assert not any(p == "/v1/spaces/s1/objects" for v, p, _ in fx.calls)


def test_create_object_unknown_type_lists_available():
    fx = wire(replies=_CAT)
    with pytest.raises(ValueError, match='type "ghost" doesn.t exist'):
        client(fx).create_object("s1", {"type": "ghost"})


def test_space_argument_must_be_a_string():
    # a list_spaces() row (or the list itself) passed as `space` must
    # fail at the boundary, not frames deep as an unhashable dict key
    fx = wire(replies=_CAT)
    with pytest.raises(TypeError, match="space must be a space id string"):
        client(fx).query_objects(["s1"], filter={"any.type": "task"})


_CHAT_SETUP = {"usecase": "general-chat", "bundles": [{
    "usecase": "general-chat", "id": "system:general-chat/v1",
    "bundle": {"id": "system:general-chat/v1", "rootId": "chat9",
               "roots": ["chat9"], "derived": True},
    "installed": False, "typeId": "chat9",
    "miniapp": {"bundle": "system:general-chat/v1"}}]}


def test_get_space_and_general_chat():
    # the chat is the catalog's general chat (ADR-027 §1): one setup
    # call, adopt or install alike, cached per run; the bundle id's
    # slash is percent-encoded in registry paths
    fx = wire(replies={"/spaces/s1": {"id": "s1"},
                       "/catalog/general-chat/setup": _CHAT_SETUP,
                       "/bundles/bao%2Fv1": {
                           "bundle": {"id": "bao/v1", "rootId": "root1",
                                      "roots": ["root1"]},
                           "synced": True}})
    c = client(fx)
    assert c.get_space("s1")["id"] == "s1"
    assert c.general_chat("s1") == "chat9"
    assert c.general_chat("s1") == "chat9"
    # the locked-read envelope {bundle, synced} is unwrapped to the row
    row = c.get_bundle("s1", "bao/v1")
    assert row["rootId"] == "root1" and row["synced"] is True
    assert [(v, p) for v, p, _ in fx.calls] == [
        ("GET", "/v1/spaces/s1"),
        ("POST", "/v1/catalog/general-chat/setup"),
        ("GET", "/v1/spaces/s1/bundles/bao%2Fv1")]
    assert fx.calls[1][2] == {"spaceId": "s1"}


def test_general_chat_refuses_a_non_derived_root():
    fx = wire(replies={"/catalog/general-chat/setup": {"bundles": [{
        "id": "system:general-chat/v1",
        "bundle": {"id": "system:general-chat/v1", "rootId": "old-root"}}]}})
    g = load(fx)
    with pytest.raises(g["AnyError"], match="non-derived object old-root"):
        g["_Client"]("http://any").general_chat("s1")


def test_delete_object_wire_path():
    fx = wire()
    assert client(fx).delete_object("s1", "o1") == {}
    assert fx.calls == [("DELETE", "/v1/spaces/s1/objects/o1", None)]


def test_create_object_routes_top_level_name_and_description():
    fx = wire(replies={**_CAT, "/objects": {"objectId": "o9"}})
    client(fx).create_object("s1", {"type": "task", "name": "Dune",
                                    "description": "a note"})
    body = next(b for v, p, b in fx.calls if p == "/v1/spaces/s1/objects")
    assert body["initialProperties"]["any"] == {"name": "Dune",
                                                "description": "a note"}
    assert "name" not in body and "description" not in body


def test_create_object_markdown_writes_the_body_after_create():
    # one call creates a typed page: the object's ONE type declares the
    # body (ADR-029 §3) and markdown (alias `body`) rides as a
    # put_markdown after the create
    fx = wire(replies={**_CAT, "/objects": {"objectId": "o9"},
                       "/editor/editor_blocks/markdown": {}})
    client(fx).create_object("s1", {"type": "task", "name": "Dune",
                                    "markdown": "# Dune\n\nsand"})
    paths = [(v, p) for v, p, _ in fx.calls]
    i_create = paths.index(("POST", "/v1/spaces/s1/objects"))
    i_md = paths.index(("PUT", "/v1/spaces/s1/objects/o9/editor/editor_blocks/markdown"))
    assert i_create < i_md
    body = next(b for v, p, b in fx.calls if p == "/v1/spaces/s1/objects")
    assert "markdown" not in body
    assert body["type"] == "bafyTASK" and "collections" not in body
    md = next(b for v, p, b in fx.calls if p.endswith("/editor/editor_blocks/markdown"))
    assert md["content"] == "sand"   # `# Dune` repeats the name: dropped
    # no membership round-trip: the type carries the body
    assert not any("/properties/" in p for _, p, _ in fx.calls)


def test_create_object_defaults_to_page_and_refuses_the_old_shape():
    # no `type` = a plain document (ADR-029 §3); `types` is a hard
    # error naming the two slots — the wire would 400 anyway, but only
    # after the handles resolved
    fx = wire(replies={**_CAT, "/objects": {"objectId": "o9"}})
    c = client(fx)
    c.create_object("s1", {"name": "Note", "markdown": "hi"})
    body = next(b for v, p, b in fx.calls if p == "/v1/spaces/s1/objects")
    assert body == {"type": "page", "initialProperties": {"any": {"name": "Note"}}}
    with pytest.raises(ValueError, match='no "types".*"collections"'):
        c.create_object("s1", {"types": ["task"]})


def test_create_object_files_under_collections_and_guards_the_slots():
    # a contact is a person FILED UNDER contact (ADR-029 §6): the type
    # slot takes a type, the collections slot collections — the wrong
    # kind in either is refused with the verb that fits
    cat = {**_CAT, "/collections": {"collections": [
        {"id": "bafyCONTACT", "name": "Contact", "xKey": "contact"}]},
        "/collections/bafyCONTACT/properties": {"properties": [
            {"id": "pSTAGE", "name": "Stage", "xKey": "stage"}]},
        "/objects": {"objectId": "o9"}}
    fx = wire(replies=cat)
    c = client(fx)
    c.create_object("s1", {"type": "task", "collections": ["contact"],
                           "initialProperties": {"contact": {"stage": "warm"}}})
    body = next(b for v, p, b in fx.calls if p == "/v1/spaces/s1/objects")
    # the collection's group is keyed by ITS id — the owner of the values
    assert body == {"type": "bafyTASK", "collections": ["bafyCONTACT"],
                    "initialProperties": {"bafyCONTACT": {"pSTAGE": "warm"}}}
    with pytest.raises(ValueError, match="is a collection, not a type.*add_to_collection"):
        c.create_object("s1", {"type": "contact"})
    with pytest.raises(ValueError, match="is a type, not a collection.*set_type"):
        c.create_object("s1", {"collections": ["task"]})


def test_create_object_markdown_needs_a_body_on_the_type():
    # a type without an editor part cannot hold markdown: an error
    # naming the fix, never a silent retype to page (ADR-029 §3)
    cat = {**_CAT, "/types/bafyTASK/datasets": {"datasets": []}}
    fx = wire(replies=cat)
    with pytest.raises(ValueError, match='type "task" declares no body.*create_type'):
        client(fx).create_object("s1", {"type": "task", "markdown": "x"})
    assert not any(p == "/v1/spaces/s1/objects" for v, p, _ in fx.calls)


def test_create_object_parent_places_it_in_the_wiki_tree():
    # parent= → the catalog's wiki usecase (set up once per space per
    # run) — a COLLECTION the object is filed under, parentId + a
    # position after the last sibling under it (ADR-029 §5); the type
    # is whatever the caller said
    wiki = {"usecase": "wiki", "bundles": [{
        "id": "system:wiki/v1", "installed": False, "typeId": None,
        "collectionId": "bafyWIKI",
        "bundle": {"id": "system:wiki/v1", "rootId": "bafyWIKI"},
        "properties": {"parentId": "pPAR", "pos": "pPOS", "folder": "pFOL"}}]}
    replies = {**_CAT, "/objects": {"objectId": "o9"},
               "/collections": {"collections": [
                   {"id": "bafyWIKI", "name": "Wiki", "xKey": "wiki"}]},
               "/catalog/wiki/setup": wiki,
               "/objects/query": {"records": [{"id": "sib", "bafyWIKI": {"pPOS": "a3"}}]}}
    fx = wire(replies=replies)
    c = client(fx)
    c.create_object("s1", {"type": "task", "name": "Dune"}, parent="", folder=True)
    body = next(b for v, p, b in fx.calls if p == "/v1/spaces/s1/objects")
    assert body["type"] == "bafyTASK" and body["collections"] == ["bafyWIKI"]
    assert body["initialProperties"]["bafyWIKI"] == {"pPAR": "", "pPOS": "a4", "pFOL": True}
    sib = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert sib == {"filter": {"bafyWIKI.pPAR": ""}, "sort": ["-bafyWIKI.pPOS"], "limit": 1}
    # the setup ran once; a second placed object reuses it
    c.create_object("s1", {"name": "Heat"}, parent="o9")
    assert [p for _, p, _ in fx.calls].count("/v1/catalog/wiki/setup") == 1
    # move_object files the object under the wiki when it is not yet
    # and re-places it under the collection's group
    fx.calls.clear()
    c.move_object("s1", "o1", "o9")
    verbs = [(v, p.split("/s1/")[1]) for v, p, _ in fx.calls if v != "GET"]
    assert ("POST", "properties/o1/collections/bafyWIKI") in verbs
    assert ("POST", "properties/o1/set/bafyWIKI") in verbs
    # "take it out of the wiki" is an unfile, the type untouched
    fx.calls.clear()
    assert c.remove_from_collection("s1", "o1", "wiki") == {}
    assert fx.calls[-1][:2] == ("DELETE", "/v1/spaces/s1/properties/o1/collections/bafyWIKI")


def test_create_object_unknown_top_level_key_raises_never_posts():
    # the wire accepts only type/collections/initialProperties and rejects the
    # rest — the client refuses first instead of losing intent (and
    # `nav` is no key at all: the tree is `parent=`)
    fx = wire(replies=_CAT)
    with pytest.raises(ValueError, match="unknown top-level key"):
        client(fx).create_object("s1", {"type": "task",
                                        "any": {"name": "x"}})
    with pytest.raises(ValueError, match="parent= places"):
        client(fx).create_object("s1", {"nav": {"parentId": ""}})
    assert not any(p == "/v1/spaces/s1/objects" for v, p, _ in fx.calls)


def test_query_objects_unknown_opt_raises_never_queries():
    # a typo'd opt (filters=) is an unvisited key server-side: the
    # query would silently match EVERY object in the space
    fx = wire(replies=_CAT)
    with pytest.raises(ValueError, match="unknown option"):
        client(fx).query_objects("s1", filters={"any.type": "task"})
    assert not any(p.endswith("/objects/query") for v, p, _ in fx.calls)


def test_query_filters_error_on_unknown_keys_never_silent_empty():
    # the store answers a typo'd key with a silent empty set — the
    # resolution layer must refuse to forward what it can't resolve
    # (ADR-006 §6, reads like writes)
    fx = wire(replies=_CAT)
    c = client(fx)
    with pytest.raises(ValueError, match='type "unicorn" doesn.t exist'):
        c.query_objects("s1", filter={"any.type": "unicorn"})
    with pytest.raises(ValueError, match='type "unicorn" doesn.t exist'):
        c.query_objects("s1", filter={"any.type": {"$in": ["task", "unicorn"]}})
    with pytest.raises(ValueError, match='unknown property "nope" on "task"'):
        c.query_objects("s1", filter={"task.nope": 1})
    with pytest.raises(ValueError, match='"bookz" is neither a type nor a collection'):
        c.query_objects("s1", filter={"bookz.rating": {"$gte": 5}})
    # the old plural is a deliberate error naming both slots — the
    # server would answer it with a silent [] (ADR-029 §2)
    with pytest.raises(ValueError, match='no "any.types".*any.collections'):
        c.query_objects("s1", filter={"any.types": "task"})
    with pytest.raises(ValueError, match='no "any.types"'):
        c.query_objects("s1", sort=["-any.types"])
    with pytest.raises(ValueError, match='unknown property "nope"'):
        c.query_objects("s1", sort=["-task.nope"])
    # nothing reached the wire beyond catalog reads
    assert not any(p.endswith("/objects/query") for _, p, _ in fx.calls)
    # data-dependent empties are untouched: resolvable key, no matches
    assert c.query_objects("s1", filter={"task.status": "open"}) == []


def test_update_object_refuses_the_editor_body():
    # the body has its own three calls (ADR-010 §8): the refusal names
    # them, and nothing reaches the wire, the other keys included
    for key in ("markdown", "body"):
        fx = wire(replies=_CAT)
        with pytest.raises(ValueError) as e:
            client(fx).update_object("s1", "o1", {
                "name": "Renamed", key: "# body", "task": {"status": "done"}})
        for name in ("edit_markdown", "append_markdown", "put_markdown"):
            assert name in str(e.value)
        assert fx.calls == []


def test_update_object_writes_name_and_prop_groups():
    # no membership call (no write sets a type — ADR-029 §3)
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": "o1", "any": {"type": "bafyTASK"}}]}})
    r = client(fx).update_object("s1", "o1", {
        "name": "Renamed", "description": "now with mangoes",
        "task": {"status": "done"}})
    assert r == {"objectId": "o1"}
    posts = [(p, b) for v, p, b in fx.calls if v in ("POST", "PUT")]
    assert not any(p.endswith("/markdown") for p, _ in posts)
    assert not any("/properties/o1/type/" in p or "/collections/" in p for p, _ in posts)
    # name/description -> set/any patch (parity with create_object);
    # property group -> set/<typeId> patch
    assert ("/v1/spaces/s1/properties/o1/set/any",
            {"patch": {"name": "Renamed", "description": "now with mangoes"}}) in posts
    assert ("/v1/spaces/s1/properties/o1/set/bafyTASK",
            {"patch": {"bafySTATUS": "done"}}) in posts


def test_normalize_false_returns_raw_id_keyed_groups():
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": "o1", "bafyTASK": {"bafySTATUS": "open"}}]}})
    [rec] = client(fx).query_objects("s1", normalize=False)
    assert rec == {"id": "o1", "bafyTASK": {"bafySTATUS": "open"}}


def test_normalize_strips_ver_noise_raw_keeps_it():
    # B5: _ver version vectors are tokens the model can't use
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": "o1", "_ver": {"id": "!!$5"},
         "bafyTASK": {"bafySTATUS": "open"}}]}})
    [rec] = client(fx).query_objects("s1")
    assert "_ver" not in rec
    assert rec["task"] == {"status": "open"}
    [raw] = client(fx).query_objects("s1", normalize=False)
    assert raw["_ver"] == {"id": "!!$5"}


def test_row_root_instants_do_not_reload_the_catalog():
    # BOB-202: every row carries createdAt / modifiedAt as instants
    # (dicts) at its root — the record's own fields, not unknown type
    # groups. A read of N rows loads the catalog once.
    at = {"$date": "2026-10-18T01:29:53.267Z"}
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": f"o{i}", "createdAt": at, "modifiedAt": at,
         "any": {"name": "Ship", "type": "bafyTASK"},
         "bafyTASK": {"bafySTATUS": "open"}} for i in range(5)]}})
    rows = client(fx).query_objects("s1", filter={"any.type": "task"})
    assert [r["task"] for r in rows] == [{"status": "open"}] * 5
    assert rows[0]["createdAt"] == at and rows[0]["modifiedAt"] == at
    gets = [p for v, p, _ in fx.calls if v == "GET"]
    assert gets.count("/v1/spaces/s1/types") == 1
    assert gets.count("/v1/spaces/s1/types/bafyTASK/properties") == 1


def _gone(fx, states):
    """`fx` with the answer of the server for an id that the catalog
    does not list: 410 for a deleted definition, 404 for one it does
    not know or has not synced yet. `states`: {id: 410 | 404}.
    """
    def routed(name, payload):
        out = fx(name, payload)
        path = payload["url"].removeprefix("http://any").partition("?")[0]
        code = states.get(path.rsplit("/", 1)[-1])
        if name == "http.get" and code and "/properties" not in path:
            out = {"status": code, "headers": {}, "body": json.dumps(
                {"error": {"code": "object.deleted" if code == 410 else "type.not_found"}})}
        return out
    routed.calls, routed.urls = fx.calls, fx.urls
    return routed


def test_rows_of_a_deleted_definition_reload_the_catalog_once(capsys):
    # BOB-202: a deleted type leaves its id and its values on its
    # objects, and no reload brings the definition back. A page of N
    # such rows reloads the catalog once; the rows pass with the raw id.
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": f"o{i}", "any": {"name": "Old", "type": "bafyGONE"},
         "bafyGONE": {"bafyP": "red"}} for i in range(5)] + [
        {"id": "o9", "any": {"name": "Ship", "type": "bafyTASK"},
         "bafyTASK": {"bafySTATUS": "open"}}]}})
    c = client(_gone(fx, {"bafyGONE": 410}))
    rows = c.query_objects("s1")
    assert [r["bafyGONE"] for r in rows[:5]] == [{"bafyP": "red"}] * 5
    assert rows[0]["any"]["type"] == "bafyGONE"
    assert rows[5]["task"] == {"status": "open"}
    gets = [p for v, p, _ in fx.calls if v == "GET"]
    assert gets.count("/v1/spaces/s1/types") == 2      # the load + ONE reload
    assert gets.count("/v1/spaces/s1/types/bafyTASK/properties") == 1
    c.query_objects("s1")                              # the next page: one more
    gets = [p for v, p, _ in fx.calls if v == "GET"]
    assert gets.count("/v1/spaces/s1/types") == 3
    assert gets.count("/v1/spaces/s1/types/bafyGONE") == 1   # asked once in the run
    # one note for the space and the run: the count, the question for
    # the user and the call that finds the objects — and no id
    note = capsys.readouterr().out
    assert note.count("note: ") == 1
    assert note.startswith("note: 5 of these rows have a type or a collection that was DELETED")
    assert "c.undefined_objects(s)" in note and "bafy" not in note


def test_a_definition_that_is_not_synced_yet_gets_no_advice_to_delete(capsys):
    # 404: the server does not have the definition yet. The note says
    # so and names no delete; a deleted collection on another row gets
    # its own note.
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": "o1", "any": {"name": "A", "type": "bafyLATE"}, "bafyLATE": {"bafyP": 1}},
        {"id": "o2", "any": {"name": "B", "type": "bafyLATE"}, "bafyLATE": {"bafyP": 2}},
        {"id": "o3", "any": {"name": "C", "type": "bafyTASK", "collections": ["bafyDEAD"]},
         "bafyDEAD": {"bafyQ": 1}}]}})
    c = client(_gone(fx, {"bafyLATE": 404, "bafyDEAD": 410}))
    c.query_objects("s1")
    c.query_objects("s1")
    deleted, unsynced = capsys.readouterr().out.strip().split("\n")
    assert deleted.startswith("note: 1 of these rows") and "DELETED" in deleted
    assert unsynced.startswith("note: 2 of these rows") and "not on this device yet" in unsynced
    assert "do not delete" in unsynced and "undefined_objects" not in unsynced
    gets = [p for v, p, _ in fx.calls if v == "GET"]
    assert "/v1/spaces/s1/types/bafyLATE" in gets
    assert "/v1/spaces/s1/collections/bafyDEAD" in gets     # asked by its kind


def test_a_group_a_row_kept_from_a_collection_it_left_has_no_note(capsys):
    # the group is unknown, the row's own type and collections are not:
    # one reload, nothing to ask the user
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": "o1", "any": {"name": "Ship", "type": "bafyTASK"},
         "bafyTASK": {"bafySTATUS": "open"}, "bafyLEFT": {"bafyP": 1}}]}})
    client(fx).query_objects("s1")
    assert capsys.readouterr().out == ""


def test_undefined_objects_returns_the_objects_of_deleted_definitions_only():
    # unlisted (ADR-010 §8): the ids the note keeps out of the context.
    # bafyLATE is only not synced yet: its objects are not in the list.
    fx = wire(replies={
        "/objects/aggregate": {"records": [{
            "types": [{"id": "bafyGONE", "objects": 2}, {"id": "bafyLATE", "objects": 4}],
            "collections": [{"id": "bafyTAG", "objects": 1}]}]},
        "/objects/query": {"records": [{"id": "o1"}, {"id": "o2"}, {"id": "o3"}]}})
    c = client(_gone(fx, {"bafyGONE": 410, "bafyLATE": 404, "bafyTAG": 410}))
    assert c.undefined_objects("s1") == ["o1", "o2", "o3"]
    posts = [(p, b) for v, p, b in fx.calls if v == "POST"]
    assert posts[0][0].endswith("/objects/aggregate") and "$facet" in posts[0][1]["pipeline"][0]
    assert posts[1][0].endswith("/objects/query")
    assert posts[1][1]["filter"] == {"$or": [{"any.type": {"$in": ["bafyGONE"]}},
                                             {"any.collections": {"$in": ["bafyTAG"]}}]}


def test_undefined_objects_is_empty_when_nothing_is_deleted():
    fx = wire(replies={"/objects/aggregate": {"records": [{
        "types": [{"id": "bafyLATE", "objects": 4}], "collections": []}]}})
    c = client(_gone(fx, {"bafyLATE": 404}))
    assert c.undefined_objects("s1") == []
    assert not [1 for v, p, _ in fx.calls if p.endswith("/objects/query")]


def test_the_chat_group_does_not_reload_the_catalog():
    # BOB-202: the server stamps a chat's unread counters under a root
    # `chat` group that no definition owns — verbatim, no reload.
    chat = {"unreadCount": 2, "unreadMentions": 0}
    fx = wire(replies={**_CAT, "/objects/query": {"records": [
        {"id": f"o{i}", "chat": chat,
         "any": {"name": "General", "type": "bafyTASK"},
         "bafyTASK": {"bafySTATUS": "open"}} for i in range(5)]}})
    rows = client(fx).query_objects("s1", filter={"any.type": "task"})
    assert [r["chat"] for r in rows] == [chat] * 5
    gets = [p for v, p, _ in fx.calls if v == "GET"]
    assert gets.count("/v1/spaces/s1/types") == 1
    assert gets.count("/v1/spaces/s1/types/bafyTASK/properties") == 1


def test_chat_counters_filter_and_sort_unresolved():
    fx = wire(replies={**_CAT, "/objects/query": {"records": []}})
    c = client(fx)
    c.query_objects("s1", filter={"chat.unreadCount": {"$gt": 0}},
                    sort=["-chat.unreadCount"])
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert body["filter"] == {"chat.unreadCount": {"$gt": 0}}
    assert body["sort"] == ["-chat.unreadCount"]
    with pytest.raises(ValueError, match="neither a type nor a collection"):
        c.query_objects("s1", filter={"chat.unread": {"$gt": 0}})


def test_unread_chats_says_what_each_unread_belongs_to():
    fx = wire(replies={
        **_CAT,
        "/objects/query": {"records": [
            {"id": "o1", "chat": {"unreadCount": 3, "unreadMentions": 1},
             "any": {"name": "Ship it", "type": "bafyTASK"}},
            {"id": "g1", "chat": {"unreadCount": 2}, "type": {"xkey": "general_chat"},
             "any": {"name": "General", "type": "__type__"}},
            {"id": "mine", "chat": {"unreadCount": 1}, "any": {"name": "General"}}]}})
    c = client(fx)
    c.list_spaces = lambda: [{"id": "s1", "name": "Dev", "status": "active"},
                             {"id": "s2", "name": "Old", "status": "deleted"}]
    g = type(c).unread_chats.__globals__
    g["_ANSWERING"] = ("s1", "mine")
    try:
        rows = c.unread_chats()
    finally:
        g["_ANSWERING"] = None
    assert [{k: v for k, v in r.items() if k != "uri"} for r in rows] == [
        {"id": "o1", "space": "s1", "spaceName": "Dev", "name": "Ship it",
         "type": "task", "unread": 3, "mentions": 1, "reactions": 0},
        {"id": "g1", "space": "s1", "spaceName": "Dev", "name": "General",
         "type": "general_chat", "unread": 2, "mentions": 0, "reactions": 0}]
    queried = [p for v, p, _ in fx.calls if p.endswith("/objects/query")]
    assert queried == ["/v1/spaces/s1/objects/query"]
    # the exported function takes no argument too
    inspect.signature(g["unread_chats"]).bind()
    assert not [p for v, p, _ in fx.calls if "read" in p.rsplit("/", 1)[-1]]


def test_catalog_refreshes_once_on_unknown_type_miss():
    # First /types reply lacks `task`; resolution refreshes the catalog and
    # the wire (stateful) then returns it. Proves refresh-on-miss.
    seen = {"n": 0}

    def fx(name, payload):
        if name in ("config.get", "runtime.get"):
            return {"value": None}
        path = payload["url"].removeprefix("http://any").partition("?")[0]
        if path.endswith("/types"):
            seen["n"] += 1
            types = [] if seen["n"] == 1 else [
                {"id": "bafyTASK", "name": "Task", "xKey": "task"}]
            return {"status": 200, "headers": {}, "body": json.dumps({"types": types})}
        if path.endswith("/objects"):
            return {"status": 200, "headers": {}, "body": json.dumps({"objectId": "o9"})}
        return {"status": 200, "headers": {}, "body": "{}"}

    c = load(fx)["_Client"]("http://any")
    c.create_object("s1", {"type": "task"})   # miss then hit
    assert seen["n"] == 2


def test_create_dataset_patches_drifted_multifield_text():
    # SYN-179: a draft whose search.text names more fields than the
    # existing def is drift — ensure PATCHes the array leaf back
    fx = wire(replies={
        "/types/mb/datasets": {"datasets": [
            {"id": "d1", "key": "email_messages", "collection": "mb_email_messages",
             "search": {"title": "subject", "text": "body",
                        "scope": "email"}}]},
        "/types": {"types": [{"id": "mb", "xKey": "mailbox"}]},
    })
    r = client(fx).create_dataset("s1", "mailbox", {
        "key": "email_messages",
        "search": {"title": "subject", "text": ["body", "notes"],
                   "scope": "email"}})
    assert r == {"datasetDefId": "d1", "collection": "mb_email_messages",
                 "created": False, "patched": ["search.text"]}
    verb, path, body = next(c for c in fx.calls if c[0] == "PATCH")
    assert path.endswith("/types/mb/datasets/d1")
    assert body == {"set": {"search.text": ["body", "notes"]}}


def test_create_dataset_adds_the_fields_an_existing_def_lacks():
    # a field the code grew (agent_turns.context) reaches a space whose
    # store predates it; stamps and present fields are left alone
    fx = wire(replies={
        "/types/lg/datasets": {"datasets": [
            {"id": "d1", "key": "agent_turns", "collection": "lg_agent_turns",
             "fields": [{"key": "userText", "kind": "string"}]}]},
        "/types": {"types": [{"id": "lg", "xKey": "agent_log"}]},
        "/fields": {"fieldDefId": "f9"},
    })
    r = client(fx).create_dataset("s1", "agent_log", {
        "key": "agent_turns",
        "fields": [{"key": "userText", "kind": "string"},
                   {"key": "context", "kind": "string"},
                   {"key": "createdAt", "stamp": "createTime"}]})
    assert r["fieldsAdded"] == ["context"]
    posts = [(p, b) for v, p, b in fx.calls if v == "POST"]
    assert posts == [("/v1/spaces/s1/types/lg/datasets/d1/fields",
                      {"key": "context", "kind": "string"})]
    # a server refusing the add leaves the store usable — reported, not raised
    base = wire(replies={
        "/types/lg/datasets": {"datasets": [
            {"id": "d1", "key": "agent_turns", "collection": "lg_agent_turns",
             "fields": []}]},
        "/types": {"types": [{"id": "lg", "xKey": "agent_log"}]}})

    def refusing(name, payload):
        if payload.get("url", "").endswith("/fields"):
            return {"status": 404, "headers": {}, "body": "{}"}
        return base(name, payload)
    r = client(refusing).create_dataset("s1", "agent_log", {
        "key": "agent_turns", "fields": [{"key": "context", "kind": "string"}]})
    assert r["collection"] == "lg_agent_turns" and r["fieldsFailed"][0].startswith("context:")


def test_create_dataset_single_element_text_array_is_not_drift():
    # The server stores a one-key array as the bare string; a draft
    # saying ["body"] against a stored "body" must NOT patch
    fx = wire(replies={
        "/types/mb/datasets": {"datasets": [
            {"id": "d1", "key": "email_messages", "collection": "mb_email_messages",
             "search": {"title": "subject", "text": "body",
                        "scope": "email"}}]},
        "/types": {"types": [{"id": "mb", "xKey": "mailbox"}]},
    })
    r = client(fx).create_dataset("s1", "mailbox", {
        "key": "email_messages",
        "search": {"title": "subject", "text": ["body"],
                   "scope": "email"}})
    assert r == {"datasetDefId": "d1", "collection": "mb_email_messages",
                 "created": False}
    assert not [c for c in fx.calls if c[0] == "PATCH"]


def test_create_dataset_module_part_gives_the_type_a_body():
    # an editor part (ADR-027 §3): declared under `body` unless the type
    # already holds editor_blocks; no key on a module dataset, so it is
    # the canonical collection; `shared` is records-only (any v0.3.0)
    fx = wire(replies={"/types": {"types": [{"id": "pr", "xKey": "program"}]},
                       "/types/pr/datasets": {"datasets": [
                           {"id": "d1", "key": "editor_blocks", "collection": "editor_blocks",
                            "module": "editor"}]}})
    r = client(fx).create_dataset("s1", "program", {"module": "editor"})
    assert r == {"datasetDefId": "d1", "collection": "editor_blocks", "created": False}
    assert not [c for c in fx.calls if c[0] == "POST"]
    fx = wire(replies={"/types": {"types": [{"id": "pr", "xKey": "program"}]},
                       "/parts": {"partId": "p1"}})
    client(fx).create_dataset("s1", "program", {"module": "editor"})
    part = next(b for v, p, b in fx.calls if p.endswith("/parts"))
    assert part == {"key": "body", "datasets": [{"module": "editor"}]}
    with pytest.raises(ValueError, match="shared"):
        client(fx).create_dataset("s1", "program", {"module": "editor", "shared": True})


def test_create_dataset_declares_one_part_per_store():
    # a missing store is declared as a part with the dataset inline
    # under the same key; the collection is read back off the listing
    # (ADR-027 §2) — never composed
    seen = {"n": 0}

    def fx(name, payload):
        if name in ("config.get", "runtime.get"):
            return {"value": None}
        path = payload["url"].removeprefix("http://any").partition("?")[0]
        fx.calls.append((name.removeprefix("http.").upper(), path, payload.get("json")))
        if path.endswith("/types"):
            reply = {"types": [{"id": "mb", "xKey": "mailbox"}]}
        elif path.endswith("/types/mb/datasets"):
            seen["n"] += 1
            reply = {"datasets": [] if seen["n"] == 1 else [
                {"id": "d9", "key": "email_messages", "collection": "mb_email_messages",
                 "module": "records", "partId": "prt1"}]}
        elif path.endswith("/parts"):
            reply = {"partId": "prt1"}
        else:
            reply = {}
        return {"status": 200, "headers": {}, "body": json.dumps(reply)}
    fx.calls = []
    c = load(fx)["_Client"]("http://any")
    draft = {"key": "email_messages", "idRule": "user",
             "fields": [{"key": "subject", "kind": "string"}]}
    assert c.create_dataset("s1", "mailbox", draft) == {
        "datasetDefId": "d9", "collection": "mb_email_messages", "created": True}
    part = next(b for v, p, b in fx.calls if p.endswith("/parts"))
    assert part == {"key": "email_messages", "datasets": [draft]}
    with pytest.raises(ValueError, match='"name" is not a dataset field'):
        c.create_dataset("s1", "mailbox", {"name": "x"})


def test_turns_chunks_chat_paths():
    # ADR-017: turns/chunks land on the chat's log child (bao/log/v1 of
    # the chat's bundle) via upsert with a client-assigned seq; the
    # agent_log store is ensured lazily (type + datasets pre-exist in
    # this fixture, search leaves matching so nothing is patched)
    fx = wire(replies={
        "/types/lg/datasets": {"datasets": [
            {"id": "d1", "key": "agent_turns", "collection": "lg_agent_turns",
             "search": {"title": "userText", "text": "searchText",
                        "scope": "history"}},
            {"id": "d2", "key": "agent_chunks", "collection": "lg_agent_chunks",
             "search": {"text": "summary", "scope": "history"}}]},
        "/types": {"types": [{"id": "lg", "xKey": "agent_log"}]},
        "/children": {"objectId": "log1"},
        "/bundles": {"bundles": [{"id": "system:general-chat/v1",
                                  "rootId": "chat1", "derived": True}]},
        # the highest id ever written is a TOMBSTONE (content wiped, no
        # seq) — the allocator must still count past it (ADR-017 §2)
        "/query": {"records": [{"id": "00000004",
                                "_deletedAt": {"$date": "2026-09-01T00:00:00Z"}}]},
        "/upsert": {"created": 1, "updated": 0, "skipped": 0},
    })
    c = client(fx)
    r = c.append_turn("s1", "chat1", {"userText": "hi", "replies": ["yo"]})
    assert r == {"recordIds": ["00000005"], "seq": 5}
    # the log child derives under the catalog chat's bundle; the store
    # is addressed by its collection on the wire (ADR-027 §1/§2)
    child = next(p for v, p, b in fx.calls if p.endswith("/children"))
    assert child == "/v1/spaces/s1/bundles/system%3Ageneral-chat%2Fv1/children"
    probe = next(b for v, p, b in fx.calls if p.endswith("/query")
                 and b.get("dataset") == "lg_agent_turns")
    assert probe == {"objectId": "log1", "dataset": "lg_agent_turns",
                     "includeDeleted": True, "sort": ["-id"], "limit": 1}
    c.create_chunk("s1", "chat1", {"level": 1})
    c.chat_send("s1", "chat1", {"text": "yo"})
    turn_up = next(b for v, p, b in fx.calls
                   if p.endswith("/upsert")
                   and b["dataset"] == "lg_agent_turns")
    assert turn_up["objectId"] == "log1"
    rec = turn_up["records"][0]
    assert rec["id"] == "00000005"
    assert rec["fields"]["seq"] == 5
    assert rec["fields"]["searchText"] == "hi yo"
    chunk_up = next(b for v, p, b in fx.calls
                    if p.endswith("/upsert")
                    and b["dataset"] == "lg_agent_chunks")
    assert chunk_up["records"][0]["fields"]["level"] == 1
    assert fx.calls[-1][1] == "/v1/spaces/s1/objects/chat1/chat/messages"


# --- catalog reads ---------------------------------------------------------------

def test_list_types_and_properties_unwrap():
    fx = wire(replies={"/types": {"types": [{"id": "t1"}]},
                       "/types/t1/properties": {"properties": [{"id": "p1"}]}})
    c = client(fx)
    assert c.list_types("s1") == [{"id": "t1"}]
    assert c.list_properties("s1", "t1") == [{"id": "p1", "handle": "p1"}]
    assert [(v, p) for v, p, _ in fx.calls] == [
        ("GET", "/v1/spaces/s1/types"),
        ("GET", "/v1/spaces/s1/types"),   # list_properties owner resolution
        ("GET", "/v1/spaces/s1/collections"),
        ("GET", "/v1/spaces/s1/types/t1/properties")]


def test_list_properties_takes_xkey_and_errors_on_unknown():
    fx = wire(replies=_CAT)
    c = client(fx)
    # xKey resolves to the CID route — the agent never needs the id
    rows = c.list_properties("s1", "task")
    # display order: no xFormat.pos → by name; handle = the slug xKey
    assert [(r["handle"], r["xKey"]) for r in rows] == [
        ("priority", "priority"), ("status", "status")]
    assert any(p.endswith("/types/bafyTASK/properties") for _, p, _ in fx.calls)
    # unknown key errors with the catalog (server would answer 200 [])
    with pytest.raises(ValueError, match='"ghost" is neither a type nor a collection'):
        c.list_properties("s1", "ghost")


def test_add_property_takes_xkey():
    fx = wire(replies={**_CAT, "/types/bafyTASK/properties": {"propId": "p9"}})
    client(fx).add_property("s1", "task", {"name": "Due"})
    verb, path, _ = fx.calls[-1]
    assert (verb, path) == ("POST", "/v1/spaces/s1/types/bafyTASK/properties")


def test_add_property_derives_kind_from_the_slug():
    # any never derives kind from the descriptor; the client does, so a
    # bare slug declares the right storage kind (ADR-027 §4)
    fx = wire(replies={**_CAT, "/types/bafyTASK/properties": {"propId": "p9"}})
    c = client(fx)
    for slug, kind in (("date", "datetime"), ("choice", "array"), ("relation", "array"),
                       ("checkbox", "boolean"), ("currency", "number"),
                       ("money", "object"), ("url", "string")):
        c.add_property("s1", "task", {"name": "P " + slug, "xFormat": {"type": slug}})
        body = fx.calls[-1][2]
        assert body["kind"] == kind, slug
        assert body["xFormat"]["type"] == slug and body["xFormat"]["pos"] == "a0"
    # the old spellings are refused, never silently dropped
    with pytest.raises(ValueError, match='no "format" or "xKind"'):
        c.add_property("s1", "task", {"name": "X", "format": {"type": "date"}})
    with pytest.raises(ValueError, match='meta takes only "index"'):
        c.add_property("s1", "task", {"name": "X", "meta": {"pos": "a0"}})


def test_aggregate_speaks_xkeys_in_records():
    fx = wire(replies={**_CAT, "/objects/aggregate": {"records": [
        {"id": "bafyTASK", "count": 2},
        {"id": "page", "count": 1}]}})
    r = client(fx).aggregate("s1", [{"$group": {"_id": "$any.type",
                                                "count": {"$sum": 1}}}])
    assert r["records"] == [{"id": "task", "count": 2},
                            {"id": "page", "count": 1}]


def test_aggregate_resolves_xkey_field_refs_in_pipeline():
    fx = wire(replies={**_CAT, "/objects/aggregate": {"records": []}})
    client(fx).aggregate("s1", [
        {"$match": {"any.type": "task", "task.priority": {"$gte": 2}}},
        {"$group": {"_id": "$task.status",
                    "avg": {"$avg": "$task.priority"},
                    "n": {"$sum": 1}}},
        {"$sort": {"task.priority": -1, "n": 1}}])
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/aggregate"))
    assert body["pipeline"] == [
        {"$match": {"any.type": "bafyTASK",
                    "bafyTASK.bafyPRIO": {"$gte": 2}}},
        {"$group": {"_id": "$bafyTASK.bafySTATUS",
                    "avg": {"$avg": "$bafyTASK.bafyPRIO"},
                    "n": {"$sum": 1}}},   # int + non-ref strings untouched
        {"$sort": {"bafyTASK.bafyPRIO": -1, "n": 1}}]


def test_aggregate_pipeline_unknown_ref_errors_literals_pass():
    fx = wire(replies=_CAT)
    c = client(fx)
    with pytest.raises(ValueError, match='unknown property "nope" on "task"'):
        c.aggregate("s1", [{"$group": {"_id": "$task.nope"}}])
    with pytest.raises(ValueError, match='"ghost" is neither a type nor a collection'):
        c.aggregate("s1", [{"$match": {"ghost.x": 1}}])
    # value-position literals are never resolved ($literal ambiguity):
    # a $match VALUE that merely looks dotted ships verbatim
    fx2 = wire(replies={**_CAT, "/objects/aggregate": {"records": []}})
    client(fx2).aggregate("s1", [{"$match": {"any.name": "v1.2 release"}}])
    body = next(b for v, p, b in fx2.calls
                if p.endswith("/objects/aggregate"))
    assert body["pipeline"] == [{"$match": {"any.name": "v1.2 release"}}]


def test_backlinks_speaks_xkeys():
    # the link index's edges (ADR-027 §5): a relation value names its
    # property as "type.prop"; a block names its collection and record
    fx = wire(replies={**_CAT, "/objects/o1/backlinks": {
        "object": [
            {"source": {"spaceId": "s1", "objectId": "src", "dataset": "prop",
                        "recordId": "bafySTATUS", "typeId": "bafyTASK"},
             "kind": "relation", "target": {"uri": "any://o/s1/o1"}},
            {"source": {"spaceId": "s1", "objectId": "pg", "dataset": "editor_blocks",
                        "recordId": "blk1"},
             "kind": "link", "target": {"uri": "any://o/s1/o1"}}],
        "parts": [], "truncated": True}})
    assert client(fx).backlinks("s1", "o1") == {
        "object": [
            {"objectId": "src", "kind": "relation", "target": "any://o/s1/o1",
             "prop": "task.status"},
            {"objectId": "pg", "kind": "link", "target": "any://o/s1/o1",
             "dataset": "editor_blocks", "key": "editor_blocks", "recordId": "blk1"}],
        "parts": [], "truncated": True}


def test_links_and_account_wide_backlinks_paths():
    fx = wire(replies={"/objects/o1/links": {"links": [
        {"source": {"spaceId": "s1", "objectId": "o1", "dataset": "chat_messages",
                    "recordId": "m1"}, "kind": "link", "target": {"uri": "any://o/s1/x"}}]},
        "/v1/backlinks": {"spaces": [{"spaceId": "s2", "object": [], "parts": []}]}})
    c = client(fx)
    assert c.links("s1", "o1") == [{"objectId": "o1", "kind": "link",
                                    "target": "any://o/s1/x", "dataset": "chat_messages",
                                    "key": "chat_messages", "recordId": "m1"}]
    assert c.backlinks_everywhere("any://o/s1/o1") == [
        {"spaceId": "s2", "object": [], "parts": []}]
    assert fx.urls[-1] == "/v1/backlinks?target=any%3A%2F%2Fo%2Fs1%2Fo1"
    sid = "bafyreispace0000000000000.abc"
    c.backlinks_everywhere(sid, "o1")                  # (space, id) builds the link
    assert fx.urls[-1] == f"/v1/backlinks?target=any%3A%2F%2Fo%2F{sid}%2Fo1"
    with pytest.raises(ValueError, match=r"any://o/<spaceId>/<objectId> — or \(space"):
        c.backlinks_everywhere("o1")                   # a bare id: the signature, not a 400


# --- markdown ---------------------------------------------------------------------

def test_edit_markdown_wire_shape():
    fx = wire(replies={"/editor/editor_blocks/markdown": {"updated": 1, "unchanged": 4}})
    r = client(fx).edit_markdown("s1", "o1", [
        {"oldText": "- [ ] Buy milk", "newText": "- [x] Buy milk"}])
    verb, path, body = fx.calls[-1]
    assert (verb, path) == ("PATCH",
                            "/v1/spaces/s1/objects/o1/editor/editor_blocks/markdown")
    assert body == {"edits": [{"oldText": "- [ ] Buy milk",
                               "newText": "- [x] Buy milk"}]}
    assert r == {"updated": 1, "unchanged": 4}


def test_markdown_roundtrip_uses_content_key():
    # o1 is a `page`: the routes name the shared editor collection
    # (ADR-029 §3); one object read decides the body gate
    fx = wire(replies={"/editor/editor_blocks/markdown": {"content": "# hi"},
                       "/objects/query": {"records": [
                           {"id": "o1", "any": {"type": "page"}}]}})
    c = client(fx)
    assert c.get_markdown("s1", "o1") == "# hi"
    c.put_markdown("s1", "o1", "# bye")
    c.append_markdown("s1", "o1", "\n## more")
    assert [x for x in fx.calls if not x[1].endswith("/objects/query")] == [
        ("GET", "/v1/spaces/s1/objects/o1/editor/editor_blocks/markdown", None),
        ("PUT", "/v1/spaces/s1/objects/o1/editor/editor_blocks/markdown",
         {"content": "# bye"}),
        ("POST", "/v1/spaces/s1/objects/o1/editor/editor_blocks/markdown/append",
         {"content": "\n## more"})]
    # one object read decided both writes pass the body gate
    assert [p for _, p, _ in fx.calls].count("/v1/spaces/s1/objects/query") == 1


# --- outgoing link shape (ADR-010 §8 amendment 2026-09-09) --------------------

SPACES = {"/v1/spaces": {"spaces": [
    {"id": SID, "name": "ta", "status": "active"}]}}


def test_markdown_writers_warn_on_a_space_name_in_a_link(capsys):
    fx = wire(replies={**SPACES,
                       "/objects/query": {"records": [
                           {"id": "o1", "any": {"type": "page"}}]},
                       "/markdown": {"inserted": 1}})
    c = client(fx)
    r = c.put_markdown("s1", "o1", "[x.docx](any://f/ta/2yp2VRDcFqu)")
    assert r["inserted"] == 1
    assert r["warnings"] == [
        'any://f/ta/2yp2VRDcFqu: "ta" is a space NAME — the space segment '
        f"of a link is its id: any://f/{SID}/2yp2VRDcFqu"]
    # the body shipped verbatim — no rewrite
    put = next(b for v, p, b in fx.calls if v == "PUT")
    assert put == {"content": "[x.docx](any://f/ta/2yp2VRDcFqu)"}
    # and the warning also reaches the cell digest as a printed line
    assert capsys.readouterr().out.startswith("warning: any://f/ta/")


def test_markdown_writers_warn_on_a_missing_space_segment():
    fx = wire(replies={"/objects/query": {"records": [
                           {"id": "o1", "any": {"type": "page"}}]},
                       "/append": {"inserted": 1}})
    c = client(fx)
    r = c.append_markdown("s1", "o1", "see [Page](any://o/bafyobj1) and "
                          "[again](any://o/bafyobj1)")
    assert r["warnings"] == [
        "any://o/bafyobj1: no space segment — a typed link is any://o/<spaceId>/<id>"]
    r = c.edit_markdown("s1", "o1", [{"oldText": "a", "newText": "[s](any://s)"}])
    assert r["warnings"] == [
        "any://s: no space segment — a typed link is any://s/<spaceId>/<id>"]


def test_link_templates_in_text_pass_silently():
    # skill/doc text shows the shape; it is not a link to judge
    fx = wire(replies={"/objects/query": {"records": [
                           {"id": "o1", "any": {"type": "page"}}]},
                       "/append": {"inserted": 1}})
    r = client(fx).append_markdown(
        "s1", "o1", "write `[Name](any://o/<spaceId>/<objectId>)`, files "
        "any://f/<spaceId>/<fileId>, e.g. any://o/… — but not any://o/bafyobj1")
    assert r["warnings"] == [
        "any://o/bafyobj1: no space segment — a typed link is any://o/<spaceId>/<id>"]


def test_well_shaped_and_legacy_links_pass_silently():
    fx = wire(replies={**SPACES,
                       "/objects/query": {"records": [
                           {"id": "o1", "any": {"type": "page"}}]},
                       "/markdown": {"inserted": 1}})
    c = client(fx)
    body = (f"[a](any://o/{SID}/bafyobj1) ![i](any://f/{SID}/fid?w=1) "
            f"[m](any://m/{SID}/ident) [sp](any://s/{SID}) "
            "legacy any://bafyobj1 and any://bafyspace0000000000000000.x/bafyobj1 "
            "and [rec](any://o/" + SID + "/o/editor_blocks/b1)")
    assert c.put_markdown("s1", "o1", body) == {"inserted": 1}
    assert not any(p == "/v1/spaces" for _, p, _ in fx.calls)   # no catalog fetch


def test_unknown_non_id_space_segment_warns_without_a_name():
    fx = wire(replies={**SPACES, "/objects/query": {"records": [
        {"id": "o1", "any": {"type": "page"}}]}})
    c = client(fx)
    r = c.put_markdown("s1", "o1", "[f](any://f/nope/fid)")
    assert r["warnings"] == [
        'any://f/nope/fid: "nope" is not a space id — a typed link is any://f/<spaceId>/…']


def test_chat_send_warns_on_text_and_attachment_links_but_still_sends():
    fx = wire(replies={**SPACES, "/messages": {"id": "m1"}})
    c = client(fx)
    r = c.chat_send("s1", "chat1", {
        "text": "here: [x.docx](any://f/ta/2yp2VRDcFqu)",
        "attachments": {"a0": {"type": "link", "link": "any://o/bafyobj1"},
                        "a1": {"type": "link", "link": f"any://o/{SID}/bafyobj1"}}})
    assert r["id"] == "m1"
    assert r["warnings"] == [
        'any://f/ta/2yp2VRDcFqu: "ta" is a space NAME — the space segment '
        f"of a link is its id: any://f/{SID}/2yp2VRDcFqu",
        "any://o/bafyobj1: no space segment — a typed link is any://o/<spaceId>/<id>"]
    sent = next(b for v, p, b in fx.calls if p.endswith("/messages"))
    assert "warnings" not in sent and sent["text"].endswith("2yp2VRDcFqu)")


# --- search / backlinks -------------------------------------------------------------

def test_search_returns_full_envelope_and_optional_fields():
    envelope = {"hits": [], "mode": "hybrid", "vectorStatus": "used"}
    fx = wire(replies={"/search": envelope})
    c = client(fx)
    assert c.search("s1", "q", scopes=["agent"], limit=3, mode="hybrid") == envelope
    c.search("s1", "q")
    assert fx.calls[0][2] == {"query": "q", "scopes": ["agent"], "limit": 3,
                              "mode": "hybrid"}
    assert fx.calls[1][2] == {"query": "q"}   # unset opts stay off the wire


def test_search_options_ride_the_wire():
    fx = wire(replies={**_CAT, "/search": {"hits": [], "mode": "fts"}})
    client(fx).search("s1", "ship", mode="fts", require=['"due soon"', "pri*"],
                      exclude="draft", passages=3, max_data=-1,
                      filter={"any.type": "task", "task.status": "open"})
    body = next(b for v, p, b in fx.calls if p.endswith("/search"))
    assert body == {
        "query": "ship", "mode": "fts",
        "require": ['"due soon"', "pri*"], "exclude": ["draft"],
        "passages": 3, "maxData": -1,
        # the filter is the query_objects grammar, resolved to server ids
        "filter": {"any.type": "bafyTASK", "bafyTASK.bafySTATUS": "open"}}


def test_search_zero_options_stay_off_the_wire():
    fx = wire(replies={"/search": {"hits": []}})
    client(fx).search("s1", "q", require=[], exclude=[], passages=0, filter={})
    assert fx.calls[0][2] == {"query": "q"}


def test_search_reply_keeps_truncated_match_and_passages():
    reply = {"hits": [{"objectId": "o1", "match": "prefix", "score": 1.0,
                       "passages": [{"chunk": 2, "data": "x", "score": 0.5}]}],
             "mode": "title", "truncated": True, "vectorStatus": "skipped"}
    fx = wire(replies={"/search": reply})
    r = client(fx).search("s1", "q", enrich=False)
    assert r["truncated"] is True and r["vectorStatus"] == "skipped"
    assert r["hits"][0]["match"] == "prefix"
    assert r["hits"][0]["passages"][0]["chunk"] == 2


def test_search_refuses_a_bad_option_before_any_call():
    fx = wire(replies={**_CAT, "/search": {"hits": []}})
    c = client(fx)
    for kw in ({"require": [1]}, {"exclude": {"a": 1}}, {"passages": 11},
               {"passages": "2"}, {"max_data": "all"}):
        with pytest.raises(ValueError, match="search:"):
            c.search("s1", "q", **kw)
    with pytest.raises(ValueError, match='type "unicorn" doesn.t exist'):
        c.search("s1", "q", filter={"any.type": "unicorn"})
    assert not any(p.endswith("/search") for v, p, b in fx.calls)


def test_search_enriches_hits_with_title_and_type():
    fx = wire(replies={
        "/search": {"hits": [
            {"objectId": "o1", "data": "game", "dataset": "prop", "score": 0.3},
            {"objectId": "o2", "data": "soul", "dataset": "editor_blocks",
             "score": 0.1}], "mode": "hybrid"},
        "/objects/query": {"records": [
            {"id": "o1", "any": {"name": "Game", "type": "ty_game"}},
            {"id": "o2", "any": {"name": "_soul", "type": "agent_skill"}}]},
        "/types": {"types": [{"id": "ty_game", "name": "Game"},
                             {"id": "agent_skill", "name": "Agent Skill"}]}})
    hits = client(fx).search("s1", "game")["hits"]
    # `type` is the ONE type's display name
    assert (hits[0]["title"], hits[0]["type"]) == ("Game", "Game")
    assert (hits[1]["title"], hits[1]["type"]) == ("_soul", "Agent Skill")
    # every hit names its store key next to the collection
    assert hits[1]["key"] == "editor_blocks"
    # one batch resolution over both ids, not a lookup per hit
    resolves = [b for v, p, b in fx.calls if p.endswith("/objects/query")]
    assert len(resolves) == 1
    assert set(resolves[0]["filter"]["id"]["$in"]) == {"o1", "o2"}


def test_search_prop_hits_gain_type_prop_xkey():
    fx = wire(replies={
        "/search": {"hits": [
            {"objectId": "o1", "data": "open", "dataset": "prop",
             "recordId": "bafySTATUS", "score": 0.3},
            {"objectId": "o1", "data": "Ship", "dataset": "prop",
             "recordId": "name", "score": 0.2}], "mode": "hybrid"},
        "/objects/query": {"records": [
            {"id": "o1", "any": {"name": "Ship",
                                 "type": "bafyTASK"}}]},
        **_CAT})
    hits = client(fx).search("s1", "open")["hits"]
    assert hits[0]["prop"] == "task.status"   # propId resolved via the catalog
    assert "prop" not in hits[1]              # builtin name recordId untouched


def test_search_enrich_false_skips_the_extra_query():
    fx = wire(replies={"/search": {"hits": [
        {"objectId": "o1", "dataset": "bafyreibrain0000000000000_agent_memory_items"}]}})
    hits = client(fx).search("s1", "q", enrich=False)["hits"]
    assert [p for v, p, _ in fx.calls] == ["/v1/spaces/s1/search"]
    # a namespaced collection reads back as its store key
    assert hits[0]["key"] == "agent_memory_items"


def test_backlinks_unwraps_and_null_degrades_to_empty():
    fx = wire(replies={"/backlinks": {"object": None, "parts": None}})
    assert client(fx).backlinks("s1", "o1") == {"object": [], "parts": []}
    assert fx.calls == [("GET", "/v1/spaces/s1/objects/o1/backlinks", None)]


# --- agent memory ---------------------------------------------------------------------

_BRAIN_ICON = ('icon:v2:{"assignment":{"kind":"pack","ref":{"packId":'
               '"io.anyproto.lucide","glyphId":"brain"}},"color":"grey"}')


def _brain_wire():
    # agent_brain store pre-exists (type + datasets with matching
    # search leaves), brain child derives to brain1
    return {
        "/types/br/datasets": {"datasets": [
            {"id": "d1", "key": "agent_memory_items",
             "collection": "br_agent_memory_items",
             "search": {"title": "context", "text": "body",
                        "scope": "agent"}},
            {"id": "d2", "key": "agent_job_state", "collection": "br_agent_job_state"},
            {"id": "d3", "key": "agent_roi_injections",
             "collection": "br_agent_roi_injections"}]},
        "/types": {"types": [{"id": "br", "xKey": "agent_brain",
                              "iconCid": "icon:v2:{}"}]},
        "/children": {"objectId": "brain1"},
        "/modify": {"recordIds": ["m1"]},
    }


def test_memory_verbs_and_paths():
    fx = wire(replies=_brain_wire())
    c = client(fx, bao="s1")            # the runtime-wired memory home
    assert c.get_brain() == {"objectId": "brain1"}
    c.create_memory({"category": "fact", "context": "x"})
    c.evolve_memory("m1", {"accessCount": 2})
    c.delete_memory("m1")
    create = next(b for v, p, b in fx.calls if p.endswith("/modify"))
    assert create["objectId"] == "brain1"
    # the store key resolves to the brain's collection (ADR-027 §2)
    assert create["dataset"] == "br_agent_memory_items"
    assert create["records"][0]["id"] == ""      # auto-derived item id
    assert create["records"][0]["upsert"] is True
    set_fields = {op["path"]: op["value"]
                  for op in create["records"][0]["ops"]}
    # required + the scoring defaults (ADR-017: validation and
    # defaults are client-side now)
    assert set_fields["category"] == "fact"
    assert set_fields["confidence"] == 5 and set_fields["salience"] == 10
    assert set_fields["importance"] == 5 and set_fields["accessCount"] == 0
    assert "validFrom" in set_fields
    assert set_fields["validFrom"] == {"$date": 1787673600000}   # instant(now())
    evolve = [b for v, p, b in fx.calls if p.endswith("/modify")][1]
    assert evolve["records"][0]["id"] == "m1"
    assert "upsert" not in evolve["records"][0]
    assert fx.calls[-1][1] == "/v1/spaces/s1/delete-records"
    assert fx.calls[-1][2]["recordIds"] == ["m1"]
    assert fx.calls[-1][2]["dataset"] == "br_agent_memory_items"
    # every memory call went to the bao space — the only home (ADR-017 §0)
    assert all(p.startswith("/v1/spaces/s1/") for _, p, _ in fx.calls
               if p != "/v1/catalog")


def _brain_calls(fx):
    return [(v, p, b) for v, p, b in fx.calls
            if p.endswith("/types/br") or p.endswith("/types/t1")
            or p.endswith("/collections/setup") or p.endswith("/set/any")]


def _memory_sets(fx):
    create = next(b for v, p, b in fx.calls if p.endswith("/modify"))
    return {op["path"]: op["value"] for op in create["records"][0]["ops"]}


def test_memory_chat_id_defaults_to_the_answering_chat():
    # the loop binds the chat it answers in; a memory saved from that
    # turn carries it. Nothing bound (a cron sweep) → no chatId at all;
    # an explicit chatId (extraction's scanned chat) wins.
    fx = wire(replies=_brain_wire())
    g = load(fx)
    c = g["_Client"]("http://any", "s1")
    c.create_memory({"category": "fact", "context": "x"})
    assert "chatId" not in _memory_sets(fx)
    fx = wire(replies=_brain_wire())
    g = load(fx)
    g["_answering_in"]("s1", "chat9")
    c = g["_Client"]("http://any", "s1")
    c.create_memory({"category": "fact", "context": "x"})
    assert _memory_sets(fx)["chatId"] == "chat9"
    fx = wire(replies=_brain_wire())
    g = load(fx)
    g["_answering_in"]("s1", "chat9")
    c = g["_Client"]("http://any", "s1")
    c.create_memory({"category": "fact", "context": "x", "chatId": "chat2"})
    assert _memory_sets(fx)["chatId"] == "chat2"


def test_brain_type_listed_row_is_left_alone():
    # ADR-027 §2: the brain is a LISTED store. A row already listed
    # gets no PATCH, no collections-app setup and no name write.
    fx = wire(replies=_brain_wire())
    c = client(fx, bao="s1")
    assert c.get_brain() == {"objectId": "brain1"}
    assert _brain_calls(fx) == []


def test_brain_type_hidden_row_is_healed_and_named():
    # a row an older writer minted hidden and iconless: healed with one
    # PATCH per leaf (the icon, then `hidden`), the collections app set
    # up (a listed type is invisible without it, ADR-027 §5) and the
    # brain object named — once per run
    replies = _brain_wire()
    replies["/types"] = {"types": [{"id": "br", "xKey": "agent_brain",
                                    "hidden": True}]}
    fx = wire(replies=replies)
    c = client(fx, bao="s1")
    assert c.get_brain() == {"objectId": "brain1"}
    assert c.get_brain() == {"objectId": "brain1"}
    assert _brain_calls(fx) == [
        ("PATCH", "/v1/spaces/s1/types/br", {"iconCid": _BRAIN_ICON}),
        ("PATCH", "/v1/spaces/s1/types/br", {"hidden": False}),
        ("POST", "/v1/catalog/collections/setup", {"spaceId": "s1"}),
        ("POST", "/v1/spaces/s1/properties/brain1/set/any",
         {"patch": {"name": "Agent Brain"}})]


def test_brain_type_is_minted_listed_and_named():
    # a fresh account: the type is minted WITHOUT `hidden` and the
    # derived brain object gets its name
    replies = _brain_wire()
    replies["/types"] = {"types": [], "typeId": "t1"}
    replies["/types/t1/datasets"] = replies.pop("/types/br/datasets")
    inner = wire(replies=replies)

    def fx(name, payload):   # the listing shows the row once minted
        r = inner(name, payload)
        if name == "http.post" and payload["url"].endswith("/types"):
            replies["/types"]["types"].append(
                {"id": "t1", "xKey": "agent_brain", "name": "Agent Brain"})
        return r
    fx.calls, fx.urls = inner.calls, inner.urls
    c = client(fx, bao="s1")
    assert c.get_brain() == {"objectId": "brain1"}
    mint = next(b for v, p, b in fx.calls
                if v == "POST" and p == "/v1/spaces/s1/types")
    assert mint == {"name": "Agent Brain", "xKey": "agent_brain",
                    "iconCid": _BRAIN_ICON}
    assert ("POST", "/v1/spaces/s1/properties/brain1/set/any",
            {"patch": {"name": "Agent Brain"}}) in fx.calls
    assert not any(p.endswith("/types/t1") for v, p, _ in fx.calls)   # no heal


def test_memory_has_one_home():
    # no bao space wired (a run without one): the verbs refuse loudly
    # instead of picking a space; the harness bundle cannot be
    # installed from the guest — that was the model's "repair" that put
    # a brain into a user space (ADR-017 §0)
    fx = wire(replies=_brain_wire())
    c = client(fx)
    with pytest.raises(ValueError, match="no bao space wired"):
        c.get_brain()
    with pytest.raises(ValueError, match="no bao space wired"):
        c.create_memory({"category": "fact", "context": "x"})
    with pytest.raises(ValueError, match="harness bundle"):
        c.ensure_bundle("s2", "bao/v1")
    assert fx.calls == []
    # the module reads the home off the runtime; absent = memory off
    g = load(wire(config={"any.base_url": "http://any", "bao.space": "s1"}))
    assert g["bao_space"]() == "s1"
    g = load(wire(config={"any.base_url": "http://any"}))
    with pytest.raises(ValueError, match="no bao space wired"):
        g["bao_space"]()


def test_memory_validation_is_client_side():
    fx = wire(replies=_brain_wire())
    c = client(fx, bao="s1")
    err = load(wire())["AnyError"]  # class identity differs per load
    with pytest.raises(Exception, match="category required"):
        c.create_memory({"context": "x"})
    with pytest.raises(Exception, match="unknown memory fields"):
        c.create_memory({"category": "fact", "context": "x",
                         "embeddingRef": "nope"})
    with pytest.raises(Exception, match="not evolvable"):
        c.evolve_memory("m1", {"category": "flip"})
    with pytest.raises(Exception, match="confidence"):
        c.create_memory({"category": "fact", "context": "x",
                         "confidence": 11})
    assert err  # silence unused warning


# --- spaces & ui context ---------------------------------------------------------


def test_list_spaces_unwraps():
    fx = wire(replies={"/v1/spaces": {"spaces": [{"id": "sp1", "name": "bao",
                                                  "status": "active"}]}})
    assert client(fx).list_spaces() == [{"id": "sp1", "name": "bao",
                                         "status": "active"}]


def test_create_space_installs_the_derived_general_chat():
    # the POST is followed by the catalog's general-chat setup (ADR-027
    # §1), and the reply is the trimmed row + the chat id (no chat id
    # rides the space row)
    fx = wire(replies={
        "/v1/spaces": {"id": "sp9", "name": "AI Startups",
                       "push": {"encKey": "SECRET"}},
        "/catalog/general-chat/setup": _CHAT_SETUP})
    r = client(fx).create_space("AI Startups")
    assert r == {"id": "sp9", "name": "AI Startups", "generalChatId": "chat9"}
    # no spaceType: empty = server default on every vintage
    # ("anytype.space" is rejected since SDK v0.0.10)
    assert fx.calls == [
        ("POST", "/v1/spaces", {"name": "AI Startups"}),
        ("POST", "/v1/catalog/general-chat/setup", {"spaceId": "sp9"}),
    ]
    # description only rides the wire when given
    client(fx).create_space("x", description="d")
    assert fx.calls[-2][2] == {"name": "x", "description": "d"}


# --- collections: tags and supertags (ADR-029 §4) ------------------------------

_COLL = {**_CAT,
         "/collections": {"collections": [
             {"id": "collection", "xKey": "collection", "name": "Collection", "builtIn": True},
             {"id": "miniapp", "xKey": "miniapp", "hidden": True, "builtIn": True},
             {"id": "bin", "xKey": "bin", "hidden": True, "builtIn": True},
             {"id": "bafyRL", "name": "Reading list", "xKey": "reading_list"}]},
         "/collections/bafyRL/properties": {"properties": [
             {"id": "pORD", "name": "Order", "xKey": "order", "kind": "number"}],
             "propId": "pNEW"}}


def test_list_types_and_collections_hide_the_meta_and_builtin_rows():
    fx = wire(replies={**_COLL, "/types": {"types": [
        {"id": "any", "xKey": "any", "builtIn": True},
        {"id": "type", "xKey": "type", "builtIn": True},
        {"id": "collection", "xKey": "collection", "builtIn": True},
        {"id": "page", "xKey": "page", "hidden": True, "builtIn": True},
        {"id": "bafyTASK", "name": "Task", "xKey": "task"}]}})
    c = client(fx)
    # types: the meta rows go, the hidden built-in `page` stays (an
    # object can BE it)
    assert [t["id"] for t in c.list_types("s1")] == ["page", "bafyTASK"]
    # collections: the meta row and miniapp / bin go — reachable by
    # name, never offered as tags
    assert [r["id"] for r in c.list_collections("s1")] == ["bafyRL"]


def test_membership_verbs_resolve_handles_and_route():
    fx = wire(replies={**_COLL, "/objects/query": {"records": [
        {"id": "o1", "any": {"type": "page"}}]}})
    c = client(fx)
    assert c.add_to_collection("s1", "o1", "reading_list") == {}
    assert c.remove_from_collection("s1", "o1", "reading_list") == {}
    assert c.set_type("s1", "o1", "task") == {}
    assert c.trash("s1", "o1") == {}
    assert c.restore("s1", "o1") == {}
    assert [(v, p) for v, p, _ in fx.calls if v in ("POST", "DELETE")] == [
        ("POST", "/v1/spaces/s1/properties/o1/collections/bafyRL"),
        ("DELETE", "/v1/spaces/s1/properties/o1/collections/bafyRL"),
        ("POST", "/v1/spaces/s1/properties/o1/type/bafyTASK"),
        ("POST", "/v1/spaces/s1/properties/o1/collections/bin"),
        ("DELETE", "/v1/spaces/s1/properties/o1/collections/bin")]
    # the wrong kind in a slot is refused with the verb that fits
    with pytest.raises(ValueError, match="is a type, not a collection"):
        c.add_to_collection("s1", "o1", "task")
    with pytest.raises(ValueError, match="is a collection, not a type"):
        c.set_type("s1", "o1", "reading_list")
    with pytest.raises(ValueError, match='collection "ghost" doesn.t exist.*reading_list'):
        c.add_to_collection("s1", "o1", "ghost")


def test_collection_membership_filters_and_column_reads():
    # `any.collections` takes collection xKeys (membership: scalar,
    # $in / $nin / $all); a collection's columns read under its xKey
    fx = wire(replies={**_COLL, "/objects/query": {"records": [
        {"id": "o1", "any": {"name": "Dune", "type": "bafyTASK",
                             "collections": ["bafyRL", "bin"]},
         "bafyRL": {"pORD": 1}}]}})
    c = client(fx)
    [rec] = c.query_objects("s1", filter={"any.collections": "reading_list",
                                          "reading_list.order": {"$lte": 3}},
                            sort=["reading_list.order"])
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert body["filter"] == {"any.collections": "bafyRL", "bafyRL.pORD": {"$lte": 3}}
    assert body["sort"] == ["bafyRL.pORD"]
    assert rec == {"id": "o1", "any": {"name": "Dune", "type": "task",
                                       "collections": ["reading_list", "bin"]},
                   "reading_list": {"order": 1}}
    c.query_objects("s1", filter={"any.collections": {"$nin": ["bin"]},
                                  "any.type": {"$in": ["task", "page"]}})
    body = fx.calls[-1][2]
    assert body["filter"] == {"any.collections": {"$nin": ["bin"]},
                              "any.type": {"$in": ["bafyTASK", "page"]}}


def test_normalize_drops_direct_collections_raw_keeps_it():
    # any v0.7: a row carries the synced `any.directCollections` (ids)
    # beside the derived `any.collections`. A normalized read speaks
    # one list, in xKeys (ADR-029 §2); the raw read keeps the wire row.
    wire_any = {"name": "Dune", "type": "bafyTASK",
                "collections": ["bafyRL"], "directCollections": ["bafyRL"]}
    fx = wire(replies={**_COLL, "/objects/query": {"records": [
        {"id": "o1", "any": dict(wire_any)}]}})
    [rec] = client(fx).query_objects("s1")
    assert rec["any"] == {"name": "Dune", "type": "task",
                          "collections": ["reading_list"]}
    [raw] = client(fx).query_objects("s1", normalize=False)
    assert raw["any"] == wire_any


def test_collection_columns_write_through_the_owner_routes():
    # a supertag's column: written under the collection's group on an
    # object, defined through the collection's own property route
    fx = wire(replies={**_COLL, "/objects/query": {"records": [
        {"id": "o1", "any": {"type": "bafyTASK", "collections": ["bafyRL"]}}]}})
    c = client(fx)
    c.update_object("s1", "o1", {"reading_list": {"order": 2}})
    assert ("POST", "/v1/spaces/s1/properties/o1/set/bafyRL",
            {"patch": {"pORD": 2}}) in fx.calls
    c.add_property("s1", "reading_list", {"name": "Note"})
    assert fx.calls[-1][:2] == ("POST", "/v1/spaces/s1/collections/bafyRL/properties")
    assert [r["handle"] for r in c.list_properties("s1", "reading_list")] == ["order"]
    c.patch_property("s1", "reading_list", "order", set={"name": "Rank"})
    assert fx.calls[-1][:2] == ("PATCH", "/v1/spaces/s1/collections/bafyRL/properties/pORD")
    c.delete_property("s1", "reading_list", "order")
    assert fx.calls[-1][:2] == ("DELETE", "/v1/spaces/s1/collections/bafyRL/properties/pORD")


def test_create_collection_is_the_tag_composite():
    fx = wire(replies={**_COLL, "/collections": {"collections": [], "collectionId": "cNEW"},
                       "/collections/cNEW/properties": {"properties": [], "propId": "pX"},
                       "/types/any/properties": {}})
    c = client(fx)
    r = c.create_collection("s1", {"name": "Reading list",
                                   "properties": [{"name": "Order", "kind": "number"}]})
    assert r == {"collectionId": "cNEW", "xKey": "reading_list", "created": True,
                 "addedProps": {"order": "pX"}}
    posts = [(p, b) for v, p, b in fx.calls if v == "POST"]
    assert posts[0] == ("/v1/spaces/s1/collections", {"name": "Reading list",
                                                      "xKey": "reading_list"})
    assert posts[1][0] == "/v1/spaces/s1/collections/cNEW/properties"
    # no layout, no body part: a collection has no behaviour
    assert not any(p.endswith("/parts") for _, p, _ in fx.calls)
    # one handle namespace: a TYPE's handle is refused on this surface,
    # and a collection's on create_type — each naming the other verb
    fx = wire(replies=_COLL)
    c = client(fx)
    with pytest.raises(ValueError, match='already the handle of the type "Task".*set_type'):
        c.create_collection("s1", {"name": "Task"})
    with pytest.raises(ValueError, match='already the handle of the collection.*add_to_collection'):
        c.create_type("s1", {"name": "Reading list"})
    with pytest.raises(ValueError, match="builtin collection"):
        c.create_collection("s1", {"name": "Bin"})
    assert not [p for v, p, _ in fx.calls if v == "POST"]
    # ensure: an existing collection is reused, missing columns added
    fx = wire(replies=_COLL)
    r = client(fx).create_collection("s1", {"name": "Reading list", "properties": [
        {"name": "Order"}, {"name": "Note"}]})
    assert r == {"collectionId": "bafyRL", "xKey": "reading_list", "created": False,
                 "addedProps": {"note": "pNEW"}}


def test_hydrated_link_stubs_carry_type_and_collections():
    cat = {**_COLL, "/types/bafyTASK/properties": {"properties": [
        {"id": "pREL", "name": "Related", "xKey": "related",
         "xFormat": {"type": "relation", "config": {"multiple": True}}}]}}
    rows = {"/objects/query": {"records": [
        {"id": "o1", "any": {"type": "bafyTASK"}, "bafyTASK": {"pREL": ["any://o2"]}},
        {"id": "o2", "any": {"name": "Dune", "type": "page", "collections": ["bafyRL"]}}]}}
    fx = wire(replies={**cat, **rows})
    recs = client(fx).query_objects("s1", filter={"any.type": "task"})
    assert recs[0]["task"]["related"] == [
        {"id": "o2", "name": "Dune", "type": "page", "collections": ["reading_list"]}]


# --- list_programs (ADR-009 §2: repo browsing) --------------------------------

_PROG_REPLIES = {
    "/types": {"types": [{"id": "bafyPROG", "name": "Program", "xKey": "program"}]},
    "/types/any/properties": _ANY_PROPS,
    "/types/bafyPROG/properties": {"properties": [
        {"id": "bafyNAME", "name": "Name", "xKey": "name"},
        {"id": "bafyVER", "name": "Version", "xKey": "version"},
        {"id": "bafyTOOL", "name": "Any Tool", "xKey": "any_tool"},
        {"id": "bafySUM", "name": "Summary", "xKey": "summary"}]},
    # two of the program collections (ADR-010 §4a); the space has no `plugin`
    "/collections": {"collections": [
        {"id": "bafyCONN", "name": "Connector", "xKey": "connector"},
        {"id": "bafyUI", "name": "any-ui", "xKey": "any_ui"},
        {"id": "bafyMINE", "name": "Mine", "xKey": "mine"}]},
    "/collections/bafyCONN/properties": {"properties": []},
    "/collections/bafyMINE/properties": {"properties": []},
    "/collections/bafyUI/properties": {"properties": [
        {"id": "bafyHID", "name": "Hidden", "xKey": "hidden", "kind": "boolean"}]},
    "/objects/query": {"records": [
        {"id": "p1", "any": {"name": "webSearch", "type": "bafyPROG",
                             "collections": ["bafyCONN", "bafyUI", "bafyMINE"]},
         "bafyUI": {"bafyHID": True},
         "bafyPROG": {"bafyNAME": "webSearch", "bafyVER": "v1",
                      "bafyTOOL": True,
                      "bafySUM": "Web search one-liner."}},
        {"id": "p2", "any": {"name": "helper", "type": "bafyPROG"},
         "bafyPROG": {"bafyNAME": "helper", "bafyVER": "v2",
                      "bafyTOOL": False}}]},
}


def test_list_programs_lists_a_space_sorted():
    # summary is the cached object property (ADR-010 §4) — a program
    # deployed without one just lists with an empty summary
    fx = wire(replies=dict(_PROG_REPLIES))
    rows = client(fx).list_programs("repo1")
    assert rows == [
        {"name": "helper", "version": "v2", "anyTool": False,
         "summary": "", "collections": {}},
        # the program collections it is filed under, with their values;
        # a collection outside the set (`mine`) is not reported
        {"name": "webSearch", "version": "v1", "anyTool": True,
         "summary": "Web search one-liner.",
         "collections": {"connector": {}, "any_ui": {"hidden": True}}}]
    # the object query targeted the requested space with the program
    # filter minus binned objects; a definition's row never matches its
    # members (no marker clause needed — ADR-029 §2)
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert body["filter"] == {"$and": [{"any.type": "bafyPROG"},
                                       {"any.collections": {"$nin": ["bin"]}}]}
    # one round-trip per listing — no per-program dataset reads
    assert not [p for v, p, b in fx.calls if p.endswith("/query")
                and not p.endswith("/objects/query")]


def test_list_programs_tools_only_filters():
    fx = wire(replies=dict(_PROG_REPLIES))
    rows = client(fx).list_programs("repo1", tools_only=True)
    assert [r["name"] for r in rows] == ["webSearch"]


# --- flat module surface (ADR-010 §8) ------------------------------------------

def test_list_devices_is_the_registry_read_with_row_flags():
    # ADR-015 §5: the guest reads the registry — self, the
    # server-computed winners, every registered device — and each row
    # is flagged self / active / bao so bao never joins peer ids by hand
    reg = {"self": "p1", "active": {"bao": "p2"},
           "devices": [{"peerId": "p1", "name": "laptop", "os": "linux", "apps": {"bao": {}}},
                       {"peerId": "p2", "name": "mac", "os": "darwin", "apps": {"bao": {}},
                        "activeClaims": {"bao": {"seq": 3, "at": 1}}},
                       {"peerId": "p3", "name": "phone", "os": "ios", "apps": {}}]}
    fx = wire(replies={"/v1/devices": reg})
    out = client(fx).list_devices()
    assert (out["self"], out["active"]) == ("p1", {"bao": "p2"})
    assert [(r["name"], r["self"], r["active"], r["bao"]) for r in out["devices"]] == [
        ("laptop", True, False, True),
        ("mac", False, True, True),
        ("phone", False, False, False),
    ]
    assert out["devices"][1]["activeClaims"] == {"bao": {"seq": 3, "at": 1}}  # raw fields stay
    assert fx.calls == [("GET", "/v1/devices", None)]


def test_list_devices_flags_survive_a_registry_without_a_claim():
    # no claim holder at all (fresh account, or the winner's row deleted)
    reg = {"self": "p1", "active": {}, "devices": [{"peerId": "p1", "apps": {"bao": {}}}]}
    out = client(wire(replies={"/v1/devices": reg})).list_devices()
    assert out["devices"] == [{"peerId": "p1", "apps": {"bao": {}},
                               "self": True, "active": False, "bao": True}]


def test_dataset_field_helpers_hit_the_field_routes():
    # ADR-017 §1 additive evolution: one field in, one field out, the
    # declaration itself untouched (no PATCH, no re-declare)
    fx = wire(replies={"/types": {"types": [{"id": "mb", "xKey": "mailbox"}]},
                       "/fields": {"fieldDefId": "f9"}})
    c = client(fx)
    assert c.add_dataset_field("s1", "mailbox", "d1", {"key": "notes", "kind": "string",
                                                        "mutableBy": "any"}) == {"fieldDefId": "f9"}
    assert c.remove_dataset_field("s1", "mailbox", "d1", "f9") == {}
    assert [c for c in fx.calls if c[0] != "GET"] == [
        ("POST", "/v1/spaces/s1/types/mb/datasets/d1/fields",
         {"key": "notes", "kind": "string", "mutableBy": "any"}),
        ("DELETE", "/v1/spaces/s1/types/mb/datasets/d1/fields/f9", None),
    ]


def test_dataset_field_helpers_are_private_on_the_flat_surface():
    # the declaration tier stays program plumbing (ADR-010 §1 hides `_`
    # names from the inventory); the device read is public
    g = load(wire())
    assert "_add_dataset_field" in g and "_remove_dataset_field" in g
    assert "add_dataset_field" not in g and "remove_dataset_field" not in g
    assert "fieldDefId" in g["_add_dataset_field"].__doc__
    assert "MANUAL" in g["list_devices"].__doc__


def test_flat_functions_lift_method_docstrings():
    g = load(wire())
    assert "envelope" in g["search"].__doc__       # ONE authored copy, exported
    assert "objectId" in g["create_object"].__doc__


def test_spaceconfig_accepts_id_row_and_ui_context_shapes():
    fx = wire(replies={"/types": {"types": []}},
              config={"any.base_url": "http://any"})
    g = load(fx)
    g["list_types"](SID)                    # bare id string
    g["list_types"]({"id": SID})            # a list_spaces() row
    g["list_types"]({"spaceId": SID})       # currentUserSpace shape
    assert [p for _, p, _ in fx.calls] == [f"/v1/spaces/{SID}/types"] * 3


def test_spaceconfig_misuse_errors_transparently():
    g = load(wire(config={"any.base_url": "http://any"},
                  replies={"/v1/spaces": {"spaces": [
                      {"id": "sp1", "name": "bao", "status": "active"}]}}))
    # query landed in the spaceConfig slot -> resolved as a NAME, fails
    # loud with the space list
    with pytest.raises(ValueError,
                       match='no space named "llm proxy" — spaces: "bao"'):
        g["search"]("llm proxy", "q")
    with pytest.raises(TypeError, match="spaceConfig"):
        g["list_types"](None)


def test_account_level_calls_take_no_spaceconfig():
    fx = wire(replies={"/v1/spaces": {"spaces": []}},
              config={"any.base_url": "http://any"})
    assert load(fx)["list_spaces"]() == []


# --- builtin-group path resolution (A19) ---------------------------------------

def test_any_derived_props_rewrite_to_top_level_keys():
    # the server advertises any.id/any.createdAt but stores them
    # TOP-LEVEL on records — the mapping layer honors the group form
    fx = wire(replies={**_CAT, "/objects/query": {"records": []}})
    client(fx).query_objects("s1", filter={"any.id": "o1"},
                             sort=["-any.createdAt"])
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert body["filter"] == {"id": "o1"}
    assert body["sort"] == ["-createdAt"]


def test_any_synced_props_stay_group_addressed():
    fx = wire(replies={**_CAT, "/objects/query": {"records": []}})
    client(fx).query_objects("s1", filter={"any.name": "README"})
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert body["filter"] == {"any.name": "README"}


def test_unknown_builtin_prop_errors_with_the_catalog():
    fx = wire(replies=_CAT)
    with pytest.raises(ValueError,
                       match='unknown property "bogus" on builtin group "any"'):
        client(fx).query_objects("s1", filter={"any.bogus": 1})
    # `nav` is no group: an unknown head errors with the catalog
    with pytest.raises(ValueError, match='"nav" is neither a type nor a collection'):
        client(fx).query_objects("s1", filter={"nav.parentId": "f1"})
    assert not any(p.endswith("/objects/query") for _, p, _ in fx.calls)


def test_program_group_paths_resolve_like_any_user_type():
    # toolcaller's compose filters {"program.any_tool": True} — `program`
    # is a harness-declared user type (ADR-010 §5), so the path resolves
    # to the space's typeId.propId like any other xKey path
    fx = wire(replies={**_PROG_REPLIES, "/objects/query": {"records": []}})
    client(fx).query_objects("s1", filter={"program.any_tool": True})
    body = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert body["filter"] == {"bafyPROG.bafyTOOL": True}


# --- space-name resolution + row trim (ADR-010 §8 / A20) -----------------------

_SPACES = {"/v1/spaces": {"spaces": [
    {"id": "bafySPdev0000000000000.sfx", "name": "dev", "status": "active",
     "ownRole": "owner", "push": {"encKey": "SECRET"}},
    {"id": "bafySPlib0000000000000.sfx", "name": "library", "status": "active",
     "spaceIndexObjectId": "idx1", "settings": {"k": 1}},
    {"id": "bafySPold0000000000000.sfx", "name": "old", "status": "deleted"}]}}


def test_space_name_resolves_to_id_on_the_wire():
    fx = wire(replies={**_SPACES, "/types": {"types": []}},
              config={"any.base_url": "http://any"})
    g = load(fx)
    g["list_types"]("dev")
    g["list_types"]("LIBRARY")            # casefold-unique match
    paths = [p for _, p, _ in fx.calls]
    assert "/v1/spaces/bafySPdev0000000000000.sfx/types" in paths
    assert "/v1/spaces/bafySPlib0000000000000.sfx/types" in paths
    assert paths.count("/v1/spaces") == 1          # catalog memoized


def test_space_name_unknown_and_inactive_fail_loud():
    fx = wire(replies=_SPACES, config={"any.base_url": "http://any"})
    g = load(fx)
    with pytest.raises(ValueError,
                       match='no space named "devz" — spaces: "dev", "library"'):
        g["list_types"]("devz")
    with pytest.raises(ValueError, match='no space named "old"'):
        g["list_types"]("old")            # deleted spaces don't resolve


def test_space_name_ambiguity_fails_loud():
    fx = wire(replies={"/v1/spaces": {"spaces": [
        {"id": "a.aaaaaaaaaaaaaaaaaaaaaa", "name": "dev", "status": "active"},
        {"id": "b.bbbbbbbbbbbbbbbbbbbbbb", "name": "dev", "status": "active"}]}},
        config={"any.base_url": "http://any"})
    with pytest.raises(ValueError, match="ambiguous"):
        load(fx)["list_types"]("dev")


_H = "abcdefghijklmnopqrstuvwxyz234567abcdefghijklmnopqrstuvwxyz"
_SHORT_SPACES = {"/v1/spaces": {"spaces": [
    {"id": "bafyrei" + ("a3nqg" + _H)[:52] + ".aaaa", "name": "Garden", "status": "active"},
    {"id": "bafyrei" + ("k7mzz" + _H)[:52] + ".bbbb", "name": "gyuur", "status": "active"},
    {"id": "bafyrei" + ("gyuur" + _H)[:52] + ".cccc", "name": "Books", "status": "active"},
    {"id": "bafyrei" + ("x2x2x" + _H)[:52] + ".dddd", "name": "One", "status": "active"},
    {"id": "bafyrei" + ("x2x2x" + _H)[:52] + ".eeee", "name": "Two", "status": "active"},
    {"id": "bafyrei" + ("oldol" + _H)[:52] + ".ffff", "name": "Old", "status": "deleted"}]}}


def test_short_space_id_resolves_against_the_space_list():
    fx = wire(replies={**_SHORT_SPACES, "/types": {"types": []}},
              config={"any.base_url": "http://any"})
    g = load(fx)
    rows = _SHORT_SPACES["/v1/spaces"]["spaces"]
    g["list_types"]("a3nqg")
    g["list_types"]("ref:space/a3nqg")        # a handle that no wall expanded
    g["list_types"]("a3nqgabc")               # a longer start of the same id
    g["list_types"]("gyuur")                  # a name wins over a short id
    paths = [p for _, p, _ in fx.calls if p.endswith("/types")]
    assert paths == [f"/v1/spaces/{rows[0]['id']}/types"] * 3 + [
        f"/v1/spaces/{rows[1]['id']}/types"]
    assert [p for _, p, _ in fx.calls].count("/v1/spaces") == 1


def test_short_space_id_ambiguous_and_unknown_fail_loud():
    fx = wire(replies=_SHORT_SPACES, config={"any.base_url": "http://any"})
    g = load(fx)
    # two spaces with one hash: a short id never tells them apart
    with pytest.raises(ValueError, match=r'short space id "x2x2x" is ambiguous: '
                                         r'"One" \(bafyreix2x2x.*"Two" \(bafyreix2x2x'):
        g["list_types"]("x2x2x")
    with pytest.raises(ValueError, match='no space named "zzzzz"'):
        g["list_types"]("zzzzz")
    with pytest.raises(ValueError, match='no space named "oldol"'):
        g["list_types"]("oldol")              # a deleted space does not resolve
    with pytest.raises(ValueError, match='no space named "a3nq"'):
        g["list_types"]("a3nq")               # four characters: not a short id


def test_id_shaped_spaceconfig_skips_the_catalog():
    fx = wire(replies={"/types": {"types": []}},
              config={"any.base_url": "http://any"})
    load(fx)["list_types"](SID)
    assert [p for _, p, _ in fx.calls] == [f"/v1/spaces/{SID}/types"]


# --- short object ids (ADR-035 §5a, BOB-242) -----------------------------------

_FULL_OID = "bafyrei" + ("a4iso" + _H)[:52]


def load_spans(fx):
    """load(), with a span that records each call's input: what a
    run's chips and refs are read from (ADR-035 §2).
    """
    g = load(fx)
    spans = []

    def span(name=None, kind=None, label=None):
        def wrap(f):
            def run(**named):
                spans.append((name, dict(named)))
                return f(**named)
            return run
        return wrap

    g["span"] = span
    for n, m in list(g["_Client"].__dict__.items()):
        if hasattr(m, "__any_public__"):
            g[n] = g["_export"](n, m)
    return g, spans


def test_a_short_object_id_reaches_the_span_as_the_full_id():
    fx = wire(replies={"/objects/a4iso": {"objectId": _FULL_OID},
                       "/objects/bafyreia4iso": {"objectId": _FULL_OID}},
              config={"any.base_url": "http://any"})
    g, spans = load_spans(fx)
    g["trash"](SID, "a4iso")
    g["trash"](SID, f"any://o/{SID}/a4iso")            # a link with a short id
    g["trash"](SID, "bafyreia4iso")                     # the head with its prefix
    assert [s[1]["object_id"] for s in spans] == [_FULL_OID] * 3
    writes = [p for v, p, _ in fx.calls if v == "POST"]
    assert writes == [f"/v1/spaces/{SID}/properties/{_FULL_OID}/collections/bin"] * 3
    reads = [p for v, p, _ in fx.calls if v == "GET" and "/objects/" in p]
    assert reads == [f"/v1/spaces/{SID}/objects/a4iso",
                     f"/v1/spaces/{SID}/objects/a4iso",
                     f"/v1/spaces/{SID}/objects/bafyreia4iso"]


def test_an_object_link_as_chat_id_is_that_objects_discussion():
    fx = wire(replies={}, config={"any.base_url": "http://any"})
    g, spans = load_spans(fx)
    g["chat_send"](SID, f"any://o/{SID}/{_FULL_OID}", {"text": "hi"})
    assert spans[-1][1]["chat_id"] == _FULL_OID
    assert [p for v, p, _ in fx.calls if v == "POST"] == [
        f"/v1/spaces/{SID}/objects/{_FULL_OID}/chat/messages"]


def test_a_full_object_id_and_other_ids_take_no_read():
    fx = wire(replies={}, config={"any.base_url": "http://any"})
    g, spans = load_spans(fx)
    g["trash"](SID, _FULL_OID)
    g["trash"](SID, "o9")                               # not a short id: as written
    g["trash"](SID, "a4is")                             # four characters: as written
    g["open_in_ui"](SID)                                # no object
    assert [p for v, p, _ in fx.calls if v == "GET" and "/objects/" in p] == []
    assert [s[1]["object_id"] for s in spans[:3]] == [_FULL_OID, "o9", "a4is"]


def test_an_unknown_or_ambiguous_short_object_id_writes_nothing():
    for status, code in ((404, "object.not_found"), (409, "object.ambiguous_id")):
        fx = wire(replies={"/objects/a4iso": {"error": {"code": code, "message": "m"}}},
                  status=status, config={"any.base_url": "http://any"})
        g, spans = load_spans(fx)
        with pytest.raises(g["AnyError"], match=code):
            g["trash"](SID, "a4iso")
        assert spans == [] and [v for v, _, _ in fx.calls] == ["GET"]


def test_space_rows_are_trimmed_push_never_leaks():
    fx = wire(replies=_SPACES, config={"any.base_url": "http://any"})
    g = load(fx)
    rows = g["list_spaces"]()
    assert all("push" not in r and "settings" not in r
               and "spaceIndexObjectId" not in r for r in rows)
    assert rows[0] == {"id": "bafySPdev0000000000000.sfx", "name": "dev",
                       "status": "active", "ownRole": "owner"}
    raw = g["list_spaces"](raw=True)
    assert raw[0]["push"] == {"encKey": "SECRET"}   # escape hatch


def test_get_space_trims_sync_internals():
    fx = wire(replies={"/v1/spaces": {"spaces": []},
                       "/spaces/s1": {"id": "s1", "name": "dev",
                                      "push": {"encKey": "SECRET"},
                                      "spaceIndexObjectId": "idx",
                                      "settings": {"x": 1}}},
              config={"any.base_url": "http://any"})
    r = load(fx)["get_space"]("s1")
    assert r == {"id": "s1", "name": "dev"}


def test_search_types_kwarg_redirects_to_query_objects():
    # A18: the guessed types= kwarg gets the redirect, not a bare TypeError
    g = load(wire(config={"any.base_url": "http://any"}))
    with pytest.raises(TypeError, match="any.type"):
        g["search"](SID, "q", types=["task"])
    with pytest.raises(TypeError, match="filter"):
        g["search"](SID, "q", types=["task"])


def test_open_in_ui_publishes_device_scope_ui_events():
    # the agent→UI navigation directive: ui.* events on the DEVICE bus
    # (user decision 2026-08-19 — never the account's other machines)
    fx = wire(replies={"/v1/events": {"subscribers": 1}})
    c = client(fx)
    assert c.open_in_ui(SID) == {"subscribers": 1}
    c.open_in_ui(SID, "obj1")
    (v1, p1, b1), (v2, p2, b2) = fx.calls
    assert (v1, p1) == ("POST", "/v1/events")
    assert b1 == {"type": "ui.open_space", "scope": "device",
                  "data": {"spaceId": SID, "source": "bao"}}
    assert b2["type"] == "ui.open_object"
    assert b2["data"] == {"spaceId": SID, "objectId": "obj1",
                          "source": "bao"}


# --- ADR-019 §4: bare time literals are refused at the client boundary ---------

def test_dataset_query_refuses_bare_literal_on_stamp_and_datetime_field():
    fx = wire(replies={"/query": {"records": []}})
    c = client(fx)
    with pytest.raises(ValueError, match="createdAt.*instant"):
        c.query("s1", "log1", "agent_turns", filter={"createdAt": {"$gte": 100}})
    with pytest.raises(ValueError, match="validFrom"):
        c.query("s1", "b1", "agent_memory_items",
                filter={"$and": [{"validFrom": {"$lt": "2026-08-01"}}]})
    with pytest.raises(ValueError, match="periodStart"):
        c.query("s1", "log1", "agent_chunks", filter={"periodStart": 5})
    with pytest.raises(ValueError, match="createdAt"):
        c.query("s1", "chat1", "chat_messages", filter={"createdAt": {"$in": [1, 2]}})
    assert fx.calls == []            # nothing reached the wire


_LOG = {
    "/types": {"types": [{"id": "lg", "xKey": "agent_log"}]},
    "/types/lg/datasets": {"datasets": [
        {"id": "d1", "key": "agent_turns", "collection": "lg_agent_turns"}]},
    "/objects/query": {"records": [{"id": "log1", "any": {"type": "lg"}}]},
}


def test_dataset_query_passes_instants_and_unknown_keys():
    fx = wire(replies={**_LOG, "/query": {"records": []}})
    c = client(fx)
    lit = {"$date": 1787673600000}
    c.query("s1", "log1", "agent_turns",
            filter={"createdAt": {"$gte": lit, "$lte": {"$date": "2026-09-01T00:00:00Z"}},
                    "seq": {"$gt": 3}, "lastModifiedAt": {"$gt": 7}})
    assert fx.calls[-1][2]["filter"]["createdAt"]["$gte"] == lit
    c.query("s1", "log1", "agent_turns", filter={"createdAt": {"$exists": True}})
    c.query("s1", "log1", "agent_turns", filter={"createdAt": {"$in": [lit]}})


def test_create_dataset_draft_registers_its_datetime_keys():
    fx = wire(replies={**_CAT, "/types/bafyTASK/datasets": {"datasets": [
                           {"id": "d1", "key": "events", "collection": "bafyTASK_events"}]},
                       "/query": {"records": []}})
    c = client(fx)
    c.create_dataset("s1", "task", {"key": "events", "idRule": "user",
                                    "deleteBy": "anyone",
                                    "fields": [{"key": "at", "kind": "datetime"}]})
    with pytest.raises(ValueError, match='"at"'):
        c.query("s1", "o1", "events", filter={"at": {"$lt": 1}})


def test_objects_query_refuses_bare_literal_on_stamps_and_datetime_props():
    cat = {**_CAT, "/types/bafyTASK/properties": {"properties": [
        {"id": "bafyDUE", "name": "Due", "xKey": "due", "kind": "datetime",
         "xFormat": {"type": "date"}},
        {"id": "bafySTATUS", "name": "Status", "xKey": "status", "kind": "string"}]}}
    fx = wire(replies={**cat, "/objects/query": {"records": []}})
    c = client(fx)
    with pytest.raises(ValueError, match="createdAt"):
        c.query_objects("s1", filter={"any.createdAt": {"$gte": 1756058400}})
    with pytest.raises(ValueError, match="bafyDUE"):
        c.query_objects("s1", filter={"task.due": "2026-08-25"})
    c.query_objects("s1", filter={"task.status": "open",
                                  "task.due": {"$lt": {"$date": 1787673600000}},
                                  "modifiedAt": {"$gte": {"$date": "2026-08-01T00:00:00Z"}}})
    assert fx.calls[-1][2]["filter"]["bafyTASK.bafyDUE"] == {"$lt": {"$date": 1787673600000}}


def test_create_type_posts_property_descriptors_with_a_derived_kind():
    # a slug declared through create_type reaches the wire as xFormat
    # with the kind it implies (ADR-027 §4); hidden/layout ride the
    # type create
    fx = wire(replies={**_CAT, "/types": {"types": [], "typeId": "tNew"},
                       "/types/tNew/properties": {"properties": [], "propId": "p1"}})
    client(fx).create_type("s1", {"name": "Event", "hidden": True, "properties": [
        {"name": "When", "xFormat": {"type": "datetime"}},
        {"name": "Title"}]})
    posted = [b for v, p, b in fx.calls if v == "POST" and p.endswith("/properties")]
    assert posted[0] == {"name": "When", "xKey": "when", "kind": "datetime",
                         "xFormat": {"type": "datetime", "pos": "a0"}}
    assert posted[1] == {"name": "Title", "xKey": "title", "kind": "string",
                         "xFormat": {"pos": "a0"}}
    tpost = next(b for v, p, b in fx.calls if v == "POST" and p.endswith("/types"))
    assert tpost == {"name": "Event", "xKey": "event", "hidden": True}


# --- files (ADR-020 §2) -------------------------------------------------------

REF = {"__blob": "sha256:" + "ab" * 32, "bytes": 11, "mime": "image/png"}


def test_file_content_returns_a_blob_and_parses_refs():
    seen = []

    def fx(name, payload):
        seen.append((name, payload))
        if name in ("config.get", "runtime.get"):
            return {"value": "http://any"}
        assert name == "http.get" and "response" not in payload
        if payload["url"].endswith("/v1/spaces"):
            return {"status": 200, "headers": {}, "body": json.dumps({"spaces": []})}
        return {"status": 200, "headers": {"content-type": "image/png"},
                "body": dict(REF)}

    g = load(fx)
    c = g["_Client"]("http://any")
    # the link alone carries the space
    r = c.file_content("any://f/s-in-uri/file9?variant=thumb")
    assert (r["fileId"], r["mime"], r["size"]) == ("file9", "image/png", 11)
    assert isinstance(r["blob"], g["Blob"]) and r["blob"].sha256 == REF["__blob"]
    assert seen[-1][1]["url"] == "http://any/v1/spaces/s-in-uri/files/file9/content?variant=thumb"
    # (space, bare fileId) → the given space; (space, link) must agree
    c.file_content("s-given", "file9")
    assert seen[-1][1]["url"] == "http://any/v1/spaces/s-given/files/file9/content"
    c.file_content("s-in-uri", "any://f/s-in-uri/file9")
    assert seen[-1][1]["url"] == "http://any/v1/spaces/s-in-uri/files/file9/content"
    with pytest.raises(g["AnyError"]) as e:
        c.file_content("s-given", "any://f/s-in-uri/file9")
    assert e.value.code == "request.invalid_field" and "s-in-uri" in str(e.value)
    # a bare fileId alone, or a non-file link, is a TypeError naming the forms
    n = len(seen)
    with pytest.raises(TypeError, match=r"file_content\(link\)"):
        c.file_content("file9")
    with pytest.raises(TypeError, match="not a file link"):
        c.file_content("s-given", "any://o/s-given/obj")
    # malformed link is refused before any call
    with pytest.raises(g["AnyError"]):
        c.file_content("any://f/onlyone")
    assert len(seen) == n


def test_file_content_text_file_is_still_a_blob():
    # a text/* file comes back as text (ADR-026 §3) — wrapped into a handle
    fx = lambda n, p: {"status": 200, "headers": {"content-type": "text/markdown"},  # noqa: E731
                       "body": "# hi\n"}
    r = load(fx)["_Client"]("http://any").file_content("any://f/s/f1")
    assert r["mime"] == "text/markdown" and r["size"] == 5
    assert r["blob"].text() == "# hi\n"


def test_attach_file_uploads_the_blob_as_the_body():
    seen = []

    def fx(name, payload):
        seen.append((name, payload))
        return {"status": 201, "headers": {},
                "body": json.dumps({"fileId": "f9", "objectId": "o1", "size": 11,
                                    "name": "rosé 1.png", "mime": "image/png"})}

    g = load(fx)
    c = g["_Client"]("http://any")
    b = g["Blob"].from_ref(REF)
    info = c.attach_file("s1", "o1", "rosé 1.png", b)
    assert info["uri"] == "any://f/s1/f9" and info["fileId"] == "f9"
    name, payload = seen[-1]
    assert name == "http.post"
    assert payload["url"] == "http://any/v1/spaces/s1/objects/o1/files?name=ros%C3%A9%201.png"
    assert payload["body"] is b and payload["headers"] == {"Content-Type": "image/png"}
    # bytes are wrapped into a Blob first; an explicit mime wins
    info = c.attach_file("s1", "o1", "a.csv", b"a,b\n", mime="text/csv")
    body = seen[-1][1]["body"]
    assert isinstance(body, g["Blob"]) and body.mime == "text/csv" and body.size == 4
    assert seen[-1][1]["headers"] == {"Content-Type": "text/csv"}
    # a server error is an AnyError
    fx_err = lambda n, p: {"status": 403, "headers": {},  # noqa: E731
                           "body": json.dumps({"error": {"code": "space.read_only",
                                                         "message": "guest"}})}
    g2 = load(fx_err)
    with pytest.raises(g2["AnyError"]) as e:
        g2["_Client"]("http://any").attach_file("s1", "o1", "x", b"1")
    assert e.value.code == "space.read_only"


def test_file_content_error_body_is_decoded():
    def fx(name, payload):
        body = json.dumps({"error": {"code": "file.not_available", "message": "not yet"}})
        return {"status": 409, "headers": {}, "body": body}

    g = load(fx)
    with pytest.raises(g["AnyError"]) as e:
        g["_Client"]("http://any").file_content("s", "f")
    assert e.value.status == 409 and e.value.code == "file.not_available"


def test_list_files_narrows_by_object():
    fx = wire(replies={"/files": {"files": [{"fileId": "f1", "mime": "text/plain"}]}})
    c = client(fx)
    assert c.list_files("s1", "o1") == [{"fileId": "f1", "mime": "text/plain"}]
    assert fx.calls == [("GET", "/v1/spaces/s1/files", None)]
    assert fx.urls == ["/v1/spaces/s1/files?objectId=o1"]


def test_delete_file_takes_a_link_or_space_and_id():
    fx = wire()
    c = client(fx)
    assert c.delete_file("any://f/s-in-uri/f9") == {}
    assert c.delete_file(SID, "f9") == {}
    assert c.delete_file(SID, f"any://f/{SID}/f9") == {}
    deletes = [x for x in fx.calls if x[0] == "DELETE"]
    assert deletes == [("DELETE", "/v1/spaces/s-in-uri/files/f9", None),
                       ("DELETE", f"/v1/spaces/{SID}/files/f9", None),
                       ("DELETE", f"/v1/spaces/{SID}/files/f9", None)]
    # attach_file's FileInfo (with uri) is accepted as the link
    assert c.delete_file({"fileId": "f9", "uri": "any://f/s-in-uri/f9"}) == {}
    assert fx.calls[-1] == ("DELETE", "/v1/spaces/s-in-uri/files/f9", None)
    n = len(fx.calls)
    g = load(wire())
    with pytest.raises(g["AnyError"]) as e:
        g["_Client"]("http://any").delete_file("any://f/onlyone")
    assert e.value.code == "request.invalid_field"
    with pytest.raises(TypeError, match=r"delete_file\(spaceConfig, fileId\)"):
        c.delete_file("f9")
    with pytest.raises(TypeError, match="not a fileId"):
        c.delete_file(SID, "s-in-uri/f9")
    assert len(fx.calls) == n


def test_file_not_available_carries_sync_hint():
    def fx(name, payload):
        body = json.dumps({"error": {"code": "file.not_available", "message": "no bytes"}})
        return {"status": 409, "headers": {}, "body": body}

    g = load(fx)
    with pytest.raises(g["AnyError"]) as e:
        g["_Client"]("http://any").file_content("s", "f")
    assert "not synced" in str(e.value)


def test_list_search_scopes_unions_fixed_and_declared():
    # discovery rows name their OWNERS (the declaring types); every
    # records owner is walked once for its declared scopes
    fx = wire(replies={
        "/v1/spaces/s1/datasets": {"datasets": [
            {"name": "chat_messages", "module": "chat",
             "owners": ["bafyreichat0000000000000000"]},
            {"name": "bafyreimailbox00000000000000_email_messages", "module": "records",
             "owners": ["bafyreimailbox00000000000000"]},
            {"name": "bafyreiagentlog0000000000000_agent_turns", "module": "records",
             "owners": ["bafyreiagentlog0000000000000"]}]},
        "bafyreimailbox00000000000000/datasets": {"datasets": [
            {"key": "email_messages",
             "search": {"title": "subject", "text": ["from", "body"], "scope": "email"}}]},
        "bafyreiagentlog0000000000000/datasets": {"datasets": [
            {"key": "agent_turns", "search": {"text": "text", "scope": "history"}},
            {"key": "agent_chunks", "search": {"text": "summary", "scope": "history"}}]}})
    c = client(fx)
    assert c.list_search_scopes("s1") == ["basic", "chat", "email", "history", "props"]
    # module collections are not walked — one call per records owner
    assert [p for _, p, _ in fx.calls] == [
        "/v1/spaces/s1/datasets",
        "/v1/spaces/s1/types/bafyreiagentlog0000000000000/datasets",
        "/v1/spaces/s1/types/bafyreimailbox00000000000000/datasets"]


# --- apps (ADR-027 §5) ---------------------------------------------------------

# A miniapp bundle (it declares `miniapp`) roots the app's sidebar entry;
# `people` is a building block — no tile — and its v2 bundles supersede
# the v1 type a space set up earlier keeps for life.
_CATALOG = {"usecases": [
    {"id": "wiki", "name": "Wiki", "description": "A tree of pages",
     "bundles": [{"id": "system:wiki/v1", "name": "Wiki", "miniapp": {}}]},
    {"id": "general-chat", "name": "General chat", "description": "The space's chat",
     "bundles": [{"id": "system:general-chat/v1", "name": "General", "miniapp": {},
                  "derived": True}]},
    {"id": "people", "name": "People", "description": "Profiles",
     "bundles": [{"id": "system:profile/v1", "supersedes": ["system:person/v1"]},
                 {"id": "system:person/v2", "supersedes": ["system:person/v1"]}]},
    {"id": "contacts", "name": "Contacts", "description": "A directory",
     "requires": ["people"],
     "bundles": [{"id": "system:contacts/v1", "miniapp": {}}]},
    {"id": "crm", "name": "CRM", "description": "Deals", "requires": ["contacts"],
     "bundles": [{"id": "system:deal/v1"}, {"id": "system:crm/v1", "miniapp": {}}]}]}


def test_list_apps_joins_sidebar_registry_and_catalog():
    fx = wire(replies={
        "/v1/catalog": _CATALOG, "/types/any/properties": _ANY_PROPS,
        "/collections": {"collections": [{"id": "miniapp", "xKey": "miniapp",
                                          "hidden": True, "builtIn": True}]},
        "/objects/query": {"records": [
            {"id": "wk", "any": {"name": "Wiki", "type": "__type__", "collections": ["miniapp"]},
             "miniapp": {"bundle": "system:wiki/v1", "pos": "a0"}},
            {"id": "ch", "any": {"name": "General", "description": "Team talk",
                                 "type": "__type__", "collections": ["miniapp"]},
             "miniapp": {"bundle": "system:general-chat/v1", "hidden": True}},
            {"id": "nb", "any": {"name": "Notebook", "type": "page", "collections": ["miniapp"]},
             "miniapp": {"pos": "a2"}}]},
        "/bundles": {"bundles": [{"id": "system:wiki/v1"},
                                 {"id": "system:general-chat/v1"}]}})
    c = client(fx, bao="s1")
    assert c.list_apps("s1") == [
        {"name": "Wiki", "kind": "builtin", "rootId": "wk", "description": "A tree of pages",
         "hidden": False, "pinned": False, "bundleId": "system:wiki/v1",
         "usecase": "wiki"},
        {"name": "General", "kind": "builtin", "rootId": "ch", "description": "Team talk",
         "hidden": True, "pinned": False, "bundleId": "system:general-chat/v1",
         "usecase": "general-chat"},
        {"name": "Notebook", "kind": "pinned", "rootId": "nb", "description": "",
         "hidden": False, "pinned": True}]
    # the sidebar is a COLLECTION's membership (ADR-029 §6)
    q = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    assert q == {"filter": {"$and": [{"any.collections": "miniapp"},
                                     {"any.collections": {"$nin": ["bin"]}}]},
                 "sort": ["miniapp.pos"]}
    # the UI's tile rule: on = installed AND the sidebar root not hidden;
    # a hidden app is still installed (the user hid it; Add brings it back)
    assert c.list_available_apps() == [
        {"usecase": "wiki", "name": "Wiki", "description": "A tree of pages",
         "requires": [], "kind": "app", "installed": True, "on": True, "rootId": "wk"},
        {"usecase": "general-chat", "name": "General chat",
         "description": "The space's chat", "requires": [], "kind": "app",
         "installed": True, "on": False, "rootId": "ch", "hidden": True},
        {"usecase": "people", "name": "People", "description": "Profiles",
         "requires": [], "kind": "building-block", "installed": False, "on": False},
        {"usecase": "contacts", "name": "Contacts", "description": "A directory",
         "requires": ["people"], "kind": "app", "installed": False, "on": False},
        {"usecase": "crm", "name": "CRM", "description": "Deals",
         "requires": ["contacts"], "kind": "app", "installed": False, "on": False}]
    assert [p for _, p, _ in fx.calls].count("/v1/catalog") == 1   # memoized


def test_list_available_apps_counts_an_older_generation_as_installed():
    # a space set up on `person/v1` keeps that shape for life: `people` IS
    # installed there, and a sidebar root is found under the old bundle id
    fx = wire(replies={
        "/v1/catalog": _CATALOG, "/types/any/properties": _ANY_PROPS,
        "/objects/query": {"records": []},
        "/bundles": {"bundles": [{"id": "system:person/v1", "rootId": "p1"}]}})
    rows = {r["usecase"]: r for r in client(fx, bao="s1").list_available_apps()}
    assert rows["people"]["installed"] is True and rows["people"]["on"] is True
    assert rows["contacts"]["installed"] is False


_CRM_SETUP = {"usecase": "crm", "bundles": [
    {"usecase": "contacts", "id": "system:contacts/v1", "installed": False,
     "bundle": {"rootId": "r1"}},
    {"usecase": "crm", "id": "system:deal/v1", "installed": True,
     "bundle": {"rootId": "r2"}, "typeId": "r2",
     "properties": {"stage": "pS", "amount": "pA"}},
    {"usecase": "crm", "id": "system:crm/v1", "installed": True,
     "bundle": {"rootId": "r3"}}]}
# the sidebar after that setup: the wiki the user placed, a Contacts root
# the user had hidden (adopted, never reset by setup), the new CRM root
# unpositioned (it would sort to the head of the list)
_CRM_SIDEBAR = {"records": [
    {"id": "wk", "any": {"name": "Wiki", "collections": ["miniapp"]},
     "miniapp": {"bundle": "system:wiki/v1", "pos": "a0"}},
    {"id": "r1", "any": {"name": "Contacts", "collections": ["miniapp"]},
     "miniapp": {"bundle": "system:contacts/v1", "pos": "Zz", "hidden": True}},
    {"id": "r3", "any": {"name": "CRM", "collections": ["miniapp"]},
     "miniapp": {"bundle": "system:crm/v1"}}]}


def test_setup_app_installs_reports_ids_and_places_the_roots_like_the_ui():
    fx = wire(replies={"/v1/catalog": _CATALOG, "/catalog/crm/setup": _CRM_SETUP,
                       "/types/any/properties": _ANY_PROPS,
                       "/spaces/s1/types": {"types": [{"id": "r2", "xKey": "deal",
                                                       "name": "Deal"}]},
                       "/objects/query": _CRM_SIDEBAR})
    assert client(fx, bao="s1").setup_app("crm") == [
        {"usecase": "contacts", "bundleId": "system:contacts/v1", "rootId": "r1",
         "installed": False, "shown": True},
        {"usecase": "crm", "bundleId": "system:deal/v1", "rootId": "r2",
         "installed": True, "typeId": "r2", "xKey": "deal",
         "properties": {"stage": "pS", "amount": "pA"}},
        {"usecase": "crm", "bundleId": "system:crm/v1", "rootId": "r3",
         "installed": True, "pos": "a1"}]
    # the catalog names the usecase, the install, one fresh catalog read for
    # the definitions' xKeys, the sidebar — then what the UI's Add does: the
    # hidden requirement un-hidden, the new root placed after the LAST entry
    assert fx.calls[0] == ("GET", "/v1/catalog", None)
    assert fx.calls[1] == ("POST", "/v1/catalog/crm/setup", {"spaceId": "s1"})
    assert [p for _, p, _ in fx.calls[2:]] == [
        "/v1/spaces/s1/types", "/v1/spaces/s1/collections", "/v1/spaces/s1/objects/query",
        "/v1/spaces/s1/properties/r1/set/miniapp", "/v1/spaces/s1/properties/r3/set/miniapp"]
    assert fx.calls[-2][2] == {"patch": {"hidden": False}}
    assert fx.calls[-1][2] == {"patch": {"pos": "a1"}}


def test_setup_app_show_false_only_positions():
    fx = wire(replies={"/v1/catalog": _CATALOG, "/catalog/crm/setup": _CRM_SETUP,
                       "/types/any/properties": _ANY_PROPS,
                       "/spaces/s1/types": {"types": []}, "/objects/query": _CRM_SIDEBAR})
    rows = client(fx, bao="s1").setup_app("crm", show=False)
    sets = [(p, b) for _, p, b in fx.calls if "/set/miniapp" in p]
    assert sets == [("/v1/spaces/s1/properties/r3/set/miniapp", {"patch": {"pos": "a1"}})]
    assert "shown" not in rows[0]
    # an unknown usecase never reaches the server
    fx = wire(replies={"/v1/catalog": _CATALOG})
    g = load(fx)
    with pytest.raises(g["AnyError"], match="known: contacts, crm, general-chat, people, wiki"):
        g["_Client"]("http://any", "s1").setup_app("mail")
    assert [p for _, p, _ in fx.calls] == ["/v1/catalog"]


OTHER = "bafyreiother0000000000000000000000000000000000000000000000.ljr8o8cta1f0"


def test_the_app_verbs_take_any_space():
    # no space = the home space; a named one is used as it is (ADR-010 §8)
    fx = wire(replies={"/v1/catalog": _CATALOG, "/types/any/properties": _ANY_PROPS,
                       "/catalog/crm/setup": _CRM_SETUP,
                       "/v1/spaces": {"spaces": [{"id": OTHER, "name": "Garden",
                                                  "status": "active"}]},
                       "/objects/query": _CRM_SIDEBAR,
                       "/bundles": {"bundles": [{"id": "system:wiki/v1", "rootId": "wk"}]}})
    c = client(fx, bao="s1")
    rows = c.setup_app("crm", "Garden")
    assert ("POST", "/v1/catalog/crm/setup", {"spaceId": OTHER}) in fx.calls
    assert rows[-1]["pos"] == "a1"
    assert ("POST", f"/v1/spaces/{OTHER}/properties/r3/set/miniapp",
            {"patch": {"pos": "a1"}}) in fx.calls
    assert c.list_available_apps(OTHER)[0]["on"] is True
    # `how` names the settings of the space the app is in
    how = c.remove_app("wiki", OTHER)["how"]
    assert "the settings of the Garden space" in how and "Agent" not in how
    assert "Garden ▸ Space settings" in c.remove_app("people", OTHER)["how"]
    assert "Agent space settings" in c.remove_app("wiki")["how"]
    assert not [p for _, p, _ in fx.calls if p.startswith("/v1/spaces/s1/") and "/set/" in p]
    # no home space wired at all: a clear error, not a guess
    with pytest.raises(ValueError, match="no bao space"):
        client(fx).list_available_apps()


_GUIDED = {"usecases": [
    {"id": "tasks", "name": "Tasks", "description": "To-dos", "guide": "# Tasks\n\nInbox.",
     "bundles": [
         {"id": "system:task/v1", "type": {"xKey": "task", "properties": [
             {"xKey": "notes", "name": "Notes"}, {"name": "Due day"}]}},
         {"id": "system:project/v2", "supersedes": ["system:project/v1"],
          "collection": {"xKey": "project", "properties": [{"xKey": "parent"}]}},
         {"id": "system:project/v1", "type": {"xKey": "project"}},
         {"id": "system:tasks/v1", "miniapp": {}}]},
    {"id": "wiki", "name": "Wiki", "description": "A tree of pages",
     "bundles": [{"id": "system:wiki/v1", "miniapp": {}}]}]}


def _guided(bundles):
    return wire(replies={
        "/v1/catalog": _GUIDED, "/types/any/properties": _ANY_PROPS,
        "/objects/query": {"records": [
            {"id": "wk", "any": {"name": "Docs", "description": "Ours", "type": "__type__",
                                 "collections": ["miniapp"]},
             "miniapp": {"bundle": "system:wiki/v1", "pos": "a0"}},
            {"id": "n1", "any": {"name": "Note", "type": "page", "collections": ["miniapp"]},
             "miniapp": {"pos": "a1"}},
            {"id": "n2", "any": {"name": "Note", "type": "page", "collections": ["miniapp"]},
             "miniapp": {"pos": "a2"}}]},
        "/bundles": {"bundles": [{"id": b, "rootId": r} for b, r in bundles]}})


def test_describe_app_builtin_with_and_without_a_guide():
    c = client(_guided([("system:wiki/v1", "wk")]))
    # not installed: the catalog alone answers, by id or by name
    tasks = {"name": "Tasks", "kind": "builtin", "usecase": "tasks", "description": "To-dos",
             "guide": "# Tasks\n\nInbox.",
             "dataModel": {"types": {"task": ["notes", "due_day"]},
                           "collections": {"project": ["parent"]}}}
    assert c.describe_app("s1", "tasks") == c.describe_app("s1", "Tasks") == tasks
    # installed, no guide in the catalog: by root id, link, usecase id, name
    wiki = {"name": "Docs", "kind": "builtin", "rootId": "wk", "usecase": "wiki",
            "description": "Ours", "guide": ""}
    for app in ("wk", "any://o/s1/wk", "wiki", "docs"):
        assert c.describe_app("s1", app) == wiki, app
    # no guide in the listings
    assert not [r for r in c.list_apps("s1") if "guide" in r]


def test_describe_app_reports_the_generation_the_space_has():
    c = client(_guided([("system:project/v1", "p1")]))
    assert c.describe_app("s1", "tasks")["dataModel"] == {
        "types": {"task": ["notes", "due_day"], "project": []}}


def test_describe_app_pinned_ambiguous_and_unknown():
    fx = _guided([])
    g = load(fx)
    c = g["_Client"]("http://any")
    assert c.describe_app("s1", "n1") == {"name": "Note", "kind": "pinned", "rootId": "n1",
                                          "description": "", "guide": ""}
    with pytest.raises(ValueError, match="n1, n2"):
        c.describe_app("s1", "Note")
    with pytest.raises(g["AnyError"], match='no mini app "calendar".*tasks'):
        c.describe_app("s1", "calendar")
    with pytest.raises(ValueError, match="describe_app"):
        c.describe_app("s1", None)


def test_remove_app_writes_nothing_and_says_how():
    fx = wire(replies={"/v1/catalog": _CATALOG, "/types/any/properties": _ANY_PROPS,
                       "/objects/query": _CRM_SIDEBAR,
                       "/bundles": {"bundles": [{"id": "system:wiki/v1", "rootId": "wk"},
                                                {"id": "system:contacts/v1", "rootId": "r1"},
                                                {"id": "system:profile/v1"},
                                                {"id": "system:person/v2"}]}})
    c = client(fx, bao="s1")
    out = c.remove_app("wiki")
    assert out["on"] is True and out["name"] == "Wiki"
    assert "space settings" in out["how"].casefold() and "Hide" in out["how"]
    assert c.remove_app("contacts")["on"] is False      # hidden already
    assert "building block" in c.remove_app("people")["how"]
    # reads only: the sidebar query is a POST, but nothing is set, filed or deleted
    assert not [p for _, p, _ in fx.calls if "/set/" in p or "/collections/" in p
                or p.endswith("/objects")]
    assert not [v for v, p, _ in fx.calls if v == "DELETE"]


# --- get_skill: on-demand skill bodies by name (ADR-009 §3) -----------------

def _skill_client(skills, aliases):
    """A _Client whose skill reads come from `skills` {space: [(id, name,
    body)]}; `overlays.aliases` served through runtime.get.
    """
    c = client(wire(config={"overlays.aliases": aliases}), bao="bao")
    c.list_types = lambda space: ([{"id": "t", "xKey": "agent_skill"}]
                                  if space in skills else [])
    c.query_objects = lambda space, filter=None, **kw: [
        {"id": i, "any": {"name": n}} for i, n, _ in skills.get(space, [])]
    c.get_markdown = lambda space, oid: next(b for i, _, b in skills[space] if i == oid)
    return c


def test_get_skill_looks_in_bao_then_agent_then_connectors():
    c = _skill_client({"bao": [("b1", "review-pr", "# mine"), ("b2", "files", "  \n")],
                       "ag": [("a1", "review-pr", "# shipped"), ("a2", "files", "# files")],
                       "cn": [("c1", "files", "# conn files"), ("c2", "crm", "# crm")]},
                      {"agent": "ag", "connectors": "cn"})
    assert c.get_skill("review-pr") == "# mine"     # the user's shadows the shipped
    assert c.get_skill("files") == "# files"        # a blank body never shadows
    assert c.get_skill("crm") == "# crm"            # connectors last


def test_get_skill_unknown_lists_the_known_ones():
    c = _skill_client({"ag": [("a1", "files", "# f"), ("a0", "_core", "# c")],
                       "cn": [("c2", "crm", "# crm")]}, {"agent": "ag", "connectors": "cn"})
    with pytest.raises(LookupError, match=r"no skill named 'mail'; known: crm, files"):
        c.get_skill("mail")


def test_get_skill_without_overlays_reads_the_bao_space():
    c = _skill_client({"bao": [("b1", "notes", "# n")]}, {})
    assert c.get_skill("notes") == "# n"


def test_get_skill_is_on_the_flat_surface_unscoped():
    g = load(wire())
    assert "get_skill" in g and g["get_skill"].__any_listed__
    assert str(inspect.signature(g["get_skill"])) == "(name)"


def _creating_client(existing=(), with_type=True):
    c = _skill_client({"bao": list(existing)} if with_type else {}, {})
    c.created_types, c.created = [], []
    c.create_type = lambda space, body: c.created_types.append((space, body)) or {}
    c.create_object = lambda space, body, *a, **kw: c.created.append((space, body)) or {
        "objectId": "new1"}
    return c


def test_create_skill_saves_in_the_bao_space_with_its_line():
    c = _creating_client()
    assert c.create_skill("review-pr", "# Skill: review-pr\n\nSteps.", "When a PR needs review.") \
        == {"objectId": "new1"}
    (space, body), = c.created
    assert space == "bao" and body["type"] == "agent_skill"
    assert body["markdown"].startswith("# Skill")
    assert body["initialProperties"] == {"any": {"name": "review-pr",
                                                 "description": "When a PR needs review."},
                                         "agent_skill": {"name": "review-pr"}}
    assert c.created_types == []                     # the type exists: not re-minted


def test_create_skill_mints_the_type_deploy_mints_when_missing():
    c = _creating_client(with_type=False)
    c.create_skill("plan-week", "steps")
    (space, body), = c.created_types
    assert space == "bao" and body["xKey"] == "agent_skill"
    assert body["properties"] == [{"name": "Name", "xKey": "name", "kind": "string"}]


def test_create_skill_refuses_system_names_and_duplicates():
    c = _creating_client(existing=[("b1", "review-pr", "# mine")])
    with pytest.raises(ValueError, match="leading '_'"):
        c.create_skill("_core", "x")
    with pytest.raises(ValueError, match="already have a skill named 'review-pr'"):
        c.create_skill("review-pr", "x")
    assert c.created == []


# --- chat_send guard: the chat the loop answers in -------------------------

def test_chat_send_refuses_a_final_post_into_the_answering_chat():
    # the loop posts the reply itself; a model chat_send there duplicates it
    fx = wire(replies={"/chat/messages": {"recordIds": ["m1"]}},
              config={"any.base_url": "http://any", "bao.space": None})
    g = load(fx)
    g["_answering_in"]("s1", "chat1")
    c = g["_Client"]("http://any", None)
    with pytest.raises(ValueError, match="the chat you are answering in"):
        c.chat_send("s1", "chat1", {"text": "Hi.", "agent": {"name": "bao", "done": True}})
    with pytest.raises(ValueError):
        c.chat_send("s1", "chat1", {"text": "Hi."})
    # progress bubbles and other chats go through; so does the loop's own path
    c.chat_send("s1", "chat1", {"text": "working…", "agent": {"name": "bao", "done": False}})
    c.chat_send("s2", "chat9", {"text": "Watering at 6", "agent": {"name": "bao", "done": True}})
    g["_post_reply"]("s1", "chat1", {"text": "Hi.", "agent": {"name": "bao", "done": True}})
    assert [p for _, p, _ in fx.calls].count("/v1/spaces/s1/objects/chat1/chat/messages") == 2
    with pytest.raises(ValueError, match="agent.react"):
        c.chat_send("s1", "chat1", {"text": "x", "agent": {"done": False, "react": True}})


def test_an_older_runtime_and_server_still_take_agent_messages():
    # bridge (ADR-009 §8): no `agent.name` in the runtime, no `agent.react`
    # in the server
    posts = []

    def fx(name, payload):
        if name == "runtime.get":
            raise RuntimeError("KeyError: no runtime value for 'agent.name'")
        agent = payload["json"]["agent"]
        posts.append(agent)
        if "react" in agent:
            return {"status": 400, "headers": {}, "body": json.dumps(
                {"error": {"code": "request.unknown_field", "message": "react"}})}
        return {"status": 201, "headers": {}, "body": json.dumps({"recordIds": ["m1"]})}

    g = load(fx)
    c = g["_Client"]("http://any", None)
    assert c.chat_send("s1", "c1", {"text": "x", "agent": {
        "name": "trigger:j", "done": True, "react": True}}) == {"recordIds": ["m1"]}
    assert posts[1] == {"name": "trigger:j", "done": True}
    c.chat_send("s1", "c1", {"text": "x", "agent": {"done": True}})
    assert posts[2]["name"] == "bao"
    assert g["_agent_name"]("mybot") == "mybot"

    def broken(name, payload):
        raise RuntimeError("ConfigError: could not read the agent name")
    with pytest.raises(RuntimeError, match="ConfigError"):
        load(broken)["_agent_name"]()


def test_chat_send_signs_an_agent_message_with_the_agents_name():
    fx = wire(replies={"/chat/messages": {"recordIds": ["m1"]}},
              config={"agent.name": "Nova"})
    c = load(fx)["_Client"]("http://any", None)
    c.chat_send("s1", "c1", {"text": "done", "agent": {"done": True, "react": True}})
    c.chat_send("s1", "c1", {"text": "hi", "agent": {"name": "Tolya", "done": True}})
    c.chat_send("s1", "c1", {"text": "no agent given"})
    c.chat_send("s1", "c1", {"text": "as the user", "agent": None})
    assert [body.get("agent") for _, _, body in fx.calls] == [
        {"done": True, "react": True, "name": "Nova"}, {"name": "Tolya", "done": True},
        {"done": True, "name": "Nova"}, None]
    assert "agent" not in fx.calls[-1][2]


def test_list_datasets_is_the_model_facing_store_listing():
    fx = wire(replies={
        "/spaces/s1/types": {"types": [{"id": "tM", "xKey": "mailbox", "name": "Mailbox"}]},
        "/types/tM/datasets": {"datasets": [{
            "id": "d1", "key": "email_messages", "collection": "tM_email_messages",
            "partId": "p1", "displayName": "Email", "idRule": "user",
            "search": {"text": "body", "scope": "email"},
            "fields": [{"id": "f1", "key": "subject", "kind": "string", "scope": "synced"},
                       {"id": "f2", "key": "internalDate", "kind": "number"}]}]}})
    rows = client(fx).list_datasets("s1", "mailbox")
    assert rows == [{"key": "email_messages", "idRule": "user", "displayName": "Email",
                     "searchScope": "email",
                     "fields": [{"key": "subject", "kind": "string"},
                                {"key": "internalDate", "kind": "number"}]}]


_CHOICE_CAT = {**_CAT, "/types/bafyTASK/properties": {"properties": [
    {"id": "bafySTATUS", "name": "Status", "xKey": "status",
     "xFormat": {"type": "choice", "options": {
         "to_do": {"name": "To do"}, "done": {"name": "Done"}}}},
    {"id": "bafyPRIO", "name": "Priority", "xKey": "priority"}]}}


def test_aggregate_groups_a_choice_by_option_name_like_query_objects():
    # the store groups by stored option KEYS; query_objects reads names —
    # a skill built from aggregate's "to_do" never matched "To do"
    fx = wire(replies={**_CHOICE_CAT, "/objects/aggregate": {"records": [
        {"id": ["to_do"], "n": 3}, {"id": ["done"], "n": 1}, {"id": None, "n": 4}]}})
    r = client(fx).aggregate("s1", [{"$group": {"_id": "$task.status",
                                                "n": {"$sum": 1}}},
                                    {"$sort": {"n": -1}}])
    assert r["records"] == [{"id": ["To do"], "n": 3}, {"id": ["Done"], "n": 1},
                            {"id": None, "n": 4}]   # the store names the group key `id`
    # a compound _id maps its choice member; non-choice refs and a
    # reshaping stage after the $group leave values as they came
    fx = wire(replies={**_CHOICE_CAT, "/objects/aggregate": {"records": [
        {"id": {"s": "done", "p": 2}, "n": 1}]}})
    r = client(fx).aggregate("s1", [{"$group": {"_id": {"s": "$task.status",
                                                        "p": "$task.priority"},
                                                "n": {"$sum": 1}}}])
    assert r["records"] == [{"id": {"s": "Done", "p": 2}, "n": 1}]
    fx = wire(replies={**_CHOICE_CAT, "/objects/aggregate": {"records": [
        {"id": "done", "n": 1}]}})
    r = client(fx).aggregate("s1", [{"$group": {"_id": "$task.status", "n": {"$sum": 1}}},
                                    {"$project": {"n": 1}}])
    assert r["records"] == [{"id": "done", "n": 1}]



def test_a_date_property_keeps_the_calendar_day_east_and_west_of_utc():
    # the encoder floored the raw instant to UTC midnight: local midnight in
    # +02:00 is 22:00 UTC the day before, so "due Friday" saved Thursday
    enc = load(wire(), offset_s=7200)["_Client"]._encode_instant
    day = {"$date": 1791504000000}                       # 2026-10-09T00:00Z
    assert enc("due", "date", "2026-10-09T00:00:00+02:00") == day
    assert enc("due", "date", "2026-10-09") == day
    assert enc("due", "date", "2026-10-09T23:30:00-05:00") == day   # the day as written
    enc = load(wire(), offset_s=7200)["_Client"]._encode_instant
    local_midnight = {"$date": (1791504000 - 7200) * 1000}   # instant(...+02:00)
    assert enc("due", "date", local_midnight) == day          # the user's day
    assert enc("due", "date", day) == day                     # a stored date round-trips
    west = load(wire(), offset_s=-5 * 3600)["_Client"]._encode_instant
    assert west("due", "date", day) == day                    # never shifts a UTC midnight
    assert west("due", "date", {"$date": (1791504000 + 5 * 3600) * 1000}) == day
    # datetimes are untouched
    assert enc("at", "datetime", local_midnight) == local_midnight


# --- members (BOB-192) --------------------------------------------------------

def test_list_members_trims_rows_and_puts_active_first():
    roster = {"members": [
        {"identity": "A2", "permission": "writer", "status": "removed", "name": "gone",
         "iconCid": "bafy1"},
        {"identity": "A1", "permission": "owner", "status": "active", "name": "tolya",
         "iconCid": "bafy2", "description": "me"}]}
    fx = wire(replies={"/members": roster})
    c = client(fx)
    rows = c.list_members("sp")
    assert rows == [
        {"identity": "A1", "name": "tolya", "permission": "owner", "status": "active",
         "uri": "any://u/A1"},
        {"identity": "A2", "name": "gone", "permission": "writer", "status": "removed",
         "uri": "any://u/A2"}]
    c.list_members("sp")                       # cached per run
    assert fx.calls == [("GET", "/v1/spaces/sp/members", None)]


def test_get_member_row_carries_the_member_property_link():
    fx = wire(replies={"/members/me": {"identity": "A1", "name": "tolya",
                                       "permission": "owner", "status": "active",
                                       "iconCid": "x"}})
    assert client(fx).get_member("sp") == {
        "identity": "A1", "name": "tolya", "permission": "owner", "status": "active",
        "uri": "any://u/A1"}


def test_get_identity_is_the_account_global_directory_row():
    fx = wire(replies={"/v1/identities/A9": {"identity": "A9", "name": "left", "iconCid": "x",
                                             "description": "pm", "spaceIds": ["sp", "sp2"]}})
    c = client(fx)
    assert c.get_identity("A9") == {"identity": "A9", "name": "left", "description": "pm",
                                    "spaceIds": ["sp", "sp2"], "uri": "any://u/A9"}
    assert fx.calls == [("GET", "/v1/identities/A9", None)]   # no space on the wire


def test_get_identity_never_met_is_none():
    fx = wire(replies={"/v1/identities/A0": {"error": {"code": "request.not_found",
                                                       "message": "no"}}}, status=404)
    assert client(fx).get_identity("A0") is None


def test_find_identities_matches_names_exact_first_without_a_space():
    directory = {"identities": [
        {"identity": "A1", "name": "Anton B", "iconCid": "x", "spaceIds": ["sp"]},
        {"identity": "A2", "name": "anton", "spaceIds": ["sp", "sp2"]},
        {"identity": "A3", "name": "Gustavo", "spaceIds": ["sp"]},
        {"identity": "A4", "spaceIds": ["sp3"]}]}
    fx = wire(replies={"/v1/identities": directory})
    c = client(fx)
    assert c.find_identities(" Anton ") == [
        {"identity": "A2", "name": "anton", "spaceIds": ["sp", "sp2"], "uri": "any://u/A2"},
        {"identity": "A1", "name": "Anton B", "spaceIds": ["sp"], "uri": "any://u/A1"}]
    assert c.find_identities("gus") == [{"identity": "A3", "name": "Gustavo", "spaceIds": ["sp"],
                                         "uri": "any://u/A3"}]
    assert c.find_identities("nobody") == []
    assert c.find_identities("") == []
    assert fx.calls == [("GET", "/v1/identities", None)]   # one read, cached per run


def test_me_is_the_account_identity_and_name():
    fx = wire(replies={"/v1/account": {"id": "A1", "metadata": {"name": "tolya", "iconCid": "x"},
                                       "techSpaceId": "t"}})
    assert client(fx).me() == {"identity": "A1", "name": "tolya", "uri": "any://u/A1"}
    assert fx.calls == [("GET", "/v1/account", None)]


# --- favourites: the account's favorites/v1 bundle on the tech space ---------
# (any docs/25-favorites.md): one record per starred object, its canonical
# link the record id; soft removal; the install is any-ui's declaration.
_FAV = {
    "/v1/account": {"id": "me", "techSpaceId": "tech1"},
    "/spaces/tech1/bundles": {"bundles": [{"id": "favorites/v1", "rootId": "fav1"}],
                              "synced": True},
    "/types/fav1/datasets": {"datasets": [
        {"id": "d1", "key": "entries", "collection": "fav1_entries", "module": "records"}]},
}
_FAV_ENTRIES = [
    {"id": "f:Work", "parentId": "", "pos": "a0", "name": "Work"},
    {"id": "any://o/s1/old", "parentId": "f:Work", "pos": "a0", "name": "Old",
     "types": ["bafyT"]},
    {"id": "any://o/s1/gone", "parentId": "", "pos": "a1", "name": "Gone", "removed": True},
    {"id": "any://o/s2/chat/chat_messages/m1", "parentId": "", "pos": "a2", "name": "hi"},
]


def test_add_favorite_mirrors_the_object_into_the_named_folder():
    fx = wire(replies={**_FAV,
                       "/spaces/tech1/query": {"records": _FAV_ENTRIES},
                       "/spaces/s1/objects/query": {"records": [{"id": "obj1", "any": {
                           "name": "Dune", "type": "bafyT", "collections": ["bafyC"],
                           "iconCid": "cid1"}}]},
                       "/spaces/tech1/upsert": {"created": 1}})
    c = client(fx)
    out = c.add_favorite("s1", "obj1", folder="work")   # the folder matches by name
    assert out == {"id": "any://o/s1/obj1", "parentId": "f:Work", "created": True}
    assert [(v, p) for v, p, _ in fx.calls] == [
        ("GET", "/v1/account"),
        ("GET", "/v1/spaces/tech1/bundles"),
        ("GET", "/v1/spaces/tech1/types/fav1/datasets"),
        ("POST", "/v1/spaces/tech1/query"),
        ("POST", "/v1/spaces/s1/objects/query"),
        ("POST", "/v1/spaces/tech1/upsert")]
    # the wire carries the namespaced collection, never the bare key;
    # pos lands after the folder's last live child; the mirror is
    # name + icon + owners (type first), the shape any-ui renders from
    assert fx.calls[-1][2] == {"objectId": "fav1", "dataset": "fav1_entries", "records": [
        {"id": "any://o/s1/obj1", "fields": {
            "parentId": "f:Work", "pos": "a1", "removed": False,
            "name": "Dune", "iconCid": "cid1", "types": ["bafyT", "bafyC"]}}]}
    # a record link is the entry id verbatim: no object row to mirror
    out = c.add_favorite("s1", "any://o/s2/chat/chat_messages/m2", name="hello")
    assert out["id"] == "any://o/s2/chat/chat_messages/m2" and out["parentId"] == ""
    rec = fx.calls[-1][2]["records"][0]
    assert rec["fields"] == {"parentId": "", "pos": "a3", "removed": False, "name": "hello"}
    assert ("POST", "/v1/spaces/s2/objects/query") not in [(v, p) for v, p, _ in fx.calls]
    with pytest.raises(ValueError):
        c.add_favorite("s1", "any://f/s1/file1")


def test_add_favorite_installs_the_canonical_bundle_and_mints_a_folder():
    fx = wire(replies={**_FAV,
                       "/spaces/tech1/bundles": {"bundles": [], "synced": True,
                                                 "bundle": {"id": "favorites/v1",
                                                            "rootId": "fav1"}},
                       "/spaces/tech1/query": {"records": []},
                       "/spaces/s1/objects/query": {"records": [{"id": "obj1", "any": {
                           "name": "Dune", "type": "bafyT"}}]},
                       "/spaces/tech1/upsert": {"created": 1}})
    g = load(fx)
    c = g["_Client"]("http://any", None)
    c.add_favorite("s1", "obj1", folder="To read")
    posts = [(p, b) for v, p, b in fx.calls if v == "POST"]
    assert posts[0] == ("/v1/spaces/tech1/bundles", {
        "id": "favorites/v1", "name": "Favorites", "hidden": True,
        "parts": g["_FAVORITES_PARTS"]})
    # any-ui's declaration, verbatim: `types` is an array, stamps are stamps
    fields = {f["key"]: f for f in g["_FAVORITES_PARTS"][0]["datasets"][0]["fields"]}
    assert fields["types"]["kind"] == "array" and fields["creator"] == {
        "key": "creator", "stamp": "creator"}
    upserts = [b["records"][0] for p, b in posts if p.endswith("/upsert")]
    assert upserts == [
        {"id": "f:To-read", "fields": {"parentId": "", "pos": "a0", "removed": False,
                                       "name": "To read"}},
        {"id": "any://o/s1/obj1", "fields": {"parentId": "f:To-read", "pos": "a0",
                                             "removed": False, "name": "Dune",
                                             "types": ["bafyT"]}}]


def test_add_favorite_surfaces_rejections_and_missing_targets():
    fx = wire(replies={**_FAV, "/spaces/tech1/query": {"records": []},
                       "/spaces/s1/objects/query": {"records": []}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as e:
        g["_Client"]("http://any", None).add_favorite("s1", "obj1")
    assert e.value.code == "object.not_found"
    fx = wire(replies={**_FAV, "/spaces/tech1/query": {"records": []},
                       "/spaces/s1/objects/query": {"records": [{"id": "obj1", "any": {}}]},
                       "/spaces/tech1/upsert": {"created": 0, "rejections": [
                           {"id": "any://o/s1/obj1", "code": "upsert.bad", "reason": "nope"}]}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as e:
        g["_Client"]("http://any", None).add_favorite("s1", "obj1")
    assert (e.value.code, e.value.message) == ("upsert.bad", "nope")


def test_list_favorites_drops_removed_and_shapes_rows():
    fx = wire(replies={**_FAV, "/spaces/tech1/query": {"records": _FAV_ENTRIES}})
    rows = client(fx).list_favorites()
    assert [r["id"] for r in rows] == ["f:Work", "any://o/s1/old",
                                       "any://o/s2/chat/chat_messages/m1"]
    assert rows[0] == {"id": "f:Work", "kind": "folder", "name": "Work",
                       "parentId": "", "pos": "a0"}
    assert rows[1] == {"id": "any://o/s1/old", "kind": "object", "link": "any://o/s1/old",
                       "spaceId": "s1", "objectId": "old", "name": "Old",
                       "parentId": "f:Work", "pos": "a0", "types": ["bafyT"]}
    assert rows[2]["dataset"] == "chat_messages" and rows[2]["recordId"] == "m1"
    assert fx.calls[-1][2] == {"objectId": "fav1", "dataset": "fav1_entries",
                               "sort": ["parentId", "pos"]}
    # no favourites yet: an empty list, and no install
    fx = wire(replies={**_FAV, "/spaces/tech1/bundles": {"bundles": [], "synced": True}})
    assert client(fx).list_favorites() == []
    assert [v for v, _, _ in fx.calls] == ["GET", "GET"]


def test_remove_favorite_is_a_soft_set():
    fx = wire(replies={**_FAV,
                       "/spaces/tech1/query": {"records": [_FAV_ENTRIES[1]]},
                       "/spaces/tech1/modify": {"recordIds": ["any://o/s1/old"]}})
    c = client(fx)
    assert c.remove_favorite("s1", "old") == {"id": "any://o/s1/old", "removed": True}
    assert fx.calls[-2][2] == {"objectId": "fav1", "dataset": "fav1_entries",
                               "sort": ["parentId", "pos"], "filter": {"id": "any://o/s1/old"}}
    assert fx.calls[-1] == ("POST", "/v1/spaces/tech1/modify", {
        "objectId": "fav1", "dataset": "fav1_entries", "records": [
            {"id": "any://o/s1/old", "ops": [{"type": "$set", "path": "removed",
                                              "value": True}]}]})
    # not starred (or already removed): nothing written
    fx = wire(replies={**_FAV, "/spaces/tech1/query": {"records": [_FAV_ENTRIES[2]]}})
    assert client(fx).remove_favorite("s1", "gone") == {"id": "any://o/s1/gone",
                                                        "removed": False}
    assert "/v1/spaces/tech1/modify" not in [p for _, p, _ in fx.calls]


def test_favorites_need_a_tech_space():
    fx = wire(replies={"/v1/account": {"id": "me"}})
    g = load(fx)
    with pytest.raises(g["AnyError"]) as e:
        g["_Client"]("http://any", None).list_favorites()
    assert e.value.code == "favorites.unavailable"


# --- the Main Context page, the contextPage nudge, nesting (ADR-039) ------------

_CTX = "/bundles/bao.context%2Fv1"
_NEST = {"/types": {"types": [
             {"id": "page", "name": "page", "xKey": "page", "builtIn": True},
             {"id": "bafyINV", "name": "Invoice", "xKey": "invoice"},
             {"id": "bafyBRAIN", "name": "Agent Brain", "xKey": "agent_brain"},
             {"id": "bafyHID", "name": "Store", "xKey": "store", "hidden": True}]},
         "/collections": {"collections": [
             {"id": "collection", "xKey": "collection", "builtIn": True},
             {"id": "bin", "xKey": "bin", "hidden": True, "builtIn": True},
             {"id": "template", "xKey": "template", "hidden": True, "builtIn": True},
             {"id": "bafyCL", "name": "Clients", "xKey": "clients",
              "description": "Who we sell to"},
             {"id": "bafyENT", "name": "Enterprise", "xKey": "enterprise",
              "parentId": "bafyCL"},
             {"id": "bafyINVS", "name": "Invoices", "xKey": "invoices",
              "meta": {"defaultType": "invoice"}},
             {"id": "bafyWIKI", "name": "Wiki", "xKey": "wiki"}]},
         "/v1/catalog": {"usecases": [
             {"id": "wiki", "bundles": [{"id": "system:wiki/v1",
                                         "collection": {"xKey": "wiki"}}]}]}}


def _missing(fx, suffix):
    """`fx` with a 404 on the paths that end with `suffix`."""
    def wrapped(name, payload):
        if name.startswith("http.") and payload["url"].partition("?")[0].endswith(suffix):
            fx.calls.append((name.removeprefix("http.").upper(), payload["url"], None))
            return {"status": 404, "headers": {}, "body": json.dumps(
                {"error": {"code": "bundle.not_found", "message": "no"}})}
        return fx(name, payload)
    wrapped.calls = fx.calls
    return wrapped


_AGG = {"/objects/aggregate": {"records": [{
    "types": [{"id": "bafyINV", "n": 3}, {"id": "page", "n": 9}],
    "collections": [{"id": "bafyCL", "n": 2}, {"id": "bafyENT", "n": 1}]}]}}
_WIKI_ON = {"/bundles": {"bundles": [{"id": "system:wiki/v1", "rootId": "bafyWIKI"}]}}


def test_get_space_context_without_a_page_creates_nothing():
    fx = wire(replies={**_NEST, **_AGG, **_WIKI_ON})
    got = client(fx).get_space_context("s1")
    assert got["objectId"] is None and got["markdown"] == "" and "pageUnavailable" not in got
    # listed user definitions only: no builtin, hidden or bao-own row
    assert got["structure"]["types"] == [{"key": "invoice", "name": "Invoice", "count": 3}]
    assert got["structure"]["collections"] == [
        {"key": "clients", "name": "Clients", "parent": None, "count": 2,
         "description": "Who we sell to", "app": False},
        {"key": "enterprise", "name": "Enterprise", "parent": "clients", "count": 1,
         "description": "", "app": False},
        {"key": "invoices", "name": "Invoices", "parent": None, "count": 0,
         "description": "", "app": False},
        {"key": "wiki", "name": "Wiki", "parent": None, "count": 0,
         "description": "", "app": "wiki"}]
    # read-only: one aggregate is the only POST; bin and templates are not counted
    posts = [(p, b) for v, p, b in fx.calls if v != "GET"]
    assert [p.rsplit("/", 1)[-1] for p, _ in posts] == ["aggregate"]
    assert posts[0][1]["pipeline"][0] == {
        "$match": {"any.collections": {"$nin": ["bin", "template"]}}}


def test_get_space_context_app_tag_needs_the_app_installed():
    # a hand-made `wiki` collection in a space without the app is the user's
    got = client(wire(replies={**_NEST, **_AGG})).get_space_context("s1")
    assert got["structure"]["collections"][-1]["app"] is False


def test_get_space_context_counts_false_runs_no_aggregate():
    fx = wire(replies={**_NEST, **_AGG})
    got = client(fx).get_space_context("s1", counts=False)
    assert {r["count"] for r in got["structure"]["collections"]} == {None}
    assert got["structure"]["types"][0]["count"] is None
    assert not [1 for v, _, _ in fx.calls if v != "GET"]


def test_get_space_context_reads_the_page_body():
    fx = wire(replies={"/bundles": {"bundles": [{"id": "bao.context/v1", "rootId": "ctx1"}]},
                       "/editor_blocks/markdown": {"content": "## Purpose\nBooks"}, **_NEST})
    got = client(fx).get_space_context("s1")
    assert (got["objectId"], got["markdown"]) == ("ctx1", "## Purpose\nBooks")
    assert got["structure"]["collections"][0]["count"] == 0   # no aggregate rows


def test_get_space_context_survives_an_unready_registry():
    fx = wire(replies=_NEST)

    def unready(name, payload):
        if name.startswith("http.") and payload["url"].endswith("/bundles"):
            return {"status": 409, "headers": {}, "body": json.dumps(
                {"error": {"code": "bundle.not_ready", "message": "syncing"}})}
        return fx(name, payload)
    got = client(unready).get_space_context("s1")
    assert got["objectId"] is None and got["pageUnavailable"] == "bundle.not_ready"
    assert [r["key"] for r in got["structure"]["types"]] == ["invoice"]


def test_ensure_space_context_seeds_only_an_empty_body():
    def run(installed, have, markdown=None, version="v1"):
        fx = wire(replies={"/bundles": {"bundle": {"rootId": "ctx1", "derived": True},
                                        "installed": installed},
                           "/editor_blocks/markdown": {"content": have, "version": version},
                           **_NEST})
        c = client(fx)
        out = c.ensure_space_context("s1", markdown)
        assert out["objectId"] == "ctx1"
        puts = [b for v, p, b in fx.calls if v == "PUT"]
        return out["created"], puts, fx

    created, [put], fx = run(True, "")
    assert created is True and put["ifVersion"] == "v1"   # written only if still unread-since
    assert [ln for ln in put["content"].splitlines() if ln] == [
        "## Purpose", "## Where things go", "## Conventions", "## Decisions", "## Do not"]
    post = next(b for v, p, b in fx.calls if v == "POST" and p.endswith("/bundles"))
    assert post == {"id": "bao.context/v1", "rootType": "page", "name": "Main Context",
                    "derived": True}
    # a page with a body is never overwritten, whatever `installed` says
    assert run(False, "## Purpose\nmine", "NEW")[:2] == (False, [])
    assert run(True, "## Purpose\nmine", "NEW")[:2] == (False, [])
    # an install that died before its body is healed; the headings go first,
    # the given markdown as a second conditional write
    assert run(False, "  \n")[0] is True
    created, puts, _ = run(False, "", "## Purpose\nmine")
    assert created is True and [p["content"] for p in puts][1] == "## Purpose\nmine"
    assert puts[0]["content"].startswith("## Purpose\n\n## Where things go")
    assert all(p["ifVersion"] == "v1" for p in puts)
    # a server without versions: seeded by append, which deletes nothing
    created, puts, fx = run(False, "", version=None)
    assert created is True and puts == []
    assert [p.rsplit("/", 1)[-1] for v, p, _ in fx.calls if v == "POST"][-1] == "append"


def test_a_seed_that_lost_the_race_writes_nothing():
    # B read the body blank; A seeded and the user typed a line; B's PUT
    # carries the version of its read and is refused: nothing is deleted
    fx = wire(replies={"/bundles": {"bundle": {"rootId": "ctx1"}, "installed": False},
                       "/editor_blocks/markdown": {"content": "", "version": "v1"}, **_NEST})

    def raced(name, payload):
        if name == "http.put":
            fx.calls.append(("PUT", payload["url"], payload.get("json")))
            return {"status": 409, "headers": {}, "body": json.dumps({"error": {
                "code": "markdown.conflict", "message": "the body changed",
                "details": {"content": "## Purpose\n\n## Do not\n\n- never delete",
                            "version": "v2"}}})}
        return fx(name, payload)
    out = client(raced).ensure_space_context("s1")
    assert out == {"objectId": "ctx1", "id": "ctx1", "created": False,
                   "markdown": "## Purpose\n\n## Do not\n\n- never delete"}
    assert len([1 for v, _, _ in fx.calls if v == "PUT"]) == 1


def test_ensure_space_context_never_falls_back_to_a_created_root():
    fx = wire(status=403, replies={"": {"error": {"code": "acl.denied", "message": "no"}}})
    c = client(fx)
    c._types_cache["s1"] = {"by_id": {}, "by_xkey": {}, "rows": [], "crows": []}
    with pytest.raises(Exception, match="acl.denied"):
        c.ensure_space_context("s1")
    assert len([1 for v, p, _ in fx.calls if v == "POST" and p.endswith("/bundles")]) == 1


def test_the_nudge_is_on_for_a_client_as_the_module_builds_it():
    # client() above turns the nudge off for the older exact-result
    # tests; the module's own _Client carries it
    fx = wire(replies={_CTX: {"bundle": {"rootId": "ctx1"}}, **_NEST})
    c = load(fx)["_Client"]("http://any", None)
    assert c.delete_collection("s1", "clients")["contextPage"]["objectId"] == "ctx1"
    assert c.delete_type("s1", "invoice")["contextPage"]


def test_property_changes_nudge_only_an_existing_page():
    fx = wire(replies={_CTX: {"bundle": {"rootId": "ctx1"}}, **_NEST, "propId": "p1"})
    c = client(fx, nudge=True)
    got = c.add_property("s1", "clients", {"name": "Region"})["contextPage"]
    assert got["objectId"] == "ctx1" and "only if this changes a convention" in got["hint"]
    assert 'c.note_space_context(space, "conventions"' in got["hint"]
    assert "append_markdown" not in got["hint"]


def test_new_definition_without_a_description_is_reminded():
    fx = wire(replies={**_NEST, "/collections": {**_NEST["/collections"],
                                                 "collectionId": "bafyNEW"}})
    c = client(fx, nudge=True)
    assert "patch_collection" in c.create_collection("s1", {"name": "Books"})[
        "descriptionMissing"]
    assert "descriptionMissing" not in c.create_collection(
        "s1", {"name": "Films", "description": "Films we watched"})
    assert "descriptionMissing" not in c.create_collection("s1", {"name": "Clients"})


def test_definition_rows_carry_their_link():
    fx = wire(replies={**_NEST, **_AGG, "/collections/bafyCL": {
        "id": "bafyCL", "xKey": "clients", "name": "Clients"}})
    c = client(fx)
    rows = {r["xKey"]: r.get("link") for r in c.list_collections(SID)}
    assert rows["clients"] == f"any://o/{SID}/bafyCL" and rows["template"] is None
    types = {r["xKey"]: r.get("link") for r in c.list_types(SID)}
    assert types == {"page": None, "invoice": f"any://o/{SID}/bafyINV",
                     "agent_brain": f"any://o/{SID}/bafyBRAIN",
                     "store": f"any://o/{SID}/bafyHID"}
    st = c.get_space_context(SID)["structure"]
    assert st["collections"][0]["link"] == f"any://o/{SID}/bafyCL"
    assert st["types"][0]["link"] == f"any://o/{SID}/bafyINV"
    assert c.patch_collection(SID, "clients", {"description": "x"})["link"] \
        == f"any://o/{SID}/bafyCL"


def test_structure_rows_name_the_first_properties():
    fx = wire(replies={**_NEST, **_AGG, "/collections/bafyCL/properties": {"properties": [
        {"id": f"p{i}", "name": f"P{i}", "xKey": f"p{i}"} for i in range(8)]}})
    c = client(fx)
    st = c.get_space_context("s1")["structure"]["collections"]
    assert st[0]["props"] == ["P0", "P1", "P2", "P3", "P4", "P5"] and "props" not in st[1]
    n = len(fx.calls)
    assert "props" not in client(fx).get_space_context("s1", props=False)[
        "structure"]["collections"][0]
    assert not [p for _, p, _ in fx.calls[n:] if p.endswith("/properties")]


def test_edit_markdown_takes_the_short_forms():
    fx = wire()
    c = client(fx)
    want = {"edits": [{"oldText": "a", "newText": "b"}]}
    c.edit_markdown("s1", "o1", "a", "b")
    assert fx.calls[-1][2] == want
    c.edit_markdown("s1", "o1", {"old": "a", "new": "b"})
    assert fx.calls[-1][2] == want
    c.edit_markdown("s1", "o1", [{"oldText": "a", "newText": "b"}])
    assert fx.calls[-1][2] == want
    with pytest.raises(TypeError, match="oldText"):
        c.edit_markdown("s1", "o1", [{"oldText": "a"}], "b")


def test_member_property_is_a_slug_and_takes_member_names():
    props = {"properties": [{"id": "pM", "name": "Owner", "xKey": "owner", "kind": "array",
                             "xFormat": {"type": "member"}}], "propId": "pNEW"}
    fx = wire(replies={**_NEST, "/collections/bafyCL/properties": props,
                       "/members": {"members": [
                           {"identity": "A1", "name": "Ann", "status": "active"},
                           {"identity": "B2", "name": "Bob", "status": "active"}]},
                       "/objects": {"objectId": "o1"}})
    c = client(fx)
    c.add_property("s1", "clients", {"name": "Manager", "xFormat": {"type": "member"}})
    assert fx.calls[-1][2]["kind"] == "array"
    c.create_object("s1", {"name": "Acme", "collections": ["clients"],
                           "initialProperties": {"clients": {"owner": "ann"}}})
    assert fx.calls[-1][2]["initialProperties"]["bafyCL"] == {"pM": ["any://u/A1"]}
    with pytest.raises(ValueError, match="member property"):
        c.create_object("s1", {"name": "x", "collections": ["clients"],
                               "initialProperties": {"clients": {"owner": "Zed"}}})
    with pytest.raises(ValueError, match="valid slugs:.*member"):
        c.add_property("s1", "clients", {"name": "X", "xFormat": {"type": "person"}})


def test_a_new_option_on_a_collection_choice_patches_the_collection_route():
    props = {"properties": [{"id": "pG", "name": "Genre", "xKey": "genre", "kind": "array",
                             "xFormat": {"type": "choice", "options": {}}}]}
    fx = wire(replies={**_NEST, "/collections/bafyCL/properties": props,
                       "/objects": {"objectId": "o1"}})
    c = client(fx)
    c.create_object("s1", {"name": "Dune", "collections": ["clients"],
                           "initialProperties": {"clients": {"genre": "Sci-fi"}}})
    [patch] = [p for v, p, _ in fx.calls if v == "PATCH"]
    assert patch == "/v1/spaces/s1/collections/bafyCL/properties/pG"


def test_structural_mutators_carry_the_context_page_nudge():
    fx = _missing(wire(replies={**_NEST, "/collections": {
        **_NEST["/collections"], "collectionId": "bafyNEW"}, "propId": "pNEW"}), _CTX)
    c = client(fx, nudge=True)
    made = c.create_collection("s1", {"name": "Books"})
    assert "contextPage" not in made      # no page: nothing to keep current
    # cached per space: the second mutator makes no second registry read
    assert "contextPage" not in c.delete_collection("s1", "clients")
    assert len([1 for _, p, _ in fx.calls if p.endswith(_CTX)]) == 1
    # the page exists: its id rides the nudge
    fx = wire(replies={_CTX: {"bundle": {"rootId": "ctx1"}}, **_NEST})
    c = client(fx, nudge=True)
    got = c.patch_collection("s1", "clients", {"description": "x"})["contextPage"]
    assert got["objectId"] == "ctx1" and "c.note_space_context(space" in got["hint"]
    assert c.delete_type("s1", "invoice")["contextPage"]["objectId"] == "ctx1"


def test_the_nudge_skips_hidden_definitions_noops_and_never_fails():
    fx = wire(replies={_CTX: {"bundle": {"rootId": "ctx1"}}, **_NEST,
                       "/types": {**_NEST["/types"], "typeId": "bafyNEW"}})
    c = client(fx, nudge=True)
    assert "contextPage" not in c.delete_type("s1", "store")           # hidden
    assert "contextPage" not in c.create_collection("s1", {"name": "Clients"})  # no change
    assert "contextPage" not in c.create_type(
        "s1", {"name": "Cache", "hidden": True, "body": False})
    # a failing lookup is swallowed: the mutator's result stands
    c = client(wire(replies=_NEST), nudge=True)

    def boom(space, bundle_id):
        raise type(c).__init__.__globals__["AnyError"](409, "bundle.not_ready", "syncing")
    c.get_bundle = boom
    assert c.delete_collection("s1", "clients") == {}
    # an overlay (repo) space takes no nudge and no page
    c = client(wire(replies=_NEST), nudge=True)
    c._repo_spaces = {"s1"}
    assert c.delete_collection("s1", "clients") == {}
    with pytest.raises(ValueError, match="repo spaces"):
        c.ensure_space_context("s1")


def test_collection_parent_on_create_patch_and_list():
    fx = wire(replies={**_NEST, "/collections": {**_NEST["/collections"],
                                                 "collectionId": "bafyNEW"}})
    c = client(fx)
    c.create_collection("s1", {"name": "Partners", "parent": "clients",
                               "defaultType": "invoice"})
    post = next(b for v, p, b in fx.calls if v == "POST" and p.endswith("/collections"))
    assert post == {"name": "Partners", "xKey": "partners", "parentId": "bafyCL",
                    "meta": {"defaultType": "invoice"}}
    # an existing collection is never re-parented by create
    kept = c.create_collection("s1", {"name": "Invoices", "parent": "clients"})
    assert kept["created"] is False and "parent" in kept["unchangedFields"]
    fx.calls.clear()
    assert c.patch_collection("s1", "invoices", {"parent": "clients"})["changed"] == ["parent"]
    assert ("PATCH", "/v1/spaces/s1/collections/bafyINVS", {"parentId": "bafyCL"}) in fx.calls
    c.patch_collection("s1", "enterprise", {"parent": None})
    assert ("PATCH", "/v1/spaces/s1/collections/bafyENT", {"parentId": ""}) in fx.calls
    with pytest.raises(ValueError, match="its own parent"):
        c.patch_collection("s1", "clients", {"parent": "clients"})
    with pytest.raises(ValueError, match="is a type, not a collection"):
        c.patch_collection("s1", "clients", {"parent": "invoice"})
    # defaultType: set by xKey, cleared with None
    c.patch_collection("s1", "clients", {"defaultType": "invoice"})
    assert fx.calls[-1][2] == {"meta": {"defaultType": "invoice"}}
    c.patch_collection("s1", "invoices", {"defaultType": None})
    assert fx.calls[-1][2] == {"meta": {"defaultType": ""}}
    rows = {r["xKey"]: r["parent"] for r in c.list_collections("s1")}
    assert rows["enterprise"] == "clients" and rows["clients"] is None


def test_create_object_takes_the_collections_default_type():
    fx = wire(replies={**_NEST, "/objects": {"objectId": "o1"}})
    c = client(fx)
    assert c.create_object("s1", {"name": "INV-1", "collections": ["invoices"]})["type"] \
        == "invoice"
    assert fx.calls[-1][2]["type"] == "bafyINV"
    # no defaultType among the collections: a page, nothing echoed
    out = c.create_object("s1", {"name": "Acme", "collections": ["clients"]})
    assert "type" not in out and fx.calls[-1][2]["type"] == "page"
    # an explicit type wins
    c.create_object("s1", {"name": "x", "type": "page", "collections": ["invoices"]})
    assert fx.calls[-1][2]["type"] == "page"


def test_normalize_keeps_direct_collections_when_an_ancestor_adds_one():
    fx = wire(replies={**_NEST, "/objects/query": {"records": [
        {"id": "o1", "any": {"name": "Acme", "type": "page",
                             "collections": ["bafyENT", "bafyCL"],
                             "directCollections": ["bafyENT"]}}]}})
    [rec] = client(fx).query_objects("s1")
    assert rec["any"]["collections"] == ["enterprise", "clients"]
    assert rec["any"]["directCollections"] == ["enterprise"]
    # a trashed object: `bin` alone does not make the lists differ
    fx = wire(replies={**_NEST, "/objects/query": {"records": [
        {"id": "o1", "any": {"type": "page", "collections": ["bafyCL", "bin"],
                             "directCollections": ["bafyCL"]}}]}})
    [rec] = client(fx).query_objects("s1")
    assert "directCollections" not in rec["any"]


def test_default_type_dedupes_by_type_id_without_a_refetch():
    two = {**_NEST, "/collections": {"collections": [
        {"id": "bafyA", "name": "A", "xKey": "a", "meta": {"defaultType": "invoice"}},
        {"id": "bafyB", "name": "B", "xKey": "b", "meta": {"defaultType": "bafyINV"}},
        {"id": "bafyC", "name": "C", "xKey": "c", "meta": {"defaultType": "gone"}}]},
        "/objects": {"objectId": "o1"}}
    fx = wire(replies=two)
    c = client(fx)
    # the same type named by xKey and by id is ONE type
    assert c.create_object("s1", {"name": "x", "collections": ["a", "b"]})["type"] == "invoice"
    # a handle no type carries reads as absent, and costs no second listing
    n = len(fx.calls)
    assert "type" not in c.create_object("s1", {"name": "y", "collections": ["c"]})
    assert [p for v, p, _ in fx.calls[n:] if v == "GET"] == []


def test_app_state_does_not_require_a_superseded_bundle_row():
    # the catalog lists project/v1 beside project/v2 (which supersedes
    # it): a space set up on v2 holds no v1 row and is still installed
    c = client(wire())
    u = {"id": "tasks", "bundles": [
        {"id": "system:task/v1"},
        {"id": "system:project/v2", "supersedes": ["system:project/v1"]},
        {"id": "system:project/v1"},
        {"id": "system:tasks/v1", "miniapp": {}}]}
    reg = {i: {"id": i, "rootId": "r" + i} for i in
           ("system:task/v1", "system:project/v2", "system:tasks/v1")}
    assert c._app_state(u, reg, [])["installed"] is True
    reg_old = {i: {"id": i} for i in ("system:task/v1", "system:project/v1", "system:tasks/v1")}
    assert c._app_state(u, reg_old, [])["installed"] is True
    del reg["system:task/v1"]
    assert c._app_state(u, reg, [])["installed"] is False


# --- nesting safety: a change must not hide values without a yes ----------------

def _nested_fx(direct, values=True, extra=None):
    rec = {"id": "o1", "any": {"type": "page", "directCollections": direct,
                               "collections": ["bafyENT", "bafyCL"]}}
    if values:
        rec["bafyCL"] = {"pS": ["lead"]}
    return wire(replies={**_NEST, "/objects/query": {"records": [rec]},
                         "/objects/o1": {"record": rec}, **(extra or {})})


def test_remove_from_a_child_keeps_the_object_in_the_parent():
    fx = _nested_fx(["bafyENT"])
    c = client(fx)
    assert c.remove_from_collection("s1", "o1", "enterprise") == {"keptIn": ["clients"]}
    writes = [(v, p.rsplit("/", 1)[-1]) for v, p, _ in fx.calls if v in ("POST", "DELETE")]
    assert writes == [("POST", "bafyCL"), ("DELETE", "bafyENT")]   # filed first, then unfiled
    # already filed under the parent by hand: nothing to keep
    fx = _nested_fx(["bafyENT", "bafyCL"])
    assert client(fx).remove_from_collection("s1", "o1", "enterprise") == {}
    assert [v for v, _, _ in fx.calls if v == "POST"] == []
    # the caller's word: out of the parents too
    fx = _nested_fx(["bafyENT"], values=False)
    assert client(fx).remove_from_collection("s1", "o1", "enterprise",
                                             keep_parent=False) == {}
    assert [v for v, _, _ in fx.calls if v == "POST"] == []
    # … refused while it holds filled values under a parent, until the value is repeated
    fx = _nested_fx(["bafyENT"])
    c = client(fx)
    for bad in (False, True, 1, "clients:2"):
        with pytest.raises(ValueError, match=r'keep_parent=False.*\(clients:1\).*Nothing was'):
            c.remove_from_collection("s1", "o1", "enterprise", keep_parent=False, confirm=bad)
    assert not [1 for v, _, _ in fx.calls if v == "DELETE"]
    assert c.remove_from_collection("s1", "o1", "enterprise", keep_parent=False,
                                    confirm="clients:1") == {}
    assert [p.rsplit("/", 1)[-1] for v, p, _ in fx.calls if v == "DELETE"] == ["bafyENT"]
    # a flat collection: no read of the object, the old wire
    fx = _nested_fx(["bafyINVS"])
    assert client(fx).remove_from_collection("s1", "o1", "invoices") == {}
    assert not [p for _, p, _ in fx.calls if p.endswith("/objects/o1")]


def test_un_nesting_that_hides_values_needs_confirm():
    fx = _nested_fx(["bafyENT"])
    c = client(fx)
    with pytest.raises(ValueError, match=r"hide values.*1 from clients.*confirm='clients:1' "):
        c.patch_collection("s1", "enterprise", {"parent": None})
    # the value is the interlock: True, a number, or another text is refused the same way
    for bad in (True, 1, "yes"):
        with pytest.raises(ValueError, match="confirm='clients:1' "):
            c.patch_collection("s1", "enterprise", {"parent": None}, confirm=bad)
    assert not [1 for v, _, _ in fx.calls if v == "PATCH"]
    out = c.patch_collection("s1", "enterprise", {"parent": None}, confirm="clients:1")
    assert "1 from clients" in out["warning"] and "no longer shown" in out["warning"]
    assert ("PATCH", "/v1/spaces/s1/collections/bafyENT", {"parentId": ""}) in fx.calls
    # members leave the parent but hold no values there: done, with the warning
    fx = _nested_fx(["bafyENT"], values=False)
    out = client(fx).patch_collection("s1", "enterprise", {"parent": None})
    assert out["warning"].startswith("objects left collections: 1 from clients (")
    # the member is in the parent by hand too: nothing leaves, no warning
    fx = _nested_fx(["bafyENT", "bafyCL"])
    assert "warning" not in client(fx).patch_collection("s1", "enterprise", {"parent": None})
    # nesting a flat collection hides nothing: no member read at all
    fx = _nested_fx(["bafyINVS"])
    client(fx).patch_collection("s1", "invoices", {"parent": "clients"})
    assert not [1 for v, p, _ in fx.calls if p.endswith("/objects/query")]


def test_deleting_a_nested_collection_needs_confirm_a_flat_one_does_not():
    fx = _nested_fx(["bafyENT"])
    c = client(fx)
    with pytest.raises(ValueError, match="delete_collection.*would hide values"):
        c.delete_collection("s1", "enterprise")
    assert not [1 for v, _, _ in fx.calls if v == "DELETE"]
    with pytest.raises(ValueError, match="confirm='clients:1' "):
        c.delete_collection("s1", "enterprise", confirm=True)
    out = c.delete_collection("s1", "enterprise", confirm="clients:1")
    assert "1 from enterprise" in out["warning"] and "1 from clients" in out["warning"]
    # the parent of a child: its members through the child leave it
    fx = _nested_fx(["bafyENT"])
    with pytest.raises(ValueError, match="1 from clients"):
        client(fx).delete_collection("s1", "clients")
    # flat, members without values there: deleted at once, with the warning
    fx = _nested_fx(["bafyINVS"])
    out = client(fx).delete_collection("s1", "invoices")
    assert out["warning"].startswith("objects left collections: 1 from invoices")
    # flat, members WITH values under it: refused until the number is repeated
    fx = _nested_fx(["bafyCL"])
    with pytest.raises(ValueError, match="deleting .clients. would hide.*confirm='clients:1' "):
        client(fx).delete_collection("s1", "clients")
    assert client(fx).delete_collection("s1", "clients", confirm="clients:1")["warning"]
    # empty: nothing to say
    fx = wire(replies=_NEST)
    assert client(fx).delete_collection("s1", "invoices") == {}


def test_the_guard_refuses_past_the_member_cap_even_without_values():
    recs = [{"id": f"o{i}", "any": {"type": "page", "directCollections": ["bafyENT"]}}
            for i in range(1000)]
    fx = wire(replies={**_NEST, "/objects/query": {"records": recs}})
    c = client(fx)
    with pytest.raises(ValueError, match=r"there are more.*confirm=1000 "):
        c.patch_collection("s1", "enterprise", {"parent": None})
    assert c.patch_collection("s1", "enterprise", {"parent": None}, confirm=1000)["warning"]


def test_remove_from_a_parent_held_through_a_child_says_so():
    fx = _nested_fx(["bafyENT"])
    c = client(fx)
    assert c.remove_from_collection("s1", "o1", "clients") == {
        "removed": False, "heldThrough": ["enterprise"]}
    assert not [1 for v, _, _ in fx.calls if v in ("POST", "DELETE")]


def test_get_space_context_reads_the_catalog_fresh():
    fx = wire(replies={**_NEST, **_AGG})
    c = client(fx)
    c.list_collections("s1")
    c._catalog("s1")
    n = len(fx.calls)
    c.get_space_context("s1", counts=False, props=False)
    assert len([1 for v, p, _ in fx.calls[n:] if p.endswith("/collections")]) == 1


def test_member_values_are_checked_against_the_roster():
    props = {"properties": [{"id": "pM", "name": "Owner", "xKey": "owner", "kind": "array",
                             "xFormat": {"type": "member"}}]}
    fx = wire(replies={**_NEST, "/collections/bafyCL/properties": props,
                       "/members": {"members": [
                           {"identity": "A1", "name": "Ann", "status": "removed"},
                           {"identity": "A2", "name": "Ann", "status": "active"},
                           {"identity": "B1", "name": "Bob", "status": "active"},
                           {"identity": "B2", "name": "Bob", "status": "active"}]},
                       "/objects": {"objectId": "o1"}})
    c = client(fx)

    def write(v):
        c.create_object("s1", {"name": "x", "collections": ["clients"],
                               "initialProperties": {"clients": {"owner": v}}})
        return fx.calls[-1][2]["initialProperties"]["bafyCL"]["pM"]
    assert write("Ann") == ["any://u/A2"]            # the active one wins
    assert write("any://u/B2") == ["any://u/B2"]     # a roster uri passes
    with pytest.raises(ValueError, match="matches 0"):
        write("any://u/NOBODY")                      # a uri of no member does not
    with pytest.raises(ValueError, match=r"matches 2: Bob \(any://u/B1\), Bob \(any://u/B2\)"):
        write("Bob")


def test_doubled_context_headings_are_reported_and_healed():
    doubled = ("## Purpose\n\n## Purpose\n\n- a\n\n## Do not\n\n## Do not\n\n"
               "## Notes\n\nx\n\n## Notes\n\ny")

    def h(i, text):
        return {"id": i, "type": "heading", "text": text, "style": {"level": 2}, "nav": {}}

    def line(i, text):
        return {"id": i, "type": "paragraph", "text": text, "nav": {}}
    blocks = {"records": [h("b1", "Purpose"), h("b2:1", "Purpose"), line("b3", "a"),
                          h("b4", "Do not"), h("b5", "Do not"),
                          h("b6", "Notes"), line("b7", "x"), h("b8", "Notes"), line("b9", "y")]}
    fx = wire(replies={"/bundles": {"bundles": [{"id": "bao.context/v1", "rootId": "ctx1"}],
                                    "bundle": {"rootId": "ctx1"}, "installed": False},
                       "/editor_blocks/markdown": {"content": doubled, "version": "v1"},
                       "/v1/spaces/s1/query": blocks, **_NEST})
    c = client(fx)
    c._collection = lambda space, oid, dataset, _retried=False: "editor_blocks"
    assert "ensure_space_context" in c.get_space_context("s1", counts=False)["doubledHeadings"]
    out = c.ensure_space_context("s1")
    assert out["created"] is False and out["healed"] == 3
    gone = [p.rsplit("/", 1)[-1] for v, p, _ in fx.calls if v == "DELETE"]
    # the model-checked rule: the FIRST copy always stays, every later copy
    # that directly follows a copy (only lines between) goes, no line is
    # touched — which copy stays never depends on lines, so two devices
    # delete the same blocks. The colon of a block id stays as it is.
    assert gone == ["b2:1", "b5", "b8"]


def test_heal_leaves_copies_with_another_heading_between_them():
    def h(i, text):
        return {"id": i, "type": "heading", "text": text, "style": {"level": 2}, "nav": {}}
    fx = wire(replies={"/v1/spaces/s1/query": {"records": [
        h("b1", "Purpose"), h("b2", "Do not"), h("b3", "Purpose")]}, **_NEST})
    c = client(fx)
    c._collection = lambda space, oid, dataset, _retried=False: "editor_blocks"
    assert c._heal_context("s1", "ctx1", "## Purpose\n## Do not\n## Purpose") == 0
    assert not [1 for v, _, _ in fx.calls if v == "DELETE"]


def test_app_rows_carry_the_link_of_their_root():
    fx = wire(replies={"/objects/query": {"records": [
        {"id": "root1", "any": {"name": "Tasks"}, "miniapp": {"bundle": "system:tasks/v1"}}]}})
    [row] = client(fx).list_apps(SID)
    assert row["link"] == f"any://o/{SID}/root1" and row["rootId"] == "root1"


# --- note_space_context: one line under the right heading -----------------------

def _page_fx(extra_rows=(), heads=("Purpose", "Where things go", "Conventions",
                                    "Decisions", "Do not")):
    rows = [{"id": f"h{i}", "type": "heading", "text": t, "style": {"level": 2},
             "nav": {"pos": f"a{i * 2}"}} for i, t in enumerate(heads)]
    rows = sorted([*rows, *extra_rows], key=lambda r: r["nav"]["pos"])
    fx = wire(replies={"/bundles": {"bundle": {"rootId": "ctx1"}, "installed": False},
                       "/editor_blocks/markdown": {"content": "## Purpose", "version": "v1"},
                       "/v1/spaces/s1/query": {"records": rows}, **_NEST})
    c = client(fx)
    c._collection = lambda space, oid, dataset, _retried=False: "editor_blocks"
    c._check_body = lambda space, oid: None
    return c, fx


def _line(i, pos, text, kind="list_item"):
    return {"id": i, "type": kind, "text": text, "nav": {"pos": pos}}


def test_note_space_context_adds_a_bullet_at_the_end_of_its_section():
    c, fx = _page_fx([_line("w1", "a3", "Books: what we read")])
    out = c.note_space_context("s1", "where", "- Films: what we watched")
    # an empty Purpose is named in the result of a write to another section
    assert 'note_space_context(space, "purpose"' in out.pop("purposeEmpty")
    assert out == {"objectId": "ctx1", "section": "where", "changed": True}
    c1, _ = _page_fx([_line("p1", "a1", "Our reading", "paragraph")])
    assert "purposeEmpty" not in c1.note_space_context("s1", "where", "Films: watched")
    v, path, body = fx.calls[-1]
    assert (v, path.rsplit("/", 1)[-1]) == ("POST", "blocks")
    assert body["type"] == "list_item" and body["text"] == "Films: what we watched"
    assert "a3" < body["nav"]["pos"] < "a4"     # after the last line, before Conventions
    assert not [1 for v, _, _ in fx.calls if v == "PUT"]   # never a whole-page write
    # the last section: after its heading; the heading text and a number name a section too
    c.note_space_context("s1", "Do not", "Never delete books", user_rule=True)
    assert fx.calls[-1][2]["nav"]["pos"] > "a8"
    c.note_space_context("s1", 3, "Ratings are 1 to 5")
    assert "a4" < fx.calls[-1][2]["nav"]["pos"] < "a6"
    # the same line twice writes nothing
    n = len([1 for _, p, _ in fx.calls if p.endswith("/blocks")])
    assert c.note_space_context("s1", "where", "Books: what we read")["changed"] is False
    assert len([1 for _, p, _ in fx.calls if p.endswith("/blocks")]) == n


def test_note_space_context_replaces_and_removes_one_line():
    c, fx = _page_fx([_line("w1", "a3", "Clients: who we sell to"),
                      _line("w2", "a3V", "Films: what we watched"),
                      _line("p1", "a1", "Family library", "paragraph")])
    c.note_space_context("s1", "where", "Customers: who we sell to", replaces="Clients")
    assert fx.calls[-1] == ("PATCH", "/v1/spaces/s1/objects/ctx1/editor/editor_blocks/blocks/w1",
                            {"set": {"text": "Customers: who we sell to"}})
    c.note_space_context("s1", "where", None, replaces="films")
    assert fx.calls[-1][:2] == (
        "DELETE", "/v1/spaces/s1/objects/ctx1/editor/editor_blocks/blocks/w2")
    # Purpose is one line: a new one replaces it
    c.note_space_context("s1", "purpose", "Our reading and films")
    assert fx.calls[-1][1].endswith("/blocks/p1")
    with pytest.raises(ValueError, match="0 lines under .where. contain .Nope..*Clients"):
        c.note_space_context("s1", "where", "x", replaces="Nope")
    with pytest.raises(ValueError, match="2 lines"):
        c.note_space_context("s1", "where", "x", replaces="wh")


def test_note_space_context_refusals():
    c, fx = _page_fx()
    for args, kw, msg in (
            (("do_not", "Never nest collections"), {}, "user_rule=True"),
            (("where", "Books go to `reading_list`"), {}, "schema or inventory"),
            (("where", "See any://o/s/x"), {}, "schema or inventory"),
            (("where", "a\nb"), {}, "ONE line"),
            (("where", "x" * 201), {}, "ONE line"),
            (("sideways", "x"), {}, "not one of"),
            (("where", None), {}, "pass a `line`")):
        with pytest.raises(ValueError, match=msg):
            c.note_space_context("s1", *args, **kw)
    assert not fx.calls        # refused before any read or write


def test_note_space_context_finds_translated_headings_by_position():
    c, fx = _page_fx(heads=("Zweck", "Wo was hingehört", "Konventionen",
                            "Entscheidungen", "Nicht tun"))
    c.note_space_context("s1", "conventions", "Bewertung von 1 bis 5")
    assert "a4" < fx.calls[-1][2]["nav"]["pos"] < "a6"
    c, _ = _page_fx(heads=("Purpose", "Notes"))
    with pytest.raises(ValueError, match="five"):
        c.note_space_context("s1", "decisions", "x")


def test_hints_name_note_space_context():
    fx = wire(replies={_CTX: {"bundle": {"rootId": "ctx1"}}, **_NEST, "propId": "p1"})
    c = client(fx, nudge=True)
    assert 'c.note_space_context(space, "where"' in c.patch_collection(
        "s1", "clients", {"description": "x"})["contextPage"]["hint"]
    assert "c.note_space_context(space" in c.add_property(
        "s1", "clients", {"name": "Region"})["contextPage"]["hint"]


def test_lexid_between_and_ascii_slugs():
    g = load(wire())
    between, slug = g["_lexid_between"], g["_slugify_xkey"]
    for a, b in (("a0", "a2"), ("a0", "a1"), ("a", "a01"), ("", "a0"), ("a3", "a3V"), ("Zz", "a")):
        assert a < between(a, b) < b, (a, b)
    assert between("a5", "") > "a5" and between("a5", "a5") > "a5"
    assert slug("Книги") == "knigi" and slug("Bücher") == "buecher"
    assert slug("Straße der Öfen") == "strasse_der_oefen"
    assert slug("Список Дел") == "spisok_del" and slug("Café") == "cafe"
    assert slug("Agent Memory") == "agent_memory" and slug("ComicBook") == "comic_book"
    assert slug("本") == "u672c" and slug("本").isascii()


def test_a_definition_minted_under_the_old_slug_is_reused():
    fx = wire(replies={**_NEST, "/collections": {"collections": [
        {"id": "bafyK", "name": "Книги", "xKey": "книги"}], "collectionId": "bafyNEW"}})
    c = client(fx)
    out = c.create_collection("s1", {"name": "Книги"})
    assert (out["xKey"], out["created"]) == ("книги", False)
    out = c.create_collection("s1", {"name": "Фильмы"})
    assert (out["xKey"], out["created"]) == ("filmy", True)


# --- second trace audit: N7 a–c, N1 --------------------------------------------

def test_relation_by_name_resolves_the_keys_of_its_filter():
    props = {"properties": [{"id": "pA", "name": "Author", "xKey": "author", "kind": "array",
                             "xFormat": {"type": "relation", "relation": {
                                 "filter": json.dumps({"any.collections": "invoices"})}}}]}
    fx = wire(replies={**_NEST, "/collections/bafyCL/properties": props,
                       "/objects/query": {"records": [{"id": "oA", "any": {"name": "Ann"}}]},
                       "/objects": {"objectId": "o1"}})
    c = client(fx)
    c.create_object("s1", {"name": "Dune", "collections": ["clients"],
                           "initialProperties": {"clients": {"author": "Ann"}}})
    lookup = next(b for v, p, b in fx.calls if p.endswith("/objects/query"))
    # the stored condition names the collection by xKey; the wire takes its id
    assert {"any.collections": "bafyINVS"} in lookup["filter"]["$and"]
    assert fx.calls[-1][2]["initialProperties"]["bafyCL"] == {"pA": ["any://oA"]}


def test_icon_inside_the_any_group_is_normalized():
    fx = wire(replies={**_NEST, "/objects": {"objectId": "o1"}})
    c = client(fx)
    top = c.create_object("s1", {"name": "A", "icon": {"emoji": "🥞"}}) and fx.calls[-1][2]
    want = top["initialProperties"]["any"]["icon"]
    assert want.startswith("icon:v2:")
    for draft in ({"emoji": "🥞"}, "🥞", want):
        c.create_object("s1", {"initialProperties": {"any": {"name": "A", "icon": draft}}})
        assert fx.calls[-1][2]["initialProperties"]["any"]["icon"] == want
    c.update_object("s1", "o1", {"any": {"icon": {"emoji": "🥞"}}})
    assert fx.calls[-1][2] == {"patch": {"icon": want}}


def test_patch_property_takes_the_relation_filter_as_a_dict():
    props = {"properties": [{"id": "pA", "name": "Author", "xKey": "author", "kind": "array",
                             "xFormat": {"type": "relation"}}]}
    fx = wire(replies={**_NEST, "/collections/bafyCL/properties": props})
    c = client(fx)
    c.patch_property("s1", "clients", "author",
                     set={"xFormat.relation.filter": {"any.collections": "invoices"}})
    assert fx.calls[-1][2] == {"set": {"xFormat.relation.filter":
                                       json.dumps({"any.collections": "invoices"})}}
    with pytest.raises(ValueError, match="only xFormat.relation.filter"):
        c.patch_property("s1", "clients", "author", set={"xFormat.config": {"multiple": True}})


def test_ensure_space_context_result_explains_itself():
    fx = wire(replies={"/bundles": {"bundle": {"rootId": "ctx1"}, "installed": False},
                       "/editor_blocks/markdown": {"content": "## Purpose\n\nBooks",
                                                   "version": "v1"}, **_NEST})
    out = client(fx).ensure_space_context(SID)
    assert list(out)[0] == "link" and out["link"] == f"any://o/{SID}/ctx1"
    assert out["objectId"] == out["id"] == "ctx1" and out["created"] is False
    assert out["markdown"] == "## Purpose\n\nBooks"
    assert client(fx).update_object(SID, "o1", {"name": "x"})["link"] == f"any://o/{SID}/o1"


# --- impact guards on retype / delete_type / delete_property; page cap; bin (UPDATE 8) ---

_INV_PROPS = {"/bafyINV/properties": {"properties": [
    {"id": "pAMT", "name": "Amount", "xKey": "amount", "kind": "number"},
    {"id": "pDUE", "name": "Due", "xKey": "due", "kind": "date"}]}}


def test_set_type_refuses_to_hide_filled_values_until_the_number_is_confirmed():
    rec = {"id": "o1", "any": {"type": "bafyINV", "name": "Inv 7"},
           "bafyINV": {"pAMT": 120, "pDUE": ""}}
    fx = wire(replies={"/objects/o1": {"record": rec}, **_INV_PROPS, **_NEST})
    c = client(fx)
    with pytest.raises(ValueError, match=r"1 filled value.*Amount.*confirm=1 \(that number"):
        c.set_type("s1", "o1", "page")
    with pytest.raises(ValueError, match="Nothing was changed"):
        c.set_type("s1", "o1", "page", confirm=True)
    assert not [1 for v, p, _ in fx.calls if v == "POST" and "/type/" in p]
    assert c.set_type("s1", "o1", "page", confirm=1) == {"hidden": ["Amount"]}
    assert [1 for v, p, _ in fx.calls if v == "POST" and p.endswith("/o1/type/page")]


def test_set_type_is_free_when_the_old_type_owns_no_filled_value():
    rec = {"id": "o1", "any": {"type": "page", "name": "Note"}, "bafyINV": {"pAMT": None}}
    fx = wire(replies={"/objects/o1": {"record": rec}, **_NEST})
    assert client(fx).set_type("s1", "o1", "invoice") == {}
    assert not [1 for _, p, _ in fx.calls if "/properties/" in p and "/type/" not in p]


def test_delete_type_refuses_while_objects_hold_values_under_it():
    rows = [{"id": "o1", "any": {"type": "bafyINV"}, "bafyINV": {"pAMT": 5}},
            {"id": "o2", "any": {"type": "bafyINV"}, "bafyINV": {}},
            {"id": "o3", "any": {"type": "bafyINV"}, "bafyINV": {"pDUE": "2026-01-01"}}]
    fx = wire(replies={"/objects/query": {"records": rows}, **_INV_PROPS, **_NEST})
    c = client(fx)
    with pytest.raises(ValueError, match=r"2 of 3 object.*Amount, Due.*confirm=2"):
        c.delete_type("s1", "invoice")
    assert not [1 for v, _, _ in fx.calls if v == "DELETE"]
    assert c.delete_type("s1", "invoice", confirm=2) == {"hiddenOn": 2}
    assert [1 for v, p, _ in fx.calls if v == "DELETE" and p.endswith("/types/bafyINV")]
    # no filled value: no refusal, one query
    fx2 = wire(replies={"/objects/query": {"records": rows[1:2]}, **_NEST})
    assert client(fx2).delete_type("s1", "invoice") == {}


def test_delete_property_refuses_while_objects_hold_a_value_in_it():
    rows = [{"id": "o1", "bafyINV": {"pAMT": 5}}, {"id": "o2", "bafyINV": {"pAMT": None}}]
    fx = wire(replies={"/objects/query": {"records": rows}, **_INV_PROPS, **_NEST})
    c = client(fx)
    with pytest.raises(ValueError, match=r'1 object\(s\) hold a value in "amount".*confirm=1'):
        c.delete_property("s1", "invoice", "amount")
    assert not [1 for v, _, _ in fx.calls if v == "DELETE"]
    assert c.delete_property("s1", "invoice", "amount", confirm=1) == {"orphanedValues": 1}
    q = [b for v, p, b in fx.calls if p.endswith("/objects/query")][-1]
    assert q["filter"] == {"bafyINV.pAMT": {"$exists": True}}
    fx2 = wire(replies={**_INV_PROPS, **_NEST})
    assert client(fx2).delete_property("s1", "invoice", "due") == {}


def test_delete_property_of_a_kind_change_leftover_counts_only_unmoved_values():
    props = {"/bafyINV/properties": {"properties": [
        {"id": "pNEW", "name": "Author", "xKey": "author", "kind": "array"},
        {"id": "pOLD", "name": "Author", "xKey": "author_old", "kind": "string"}]}}
    moved = [{"id": "o1", "bafyINV": {"pOLD": "Herbert", "pNEW": ["a1"]}},
             {"id": "o2", "bafyINV": {"pOLD": "Gibson", "pNEW": ["a2"]}}]
    # every value has a counterpart under the new property: nothing is lost, no refusal
    fx = wire(replies={"/objects/query": {"records": moved}, **props, **_NEST})
    assert client(fx).delete_property("s1", "invoice", "author_old") == {}
    assert [1 for v, p, _ in fx.calls if v == "DELETE" and p.endswith("/pOLD")]
    # one object's value has not moved: refused with that count
    rows = [*moved, {"id": "o3", "bafyINV": {"pOLD": "Tolkien", "pNEW": []}}]
    fx = wire(replies={"/objects/query": {"records": rows}, **props, **_NEST})
    with pytest.raises(ValueError, match=r"1 object\(s\) hold a value.*confirm=1"):
        client(fx).delete_property("s1", "invoice", "author_old")
    assert not [1 for v, _, _ in fx.calls if v == "DELETE"]


def test_note_space_context_refuses_a_line_that_takes_the_page_over_400_words():
    big = [_line(f"w{i}", f"a3{chr(65 + i)}", " ".join(["word"] * 49)) for i in range(8)]
    c, fx = _page_fx(big)
    with pytest.raises(ValueError, match="over 400.*The page is a map: drop a line"):
        c.note_space_context("s1", "conventions", "one two three four five six seven")
    assert not [1 for v, p, _ in fx.calls if v == "POST" and p.endswith("/blocks")]
    # a line that makes the page shorter is always allowed
    c1, _ = _page_fx([*big, _line("k1", "a5", "keep " * 12)])
    assert c1.note_space_context("s1", "conventions", "short", replaces="keep")["changed"]
    c2, fx2 = _page_fx(big[:1])
    assert c2.note_space_context("s1", "conventions", "a short rule")["changed"] is True


def test_search_marks_a_hit_that_sits_in_the_bin():
    fx = wire(replies={
        "/search": {"hits": [{"objectId": "o1", "score": 1}, {"objectId": "o2", "score": 1}]},
        "/objects/query": {"records": [
            {"id": "o1", "any": {"name": "Gone", "type": "page", "collections": ["bin"]}},
            {"id": "o2", "any": {"name": "Here", "type": "page", "collections": []}}]},
        **_NEST})
    hits = client(fx).search("s1", "x")["hits"]
    assert hits[0].get("inBin") is True and "inBin" not in hits[1]


def test_confirm_binds_to_the_owners_it_was_announced_for():
    # two owners hide values: the value to repeat names each owner with its count,
    # so the same total over other owners (the state changed since) is refused
    c = client(wire(replies=_NEST))
    impact = {"left": {"a": 2, "b": 1}, "hidden": {"a": 2, "b": 1}, "capped": False, "n": 3}
    for bad in (3, True, "a:1,b:2", "a:3"):
        with pytest.raises(ValueError, match=r"confirm='a:2,b:1' \(exactly that text"):
            c._nesting_guard("s1", "delete_collection", "x", impact, bad)
    assert c._nesting_guard("s1", "delete_collection", "x", impact, "a:2,b:1")
    # one owner: its name rides too, so the same count under another owner fails
    one = {"left": {"a": 2}, "hidden": {"a": 2}, "capped": False, "n": 2}
    for bad in (2, "b:2"):
        with pytest.raises(ValueError, match=r"confirm='a:2' \(exactly that text"):
            c._nesting_guard("s1", "delete_collection", "x", one, bad)
    assert c._nesting_guard("s1", "delete_collection", "x", one, "a:2")
