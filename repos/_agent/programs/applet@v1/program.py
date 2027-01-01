"""Write and manage custom mini apps — embeddable HTML/JS apps of your own.

In every message to the user, progress lines too, it is a "mini app";
"applet" is only this program's name. One applet = one object
addressed by NAME, a slug that never changes (lowercase, no spaces,
e.g. "coin-flipper"); the user sees its `title` and `icon`, agents
read its `description`. `source` (full HTML),
`state` (JSON) and `readme` are separate fields: a state write never
rewrites the source. Prefer `edit()` for small changes and
`get_source(..., frm=, to=)` for big reads. Authoring contract:
`help(ma.create)`.
"""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# ADR-008 §6. `applet` is a harness-declared hidden USER type (xKey
# `applet`) this program — its writer — ensures per space (ADR-017
# §1, ADR-027 §2); content lives in its dataset `applet` (one part,
# declared without a search mapping: HTML is code, never indexed),
# single record "main", flat string fields; writes are per-field $set
# ops — the key resolves to the app object's collection. The type's
# second dataset, `data`, holds the records the mini app itself keeps
# (`any.data.*` in the frame); no function here reads it. Every
# source write runs the runtime-script guard: author
# copies of the `_RUNTIME_SCRIPTS` tags are stripped and all of them
# are prepended in load order (they must precede the author's inline
# script).
#
# The object's `any` group holds what a client draws and `list_apps`
# reads (name = the title, description, icon); the record holds `slug`
# (the address), `sourceDigest` (the digest of the current source,
# written with every source write) and `descriptionFor` (the digest of
# the source the description was written for).

import hashlib
import json
import re

_TYPE = "applet"
_DATASET = "applet"
_RECORD = "main"
# hidden and bodiless: the source is a dataset record, not a body
_TYPE_DECL = {"name": "Mini app", "xKey": _TYPE, "hidden": True, "body": False}
_DATASET_DECL = {
    "key": _DATASET, "displayName": "Mini app",
    "idRule": "user", "deleteBy": "anyone", "dynamic": True,
    "fields": [{"key": "source", "kind": "string", "mutableBy": "any"},
               {"key": "state", "kind": "string", "mutableBy": "any"},
               {"key": "readme", "kind": "string", "mutableBy": "any"},
               {"key": "layout", "kind": "string", "mutableBy": "any"},
               {"key": "slug", "kind": "string", "mutableBy": "any"},
               {"key": "sourceDigest", "kind": "string", "mutableBy": "any"},
               {"key": "descriptionFor", "kind": "string", "mutableBy": "any"}]}
_DATA_DECL = {
    "key": "data", "displayName": "Mini app data",
    "idRule": "user", "deleteBy": "anyone", "dynamic": True, "fields": []}
_ensured = set()
_data_ensured = set()   # spaces whose type has the `data` dataset, this run
_slugs = {}   # object id -> its slug; a slug never changes

_DESCRIPTION_MIN = 40
_DESCRIPTION_RULE = (
    f"a description (at least {_DESCRIPTION_MIN} characters) is required. It is for "
    "agents: say what the mini app is for, its screens, its main flows, and where "
    "its data lives")
_STALE_WARNING = "description may be stale"
_ICON_RULE = ('an icon is required: {"glyph": "<Lucide icon name, e.g. timer>"}, or '
              '{"emoji": "🌱"} / {"picture": "<any://f/… link of an image>"} when the '
              'user asks for one')

# the argument -> the record field: "document" is the empty default
_LAYOUTS = {"app": "app", "document": ""}
_LAYOUT_RULE = 'layout must be "app" or "document"'

# the embed loads these by relative src; they must precede the
# author's inline <script>, react before react-dom; any.js defines
# `window.any`. The client injects the same list in the same order.
_RUNTIME_SCRIPTS = ["react.js", "react-dom.js", "useAnytypeState.js", "any.js"]


# A call the frame's `connect-src 'none'` can only fail (ADR-008 §6).
# Names in text do not count: `fetch` / `sendBeacon` need their `(`, a
# constructor needs `new` or the global object before it.
_NETWORK_RX = re.compile(
    r"(?<![\w$.-])(fetch)\("
    r"|\b(?:window|self|globalThis)\??\.(fetch)\("
    r"|\b(?:new\s+|(?:window|self|globalThis)\??\.)(XMLHttpRequest|WebSocket|EventSource)\b"
    r"|\b(sendBeacon)\(")

# The frame's sandbox has no `allow-forms`, so a submit event never
# fires (ADR-008 §6): a form element, or a submit handler set as an
# attribute, a prop, a property or a listener. A function that is only
# named onSubmit passes.
_FORM_RX = re.compile(
    r"(<form)[\s/>]"
    r"|(?:\bcreateElement|(?<![\w$.])h)\(\s*[\"'`](form)[\"'`]"
    r"|\b(onsubmit)(?:[\"']?:|\s*=\s*[\"'{])"
    r"|\.(onsubmit)\s*=(?!=)"
    r"|\baddEventListener\(\s*[\"'`](submit)[\"'`]", re.IGNORECASE)

# after the open tag's `>`: an empty body, the close tag, the rest of its line
_TAG_END_RX = re.compile(r"\s*</script>[ \t]*\n?")


def _strip_tag(html, name):
    """(html, n): drop every empty `<script src="./name">` element with
    its indentation and line. One forward pass over the `<script` open
    tags, each read up to its first `>`: the source may be any member's,
    and a `[ \\t]*<script[^>]*src=` regex went quadratic on a run of
    blanks or of `<script ` (minutes at the server's body cap).
    """
    src_rx = re.compile(r"src=[\"']\./" + re.escape(name) + r"[\"']")
    out, n, kept, scan = [], 0, 0, 0
    while True:
        start = html.find("<script", scan)
        if start < 0:
            break
        close = html.find(">", start + len("<script"))
        if close < 0:
            break
        scan = close + 1
        end = _TAG_END_RX.match(html, scan)
        if end is None or not src_rx.search(html, start, close):
            continue
        line = start
        while line > kept and html[line - 1] in " \t":
            line -= 1
        out.append(html[kept:line])
        kept = scan = end.end()
        n += 1
    out.append(html[kept:])
    return "".join(out), n


def _client():
    return use("any@v1")  # noqa: F821 - guest global


def _has_store(c, space):
    return any((t.get("xKey") or t.get("key")) == _TYPE
               for t in c.list_types(space))


def _ensure_store(c, space):
    """Idempotently declare the `applet` type + datasets (cached per run,
    keyed by the resolved space id — `space` may be a spaceConfig).
    """
    key = space if isinstance(space, str) else repr(space)
    if key in _ensured:          # the raw handle first: no round trip
        return
    sid = c.get_space(space)["id"]
    if sid not in _ensured:
        c.create_type(sid, _TYPE_DECL)
        c._create_dataset(sid, _TYPE, _DATASET_DECL)
        _ensure_data(c, sid)
        _ensured.add(sid)
    _ensured.add(key)


def _ensure_data(c, space):
    """The `data` dataset on a type that lacks it: a source write to an
    applet that exists goes through here too, once per run and space.
    """
    key = space if isinstance(space, str) else repr(space)
    if key not in _data_ensured:
        c._create_dataset(space, _TYPE, _DATA_DECL)
        _data_ensured.add(key)


def _any(row):
    return row.get("any") or {}


def _text(v):
    return v if isinstance(v, str) else ""


def _rows(c, space):
    if not _has_store(c, space):
        return []   # no applet type = no applets here yet
    return c.query_objects(space, filter={"any.type": _TYPE})


def _record(c, space, oid, *fields):
    """The record `main` ({} = none); `fields` narrows what is read."""
    opts = {"projection": {**dict.fromkeys(fields, 1), "_ver": -1}} if fields else {}
    recs = c.query(space, oid, _DATASET, **opts)
    return next((r for r in recs if r.get("id") == _RECORD), recs[0] if recs else {})


def _find(c, space, name):
    """The applet `name` addresses → {id, any, slug, descriptionFor}, or
    None. The slug decides; a record without one is addressed by its
    `any.name` (ADR-008 §6). Rows named `name` are read first (a title
    defaults to the slug), and no read here carries a source.
    """
    rows = _rows(c, space)
    named = [r for r in rows if _any(r).get("name") == name]
    old = None
    for row in named:
        rec = _slug_record(c, space, row["id"], name)
        if rec and rec.get("slug"):
            return _hit(row, rec)
        if rec is not None and old is None:
            old = _hit(row, rec)
    if old:
        return old
    for row in rows:
        if _any(row).get("name") != name:
            rec = _slug_record(c, space, row["id"], name)
            if rec and rec.get("slug"):
                return _hit(row, rec)
    return None


def _slug_record(c, space, oid, name):
    """The {slug?, descriptionFor?} of an applet whose slug is `name` or
    that has none; None when its slug is another.
    """
    if _slugs.get(oid, name) != name:
        return None
    rec = _record(c, space, oid, "slug", "descriptionFor")
    if _text(rec.get("slug")):
        _slugs[oid] = rec["slug"]
        if rec["slug"] != name:
            return None
    return rec


def _hit(row, rec):
    return {"id": row["id"], "any": _any(row), "slug": _text(rec.get("slug")),
            "descriptionFor": rec.get("descriptionFor")}


def _missing(c, space, name):
    """The not-found result; a title in place of the name is told apart."""
    error = f"mini app not found: {name}"
    for row in _rows(c, space):
        slug = _slugs.get(row["id"])
        if slug and _text(_any(row).get("name")).casefold() == str(name).casefold():
            error += f'; the one titled "{_any(row)["name"]}" has the name "{slug}"'
    return {"ok": False, "error": error}


def _parts(c, space, oid):
    rec = _record(c, space, oid)
    return {"source": _text(rec.get("source")), "state": rec.get("state"),
            "readme": _text(rec.get("readme")), "layout": rec.get("layout"),
            "descriptionFor": rec.get("descriptionFor")}


def _digest(source):
    # NUL as any@v1 stores it, so the digest is that of the stored text
    text = source.replace("\x00", "\ufffd")
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _source_digest(c, space, oid, rec):
    """The digest of the current source: the one `rec` stores; without
    one (a record another writer made) the source is read.
    """
    return _text(rec.get("sourceDigest")) or _digest(
        _text(_record(c, space, oid, "source").get("source")))


def _stale(description, digest, described_for):
    return bool(description) and digest != described_for


def _describes(description):
    return isinstance(description, str) and len(description.strip()) >= _DESCRIPTION_MIN


def _layout_ok(layout):
    return layout is None or (isinstance(layout, str) and layout in _LAYOUTS)


def _icon_value(c, icon):
    """The stored `any.icon` string of an icon argument; ValueError
    names the shape. The formatters are any@v1's: a glyph takes the
    form of a type's icon (ADR-029 §3).
    """
    keys = set(icon) if isinstance(icon, dict) else set()
    if keys == {"glyph"}:
        return c._format_type_icon(icon, "mini app")
    if keys in ({"emoji"}, {"picture"}) and icon[next(iter(keys))]:
        return c._format_object_icon(icon)
    raise ValueError(_ICON_RULE)


def _icon_of(value):
    """The icon argument a stored string stands for; None when absent
    or of a kind `create` does not write.
    """
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("any://f/"):
        return {"picture": value}
    try:
        a = json.loads(value.removeprefix("icon:v2:"))["assignment"]
        return ({"emoji": a["grapheme"]} if a["kind"] == "emoji"
                else {"glyph": a["ref"]["glyphId"]})
    except (ValueError, KeyError, TypeError):
        return None


def _card(anyg, digest, rec):
    """What `get` and `list` say of an applet beside its content;
    `digest` is that of its current source, `rec` its record.
    """
    description = _text(anyg.get("description"))
    return {"title": anyg.get("name"), "description": description,
            "descriptionStale": _stale(description, digest, rec.get("descriptionFor")),
            "icon": _icon_of(anyg.get("icon")),
            "layout": "app" if rec.get("layout") == "app" else "document"}


def _describe(space, ref):
    """For any@v1.describe_app: the applet with the object id, name or
    title `ref` → {id, title, description, descriptionStale}, or None.
    """
    c = _client()
    row = next((r for r in _rows(c, space) if r["id"] == ref), None)
    if row is None:
        row = _find(c, space, ref)
    if row is None:
        row = next((r for r in _rows(c, space)
                    if _text(_any(r).get("name")).casefold() == ref.casefold()), None)
    if row is None:
        return None
    rec = _record(c, space, row["id"], "sourceDigest", "descriptionFor")
    digest = (_source_digest(c, space, row["id"], rec)
              if _any(row).get("description") else "")
    card = _card(_any(row), digest, rec)
    return {"id": row["id"], **{k: card[k] for k in ("title", "description",
                                                     "descriptionStale")}}


def _set_fields(c, space, oid, fields):
    """Write record fields; None removes one (the fields are declared
    strings, so the server refuses a stored null).
    """
    if not fields:
        return
    c.modify(space, {"objectId": oid, "dataset": _DATASET,
                     "records": [{"id": _RECORD, "upsert": True,
                                  "ops": [{"type": "$unset", "path": k} if v is None else
                                          {"type": "$set", "path": k, "value": v}
                                          for k, v in fields.items()]}]})


def _guard(html):
    """(html, warnings|None): normalize the runtime script tags — strip
    the author's copies, prepend all four in load order. Presence-only
    injection let a wrong-ordered source (react-dom before react) pass
    untouched and break in every embed; only these four tags are ever
    touched. A warning only for the author's own tags that moved: a
    source without tags is the contract, and one whose tags already
    lead in order only gains the absent ones.
    """
    stripped, found = html, []
    for name in _RUNTIME_SCRIPTS:
        stripped, n = _strip_tag(stripped, name)
        if n:
            found.append(name)
    inject = "".join(f'<script src="./{n}"></script>\n'
                     for n in _RUNTIME_SCRIPTS)
    out = inject + stripped
    own = "".join(f'<script src="./{n}"></script>\n' for n in found)
    if html == own + stripped:
        return out, None
    return out, ["moved runtime script tag(s) to canonical load order: "
                 + ", ".join(found) + ". Leave them out of the source: they are preloaded"]


def _network_error(html):
    """The refusal of a source that uses the network, or None."""
    used = sorted({m[m.lastindex] for m in _NETWORK_RX.finditer(html)})
    if not used:
        return None
    return (f"nothing was written: the source uses {', '.join(used)}, and the frame has no "
            "network, so it can only fail. Read and write the data of the space with "
            "window.any (see help of create); bring data from elsewhere into the space "
            "yourself")


def _form_error(html):
    """The refusal of a source with a form, or None."""
    used = sorted({m[m.lastindex] for m in _FORM_RX.finditer(html)})
    if not used:
        return None
    return (f"nothing was written: the source has a form ({', '.join(used)}), and the frame "
            "blocks form submission, so its submit never fires. Use a button with onClick, "
            "and onKeyDown on the input for Enter")


def _blocked(html):
    """Why the frame cannot run this source, or None."""
    return " ".join(filter(None, (_network_error(html), _form_error(html)))) or None


def _ser_state(state):
    """None passes through (field untouched/cleared by the caller's
    contract); a string is written verbatim; anything else JSONifies.
    """
    if state is None or isinstance(state, str):
        return {"ok": True, "text": state}
    try:
        return {"ok": True, "text": json.dumps(state, indent=2)}
    except (TypeError, ValueError) as e:
        return {"ok": False, "error": f"state is not JSON-serializable: {e}"}


def _edit_string(source, old, new, replace_all):
    if not isinstance(old, str) or not old:
        return None, "old_string is required"
    if not isinstance(new, str):
        return None, "new_string must be a string"
    if old == new:
        return None, "old_string and new_string are identical"
    count = source.count(old)
    if count == 0:
        return None, "No match found for old_string"
    if count > 1 and not replace_all:
        return None, (f"Found {count} matches for old_string; provide more "
                      "surrounding context to make it unique (or set "
                      "replace_all=True)")
    return (source.replace(old, new) if replace_all
            else source.replace(old, new, 1)), count


def _slice(text, frm, to):
    """1-indexed inclusive line slice + its range descriptor."""
    lines = text.split("\n")
    total = len(lines)
    f = max(1, frm) if frm is not None else 1
    t = min(total, to) if to is not None else total
    f = min(f, t) if t else f
    return ("\n".join(lines[f - 1:t]),
            {"from": f, "to": t, "totalLines": total})


@span(kind="mutator")  # noqa: F821 - guest global
def create(space, name, source, description, icon, title=None, state=None, readme="",
           layout=None, sidebar=True):
    """Create a mini app, in the sidebar → {ok, id, name, link, shown, pos?, warnings?}.

    {ok: False, error} if the name is taken (use `update`), or without
    a description or an icon.
    `title` is what the user sees (default: the name).

    `description` is for agents, at least 40 characters: what it is
    for, its screens, main flows, and where its data lives.
    `readme` is the text for the user. `icon`: `{"glyph": "<Lucide icon
    name>"}`; `{"emoji": "🌱"}` or `{"picture": "<any://f/… link>"}`
    only when the user asks. `sidebar=False` keeps it out;
    only then `layout` matters: "document" (default: a
    page with the readme) or "app" (fills the content pane and scrolls
    itself, as in the sidebar).

    No JSX, build step or external scripts: a mount div plus one
    inline script, `var h = React.createElement`, render with
    `ReactDOM.createRoot(document.getElementById("app")).render(h(App))`.
    `React`, `ReactDOM`, the hooks and `window.any` are preloaded:
    leave their script tags out. The frame has no network: a source
    that uses fetch, XMLHttpRequest, WebSocket, EventSource or
    sendBeacon is refused. So is a `<form>` or onSubmit: use a button
    with onClick, and onKeyDown for Enter.
    First print, with full_output: `get_skill("miniappStyles")` and
    `get_skill("miniappData")` (more calls).

    Where data goes:
    - `React.useState`: view state, not saved.
    - `useAnytypeState(initial)`: one small saved value (`state`),
      shared and live for everyone.
    - `any.data`: the mini app's own records, shared too.
    - `any.objects`: real objects the user sees elsewhere
      (tasks, notes).

    Show data with a hook by default: it stays current.
    - useAnyQuery(query) (objects), useAnyData(query) (own records)
      → {rows, hasNext, loading, error}; null = no query yet
    - outside React: any.objects.subscribe(query, onPage, onError?),
      any.data.subscribe(…) → stop(); onPage gets the whole page
    `query` below is one-off.

    `window.any` has the rights of the person who runs it.
    Each call returns a promise; none names a space.
    - any.me.get(), any.members.list(), any.properties.list(handle)
    - any.types.list(), any.collections.list()
      → [{id, handle, name, description?}]
    - any.objects.query({type?, collection?, include?, filter?, sort?,
      limit?}) → {objects: [row], hasNext}; needs type or collection
    - any.objects.get(id) → row
    - any.objects.create({type, name?, description?, icon?,
      collections?, properties?}), any.objects.update(id, {name?,
      description?, icon?, properties?}), any.objects.remove(id) (to
      the bin) → {id}
    - any.records.query(objectId, dataset, {filter?, sort?, limit?})
      → {records: [{id, …fields}], hasNext}
    - any.records.modify(objectId, dataset, [{id, set?, unset?,
      create?}]) → {ids}
    - any.data.query({filter?, sort?, limit?}) → {records, hasNext}
    - any.data.set(id, {field: value}) (your id; null clears, other
      fields stay), any.data.remove(id) (burns the id) → {id}
    - any.chat.send(text, {chat?, replyTo?}) → {id}; default: the
      space's general chat. It can start an agent run: send only on a
      person's action (a button), never on load, in a loop or from a
      subscription. 10 a minute (`rate_limited`)
    - any.open(id): opens the object
    row: {id, type, collections, name, description?, icon?, createdAt?,
    modifiedAt?, author?, modifiedBy?, properties}.
    properties, read and write: {<type or collection handle>:
    {<property>: value}}; null clears.
    A time is {"$date": "2026-01-31T09:00:00Z"}.
    filter: {"task.status": {"$in": ["todo"]}, "name": {"$regex": "^A"}}
    — mongo operators; a path is a row field or
    <owner>.<property>, in records and data a field name. sort:
    ["-createdAt"], up to 4; limit: 1 to 200, default 50.
    A refused call rejects with an Error; show its `code` in words:
    `forbidden`, `not_found`, `unavailable` (not on this device yet:
    offer a retry), `invalid_params` (your bug).
    """
    if not name or not isinstance(name, str):
        return {"ok": False, "error": "name is required"}
    if not source or not isinstance(source, str):
        return {"ok": False, "error": "source is required (full HTML)"}
    if not _describes(description):
        return {"ok": False, "error": _DESCRIPTION_RULE}
    if not _layout_ok(layout):
        return {"ok": False, "error": _LAYOUT_RULE}
    c = _client()
    try:
        stored_icon = _icon_value(c, icon)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if _find(c, space, name):
        return {"ok": False,
                "error": f"mini app '{name}' already exists. Use update()."}
    html, warnings = _guard(source)
    refused = _blocked(html)
    if refused:
        return {"ok": False, "error": refused}
    st = _ser_state(state)
    if not st["ok"]:
        return {"ok": False, "error": st["error"]}
    _ensure_store(c, space)
    oid = c.create_object(space, {
        "type": _TYPE,
        "initialProperties": {"any": {
            "name": title or name, "description": description.strip(),
            "icon": stored_icon}}})["objectId"]
    digest = _digest(html)
    fields = {"slug": name, "source": html, "readme": readme or "",
              "sourceDigest": digest, "descriptionFor": digest}
    if _LAYOUTS.get(layout):
        fields["layout"] = _LAYOUTS[layout]
    if st["text"] is not None:
        fields["state"] = st["text"]
    _set_fields(c, space, oid, fields)
    _slugs[oid] = name
    out = {"ok": True, "id": oid, "name": name, "shown": False,
           "link": f"any://o/{c.get_space(space)['id']}/{oid}"}
    if sidebar:
        try:
            entry = c._show_in_sidebar(space, oid, True)
            out.update(shown=True, pos=entry["pos"])
        except Exception as e:  # noqa: BLE001 - the mini app exists: `ok` stays True
            warnings = [*(warnings or []),
                        f"created, but not placed in the sidebar ({e}): retry with "
                        f"show_in_sidebar(space, {name!r}), not with create"]
    if warnings:
        out["warnings"] = warnings
    return out


@span(kind="mutator")  # noqa: F821 - guest global
def update(space, name, source=None, state=None, readme=None, title=None,
           description=None, icon=None, layout=None):
    """Update any subset of the fields → {ok, id, name, link, warnings?}.

    None/omitted fields stay untouched (so update cannot CLEAR state —
    that's `set_state(space, name, None)`). `title`, `icon` and `layout`
    (as in `create`) change what the user sees; the name never changes.
    Pass `description` with
    every `source` change that alters what the mini app does: without
    one the write succeeds with the warning `description may be stale`.
    A `description` alone marks it as written for the current source.
    One under 40 characters is not stored (a warning says so).
    """
    c = _client()
    app = _find(c, space, name)
    if not app:
        return _missing(c, space, name)
    oid = app["id"]
    fields, props, warnings = {}, {}, []
    if source is not None:
        fields["source"], found = _guard(source)
        refused = _blocked(fields["source"])
        if refused:
            return {"ok": False, "error": refused}
        warnings += found or []
    if state is not None:
        st = _ser_state(state)
        if not st["ok"]:
            return {"ok": False, "error": st["error"]}
        fields["state"] = st["text"]
    if readme is not None:
        fields["readme"] = readme
    if not _layout_ok(layout):
        return {"ok": False, "error": _LAYOUT_RULE}
    if layout is not None:
        fields["layout"] = _LAYOUTS[layout]
    if icon is not None:
        try:
            props["icon"] = _icon_value(c, icon)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
    if title:
        props["name"] = title
    if description is not None and not _describes(description):
        if not fields and not props:
            return {"ok": False, "error": _DESCRIPTION_RULE}
        warnings.append(f"description not changed: {_DESCRIPTION_RULE}")
        description = None
    if title and not app["slug"]:
        # addressed by `any.name` until now: keep the address first
        _set_fields(c, space, oid, {"slug": name})
        _slugs[oid] = name
    warnings += _apply(c, space, app, fields, props, description)
    out = {"ok": True, "id": oid, "name": name,
           "link": f"any://o/{c.get_space(space)['id']}/{oid}"}
    if warnings:
        out["warnings"] = warnings
    return out


def _apply(c, space, app, fields, props, description):
    """Write the record `fields` and the object's `any` values `props`,
    with the stale guard (ADR-008 §6) → its warnings. The description
    goes before the source: a failure between the two writes leaves the
    old source, never a new source that counts as described.
    """
    warnings = []
    source = fields.get("source")
    if source is None and description is not None:
        source = _text(_record(c, space, app["id"], "source").get("source"))
    if "source" in fields:
        _ensure_data(c, space)   # the new source may use `any.data`
    if source is not None:
        digest = _digest(source)
        fields = {**fields, "sourceDigest": digest}
        if description is not None:
            props = {**props, "description": description.strip()}
            fields["descriptionFor"] = digest
        elif _stale(_text(app["any"].get("description")), digest, app["descriptionFor"]):
            warnings.append(_STALE_WARNING)
    if props:
        c.update_object(space, app["id"], {"any": props})
    _set_fields(c, space, app["id"], fields)
    return warnings


@span(kind="mutator")  # noqa: F821 - guest global
def edit(space, name, old_string, new_string, replace_all=False, block="source",
         description=None):
    """Surgical string replacement in `source` or `state` — the cheap path.

    For small changes: no full-source round-trip through tokens.

    `old_string` must match exactly once unless `replace_all=True`
    (ambiguity errors tell you the match count). `description` as in
    `update`: pass it when the edit alters what the mini app does.
    Returns `{ok, id, name, block, replacements, length_before,
    length_after, warnings?}`; failures carry `{ok: False, error,
    length_before?}`.
    """
    if block not in ("source", "state"):
        return {"ok": False, "error": "block must be 'source' or 'state'"}
    c = _client()
    app = _find(c, space, name)
    if not app:
        return _missing(c, space, name)
    oid = app["id"]
    parts = _parts(c, space, oid)
    current = parts[block]
    if not current:
        return {"ok": False, "name": name, "block": block,
                "error": f"block '{block}' is empty or missing"}
    new_block, count_or_err = _edit_string(current, old_string, new_string,
                                           replace_all)
    if new_block is None:
        return {"ok": False, "name": name, "block": block,
                "error": count_or_err, "length_before": len(current)}
    warnings = []
    if block == "source":
        new_block, found = _guard(new_block)
        refused = _blocked(new_block)
        if refused:
            return {"ok": False, "name": name, "block": block,
                    "error": refused, "length_before": len(current)}
        warnings += found or []
    if description is not None and not _describes(description):
        warnings.append(f"description not changed: {_DESCRIPTION_RULE}")
        description = None
    warnings += _apply(c, space, app, {block: new_block}, {}, description)
    out = {"ok": True, "id": oid, "name": name, "block": block,
           "replacements": count_or_err, "length_before": len(current),
           "length_after": len(new_block)}
    if warnings:
        out["warnings"] = warnings
    return out


@span(kind="getter")  # noqa: F821 - guest global
def get(space, name, frm=None, to=None):
    """The whole mini app, or None when no applet has the name.

    → {id, name, title, description, descriptionStale, icon, layout,
    source, state, readme}. `descriptionStale` True = the source changed since
    the description was written: rewrite it with `update`. `icon` has
    the shape `create` takes (None = no icon).
    `state` comes back parsed (raw string if unparseable, None if
    absent); frm/to slice the source (1-indexed, inclusive) and add a
    `range: {from, to, totalLines}` descriptor.
    """
    c = _client()
    app = _find(c, space, name)
    if not app:
        return None
    oid = app["id"]
    parts = _parts(c, space, oid)
    state = None
    if parts["state"] is not None:
        try:
            state = json.loads(parts["state"])
        except ValueError:
            state = parts["state"]
    out = {"id": oid, "name": name,
           **_card(app["any"], _digest(parts["source"]), parts),
           "source": parts["source"], "state": state, "readme": parts["readme"]}
    if frm is not None or to is not None:
        out["source"], out["range"] = _slice(parts["source"], frm, to)
    return out


@span(kind="getter")  # noqa: F821 - guest global
def get_source(space, name, frm=None, to=None):
    """Just {name, source}, or None when the app doesn't exist.

    `frm`/`to` (1-indexed, inclusive) slice the source and add a
    `range` descriptor — read a big app in windows instead of whole.
    """
    c = _client()
    app = _find(c, space, name)
    if not app:
        return None
    oid = app["id"]
    src = _parts(c, space, oid)["source"]
    if frm is None and to is None:
        return {"name": name, "source": src}
    sliced, rng = _slice(src, frm, to)
    return {"name": name, "source": sliced, "range": rng}


@span(kind="getter")  # noqa: F821 - guest global
def list(space):  # noqa: A001 - the tool surface name (ADR-008 §6)
    """Every custom mini app in the space, sorted by name.

    → [{id, name, title, description, descriptionStale, icon, layout}].
    `name` is the address the other functions take, `title` what the user
    sees. `layout` is the stored field ("document" by default), not how it
    is drawn: a mini app in the sidebar is drawn as "app" whatever it says.
    """
    c = _client()
    out = []
    for row in _rows(c, space):
        rec = _record(c, space, row["id"], "slug", "layout", "sourceDigest",
                      "descriptionFor")
        # only a described applet can be stale
        digest = (_source_digest(c, space, row["id"], rec)
                  if _any(row).get("description") else "")
        slug = _text(rec.get("slug"))
        if slug:
            _slugs[row["id"]] = slug
        out.append({"id": row["id"], "name": slug or _any(row).get("name"),
                    **_card(_any(row), digest, rec)})
    return sorted([a for a in out if a["name"]], key=lambda a: a["name"])


@span(kind="mutator", label="Changing {name} in the sidebar")  # noqa: F821 - guest global
def show_in_sidebar(space, name, show=True):
    """Put a mini app in the space's sidebar, or hide it (`show=False`).

    → {ok, id, name, shown, pos}. `create` already puts a new one there:
    this hides one, shows it again, or adds one that is not there. A new
    entry goes after the last visible one; an entry the user
    moved keeps its place (`pos`). Hiding keeps the mini app and its
    state. Works in every space.
    """
    c = _client()
    app = _find(c, space, name)
    if not app:
        return _missing(c, space, name)
    if "bin" in (app["any"].get("collections") or []):
        return {"ok": False, "error": f"mini app '{name}' is in the bin: "
                                      "restore(space, id) from any@v1 first",
                "id": app["id"]}
    entry = c._show_in_sidebar(space, app["id"], bool(show))
    return {"ok": True, "id": app["id"], "name": name,
            "shown": not entry["hidden"], "pos": entry["pos"]}


@span(kind="mutator")  # noqa: F821 - guest global
def set_state(space, name, state):
    """Overwrite the persisted state (what useAnytypeState reads).

    `None` clears it; anything else is JSONified.
    """
    c = _client()
    app = _find(c, space, name)
    if not app:
        return _missing(c, space, name)
    oid = app["id"]
    st = _ser_state(state)
    if not st["ok"]:
        return {"ok": False, "error": st["error"]}
    _set_fields(c, space, oid, {"state": st["text"]})
    return {"ok": True, "id": oid, "name": name}


@span(kind="getter")  # noqa: F821 - guest global
def get_state(space, name):
    """The parsed state object, or None.

    None when the app is missing, state is empty, or the stored text
    isn't valid JSON.
    """
    c = _client()
    app = _find(c, space, name)
    if not app:
        return None
    oid = app["id"]
    raw = _parts(c, space, oid)["state"]
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


@span(kind="mutator")  # noqa: F821 - guest global
def upsert_readme(space, name, readme):
    """Set the readme markdown ("" clears)."""
    if not isinstance(readme, str):
        return {"ok": False, "error": "readme must be a string ('' clears)"}
    c = _client()
    app = _find(c, space, name)
    if not app:
        return _missing(c, space, name)
    oid = app["id"]
    _set_fields(c, space, oid, {"readme": readme})
    return {"ok": True, "id": oid, "name": name}


def main(args):
    if args and args.get("space") and args.get("name"):
        return get(args["space"], args["name"]) or f"mini app not found: {args['name']}"
    if args and args.get("space"):
        return list(args["space"])
    return {"ok": False, "error": "space arg required"}
