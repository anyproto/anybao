# ADR-013
"""Write, edit and delete programs in a working space — live on the next use().

Code that should run on its own — a mail watch, a periodic check —
is a program here plus an agent_triggers record that runs it, never a
cron that wakes your whole reasoning loop. Write-time validation
mirrors deploy's; a passing post-save use() probe makes a
`__any_tool__` program a live tool immediately, and an edit is live on
the very next use(). Overlay-exported specs are refused; promotion to
an overlay repo is a human deploy step.
"""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# Validation is deploy-parity, guest-implemented (ADR-013 §3): the
# line-scan helpers below are deploy.rs ports (the Rust scan stays
# normative — the shared corpus tests/fixtures/program_validation.jsonl
# breaks on drift), the ast checks are the write path's stricter
# guest-only layer. All writes go through any@v1 — no new host effects.

import ast
import json

_SUMMARY_MAX_CHARS = 80      # ADR-010 §1 hard caps
_DOCSTRING_MAX_LINES = 12
_DOCSTRING_MAX_CHARS = 800

_a = None


def _any():
    global _a
    if _a is None:
        _a = use("any@v1")  # noqa: F821 - guest global
    return _a


# --- static source scan (deploy.rs ports — keep line-for-line parity) --------

def _module_docstring(code):
    """The source's first statement when it is a string literal
    (shebang/comment/blank lines skipped), quotes stripped — the
    deploy.rs `module_docstring` scan, ported.
    """
    rest = code
    while True:
        nl = rest.find("\n")
        line_end = nl + 1 if nl != -1 else len(rest)
        line = rest[:line_end].strip()
        if not line or line.startswith("#"):
            if line_end == len(rest):
                return None
            rest = rest[line_end:]
            continue
        break
    stripped = rest.lstrip()
    for q in ('"""', "'''", '"', "'"):
        if stripped.startswith(q):
            body = stripped[len(q):]
            end = body.find(q)
            if end == -1:
                return None
            return body[:end]
    return None


def _summary_of(doc):
    for ln in doc.splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def _has_tool_marker(code):
    return any(ln.lstrip().startswith("__any_tool__ = True")
               for ln in code.splitlines())


_COLLECTIONS_MARKER = "__any_collections__"
_CATEGORY_MARKER = "__any_category__"   # replaced by ADR-010 §4a; refused

# The program collections (ADR-010 §4a) — the closed set, declared as
# deploy declares it (runtime/src/program_schema.rs is normative).
# `connector` / `plugin` say what a program is: at most one of them.
_PROGRAM_COLLECTIONS = {
    "connector": {"name": "Connector", "properties": []},
    "plugin": {"name": "Plugin", "properties": [
        {"name": "Name", "xKey": "name", "kind": "string",
         "meta": {"index": "none"}}]},
    "any_ui": {"name": "any-ui", "properties": [
        {"name": "Hidden", "xKey": "hidden", "kind": "boolean",
         "meta": {"index": "none"}}]},
}
_KIND_XKEYS = ("connector", "plugin")
_KIND_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


def _strip_comment(line, depth):
    """One line of a literal without its trailing `#` comment, and the
    bracket depth after it (strings skipped) — deploy.rs `strip_comment`.
    """
    in_str = escape = False
    out = []
    for c in line:
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
            out.append(c)
            continue
        if c == '"':
            in_str = True
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        elif c == "#":
            break
        out.append(c)
    return "".join(out), depth


def _python_bools_to_json(text):
    """`True` / `False` outside a string become the JSON booleans —
    deploy.rs `python_bools_to_json`.
    """
    out, word = [], []
    in_str = escape = False

    def flush():
        w = "".join(word)
        if w in ("true", "false", "null"):
            w = "?" + w     # JSON's own words are not Python names
        out.append({"True": "true", "False": "false"}.get(w, w))
        word.clear()

    for c in text:
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
            out.append(c)
        elif (c.isascii() and c.isalnum()) or c == "_":
            word.append(c)
        else:
            flush()
            in_str = c == '"'
            out.append(c)
    flush()
    return "".join(out)


def _collections_of(spec, code):
    """The collections a module states (ADR-010 §4a): a module-level
    `__any_collections__ = {"<collection>": {"<property>": value}}`,
    `{}` when it states nothing — deploy.rs `declared_collections`,
    ported. A collection is a label for clients, never a behavior switch.
    """
    marker = _COLLECTIONS_MARKER
    src = code.splitlines()
    if any(ln.startswith(_CATEGORY_MARKER) for ln in src):
        raise ValueError(
            f"{spec}: {_CATEGORY_MARKER} is gone — state the collections "
            f'instead, e.g. `{marker} = {{"plugin": {{"name": "brain"}}}}` '
            "(ADR-010 §4a)")
    at = next((i for i, ln in enumerate(src) if ln.startswith(marker)), None)
    if at is None:
        return {}
    rest = src[at][len(marker):].lstrip()
    if not rest.startswith("="):
        raise ValueError(
            f"{spec}: {marker} must be assigned a JSON object literal (ADR-010 §4a)")
    text, depth = _strip_comment(rest[1:].lstrip(), 0)
    while depth > 0:
        at += 1
        if at >= len(src):
            raise ValueError(
                f"{spec}: {marker}: unbalanced brackets — the object literal "
                "never closes")
        more, depth = _strip_comment(src[at], depth)
        text += "\n" + more
    try:
        named = json.loads(_python_bools_to_json(text.strip()))
    except ValueError as e:
        raise ValueError(
            f"{spec}: {marker} must be a JSON object literal — double-quoted "
            f"strings, no trailing comma, True/False for booleans ({e}; "
            "ADR-010 §4a)") from None
    if not isinstance(named, dict):
        raise ValueError(
            f'{spec}: {marker} must be an object: '
            '{"<collection>": {"<property>": value}}')
    for xkey, values in named.items():
        decl = _PROGRAM_COLLECTIONS.get(xkey)
        if decl is None:
            raise ValueError(
                f'{spec}: {marker}: "{xkey}" is not a program collection — '
                f"the set is {', '.join(_PROGRAM_COLLECTIONS)} (ADR-010 §4a)")
        if not isinstance(values, dict):
            raise ValueError(
                f'{spec}: {marker}: "{xkey}" takes an object of its '
                "properties, `{}` for none")
        kinds = {p["xKey"]: p["kind"] for p in decl["properties"]}
        for pkey, v in values.items():
            if pkey not in kinds:
                has = (f"it has {', '.join(kinds)}" if kinds else "it has none")
                raise ValueError(
                    f'{spec}: {marker}: "{xkey}" has no property "{pkey}" — '
                    f"{has} (ADR-010 §4a)")
            if not _KIND_CHECKS[kinds[pkey]](v):
                raise ValueError(
                    f"{spec}: {marker}: {xkey}.{pkey} takes a {kinds[pkey]}, "
                    f"not {json.dumps(v)}")
    if all(k in named for k in _KIND_XKEYS):
        raise ValueError(
            f"{spec}: {marker}: a program is a {_KIND_XKEYS[0]} or a "
            f"{_KIND_XKEYS[1]}, not both (ADR-010 §4a)")
    return named


def _has_public_span_def(code):
    """≥1 `@span(...)`-decorated public def, any nesting — the
    deploy.rs `has_public_span_def` pending-state scan, ported.
    """
    pending = False
    for line in code.splitlines():
        t = line.lstrip()
        if t.startswith("@span("):
            pending = True
        elif t.startswith("@") or t.startswith("#") or not t:
            pass  # another decorator / comment / blank keeps the pending span
        elif t.startswith("def "):
            if pending and not t[4:].startswith("_"):
                return True
            pending = False
        else:
            pending = False
    return False


# --- write-time validation (ADR-013 §3) --------------------------------------

def _check_name_version(name, version):
    if not isinstance(name, str) or not name.isidentifier():
        raise ValueError(
            f"program name {name!r} must be a valid identifier "
            '("mailWatch", not "mail-watch" or prose)')
    v = version if isinstance(version, str) else ""
    if not (v.startswith("v") and v[1:].isdigit()):
        raise ValueError(f'program version {version!r} must be "v<N>" (v1, v2, …)')


def _parse_spec(spec):
    if not isinstance(spec, str) or "@" not in spec:
        raise ValueError(f'bad program spec {spec!r} — need "name@vN"')
    name, _, version = spec.rpartition("@")
    _check_name_version(name, version)
    return name, version


def _check_imports(spec, tree):
    # judged by the kernel's own __import__ — the allowlist can't drift
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise ValueError(
                    f"{spec}: relative import (line {node.lineno}) — guest "
                    "programs are single modules, there is no package to be "
                    "relative to")
            names = [node.module or ""]
        else:
            continue
        for n in names:
            try:
                __import__(n.split(".")[0])
            except ImportError as e:
                raise ValueError(
                    f"{spec}: import {n!r} (line {node.lineno}) — {e}"
                ) from None


def _check_tool_shape(spec, code, tree):
    if not _has_public_span_def(code):
        raise ValueError(
            f"{spec} declares __any_tool__ but no public @span-tagged def — "
            "span every tool method (ADR-010 §1)")
    # stricter than deploy: EVERY module-level public def (the ADR-010 §3
    # inventory surface) is spanned and documented
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name.startswith("_") or node.name == "main":
            continue
        spanned = any(
            isinstance(d, ast.Call) and getattr(d.func, "id", None) == "span"
            for d in node.decorator_list)
        if not spanned:
            raise ValueError(
                f"{spec}: public def {node.name}() lacks @span(...) — every "
                "tool method is spanned, or _-prefix it to hide it "
                "(ADR-010 §1)")
        if not ast.get_docstring(node):
            raise ValueError(
                f"{spec}: public def {node.name}() has no docstring — first "
                "line = the summary, body = the return shape (ADR-010 §1)")


def _validate_source(spec, code):
    """The pre-write gate: deploy's scan + the guest-only checks
    (ADR-013 §3). Returns the derived summary; raises ValueError
    naming the fix — nothing is written on a refusal.
    """
    if not isinstance(code, str) or not code.strip():
        raise ValueError(f"{spec}: source must be non-empty program text")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ValueError(
            f"{spec}: SyntaxError: {e} — a syntax error is never saved"
        ) from None
    doc = _module_docstring(code)
    if doc is None:
        raise ValueError(
            f"{spec}: no module docstring — write a short one; its first "
            "line is the summary every listing shows (ADR-010 §1)")
    summary = _summary_of(doc)
    if not summary:
        raise ValueError(f"{spec}: module docstring has no content (ADR-010 §1)")
    if len(summary) > _SUMMARY_MAX_CHARS:
        raise ValueError(
            f"{spec}: docstring first line is {len(summary)} chars — the "
            f"one-liner caps at {_SUMMARY_MAX_CHARS} (ADR-010 §1)")
    lines = len(doc.strip().splitlines())
    if lines > _DOCSTRING_MAX_LINES or len(doc) > _DOCSTRING_MAX_CHARS:
        raise ValueError(
            f"{spec}: module docstring is {lines} lines / {len(doc)} chars — "
            f"it is standing prompt, cap {_DOCSTRING_MAX_LINES} lines / "
            f"{_DOCSTRING_MAX_CHARS} chars (ADR-010 §1; move depth into "
            "method docstrings)")
    _check_imports(spec, tree)
    _collections_of(spec, code)         # a bad declaration is never saved
    if _has_tool_marker(code):
        _check_tool_shape(spec, code, tree)
    return summary


# --- storage (deploy's exact shape, ADR-013 §1) ------------------------------

# The `program` store, declared exactly as deploy declares it
# (runtime/src/program_schema.rs is normative): a hidden user type by
# xKey, four unindexed properties, a canonical editor part (the docs body
# every program object holds through its type) and two datasets
# WITHOUT a search mapping (source is code, never indexed — ADR-010
# §5; ADR-027 §2/§3). programs@v1 is the writer in a working space, so
# it ensures the store there (ADR-017 §1).
_PROGRAM_TYPE = {
    "name": "Program", "xKey": "program", "hidden": True,
    "properties": [
        {"name": "Name", "xKey": "name", "kind": "string",
         "meta": {"index": "none"}},
        {"name": "Version", "xKey": "version", "kind": "string",
         "meta": {"index": "none"}},
        {"name": "Any Tool", "xKey": "any_tool", "kind": "boolean",
         "meta": {"index": "none"}},
        {"name": "Summary", "xKey": "summary", "kind": "string",
         "meta": {"index": "none"}}]}
_PROGRAM_DATASETS = [
    {"module": "editor"},
    {"key": "program_source", "displayName": "Program Source",
     "idRule": "user", "deleteBy": "anyone", "dynamic": True,
     "fields": [{"key": "code", "kind": "string", "mutableBy": "any"}]},
    {"key": "program_manifest", "displayName": "Program Manifest",
     "idRule": "user", "deleteBy": "anyone", "dynamic": True,
     "fields": [{"key": "manifest", "kind": "object", "mutableBy": "any"}]}]
_ensured = set()


def _space_id(spaceConfig):
    return _any().get_space(spaceConfig)["id"]


def _ensure_store(sid):
    """Idempotently declare the `program` type + datasets in a working
    space (deploy does the same for overlays). Cached per run.
    """
    if sid in _ensured:
        return
    a = _any()
    a.create_type(sid, _PROGRAM_TYPE)
    for d in _PROGRAM_DATASETS:
        a._create_dataset(sid, "program", d)
    _ensured.add(sid)


_ensured_collections = set()


def _ensure_collections(sid, declared):
    """Ensure the collections a source names, BEFORE the program is
    written: a handle that a type of the space holds refuses the whole
    write (one namespace, ADR-029 §2). Idempotent; cached per run.
    """
    for xkey in declared:
        if (sid, xkey) in _ensured_collections:
            continue
        # idempotent by xKey, adds a missing property; raises with the
        # holder named when the handle is taken
        _any().create_collection(sid, {"xKey": xkey, **_PROGRAM_COLLECTIONS[xkey]})
        _ensured_collections.add((sid, xkey))


def _sync_collections(sid, oid, declared):
    """Make the object's place in the program collections what its
    source states (ADR-010 §4a, deploy's `sync_collections`): file each
    named collection, write the stated values, clear the others, unfile
    the collections of the set the source does not name. A collection
    outside the set is never touched.
    """
    a = _any()
    have = {c.get("xKey") for c in a.list_collections(sid)}
    present = [x for x in _PROGRAM_COLLECTIONS if x in have]
    if not present:
        return   # the space has none of the set and the source names none
    row = a.get_object(sid, oid) or {}
    filed = set((row.get("any") or {}).get("collections") or [])
    patch = {}
    for xkey in present:
        if xkey not in declared:
            if xkey in filed:
                a.remove_from_collection(sid, oid, xkey)
            continue
        if xkey not in filed:
            a.add_to_collection(sid, oid, xkey)
        stated, stored = declared[xkey], row.get(xkey) or {}
        group = dict(stated)
        for prop in _PROGRAM_COLLECTIONS[xkey]["properties"]:
            k = prop["xKey"]
            if k not in stated and stored.get(k) is not None:
                group[k] = None   # no longer stated: $unset
        if group:
            patch[xkey] = group
    if patch:
        a.update_object(sid, oid, patch)


def _has_store(sid):
    return any((t.get("xKey") or t.get("key")) == "program"
               for t in _any().list_types(sid))


def _find(sid, name, version):
    if not _has_store(sid):
        return None   # no program type = nothing was ever written here
    rows = _any().query_objects(
        sid, filter={"program.name": name, "program.version": version},
        limit=1)
    return rows[0]["id"] if rows else None


def _overlay_aliases():
    try:
        out = effect("runtime.get", {"key": "overlays.aliases"})  # noqa: F821
    except EffectError:  # noqa: F821 - guest global
        return {}   # no overlays configured (plain local runs)
    return out.get("value") or {}


def _shadow_guard(sid, name, version):
    """Refuse a spec any joined overlay exports (ADR-013 §1): a
    working-space copy would shadow the pipeline-owned program.
    """
    for alias, overlay_space in sorted(_overlay_aliases().items()):
        if overlay_space == sid:
            continue  # degenerate alias bound to the working space itself
        if not _has_store(overlay_space):
            continue  # an overlay with no program type exports nothing
        if _any().query_objects(
                overlay_space,
                filter={"program.name": name, "program.version": version},
                limit=1):
            raise ValueError(
                f"{name}@{version} is exported by the `{alias}` overlay — a "
                "working-space copy would SHADOW it (ADR-013 §1). Pick a "
                "different name; overlay programs change only through deploy.")


def _probe(sid, spec):
    """Post-save import probe (ADR-013 §3): use() the saved spec,
    space-qualified so it resolves in the target space regardless of
    this module's defining space. None = ok, else the failure text.
    """
    try:
        use(f"{sid}:{spec}")  # noqa: F821 - guest global
        return None
    except Exception as e:  # noqa: BLE001 — any load failure IS the probe result
        return f"{type(e).__name__}: {e}"


def _write_and_probe(sid, oid, spec, code, summary):
    a = _any()
    _ensure_store(sid)   # a type declared before a property gains it here (ADR-010 §5)
    declared = _collections_of(spec, code)
    _ensure_collections(sid, declared)
    a.upsert_record(sid, oid, "program_source", "main", {"code": code})
    probe_err = _probe(sid, spec)
    any_tool = _has_tool_marker(code) and probe_err is None
    a.update_object(sid, oid, {"program": {"any_tool": any_tool,
                                           "summary": summary}})
    _sync_collections(sid, oid, declared)
    out = {"ok": probe_err is None, "objectId": oid, "spec": spec,
           "anyTool": any_tool, "probe": "ok" if probe_err is None else probe_err}
    if probe_err is not None:
        # a broken save is recoverable state, never a half-bound tool
        out["saved"] = True
        out["hint"] = (f'the source IS saved (any_tool stays false) — fix it '
                       f'via edit_program(space, "{spec}", edits)')
    elif not any_tool and not _has_main(code):
        # a trigger calls use(spec).main(args); a run()-only program
        # probes fine and then fails on every fire (BOB-160 bench 8.3)
        out["hint"] = ("no main(args): a trigger runs use(spec).main(args) — "
                       "add `def main(args)` before scheduling this program")
    return out


def _has_main(code):
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    return any(isinstance(n, ast.FunctionDef) and n.name == "main"
               for n in tree.body)


def _apply_edits(spec, code, edits):
    if not isinstance(edits, list) or not edits:
        raise ValueError(
            'edits must be a non-empty list of {"oldText", "newText", '
            '"replaceAll"?}')
    out = code
    for i, e in enumerate(edits):
        if not isinstance(e, dict) or "oldText" not in e or "newText" not in e:
            raise ValueError(
                f'edit [{i}] must be {{"oldText", "newText", "replaceAll"?}}')
        old = e["oldText"]
        n = out.count(old)
        if n == 0:
            raise ValueError(
                f"edit [{i}]: oldText not found in {spec} — nothing was "
                "applied (all-or-nothing); read_program() the current source and retry")
        if n > 1 and not e.get("replaceAll"):
            raise ValueError(
                f"edit [{i}]: oldText matches {n} places in {spec} — add "
                "surrounding lines to disambiguate, or set replaceAll")
        out = out.replace(old, e["newText"]) if e.get("replaceAll") \
            else out.replace(old, e["newText"], 1)
    return out


# --- the tool surface (ADR-013 §2) -------------------------------------------

@span(kind="mutator")  # noqa: F821 - guest global
def create_program(spaceConfig, body):
    # ADR-010 §1
    """Create a program in the space → {ok, objectId, spec, anyTool, probe, hint?}.

    `body`: {"name", "source", "version"?} (version defaults "v1";
    accepted keys exactly these). Source rules are the deployed ones:
    short module docstring (first line ≤ 80 chars = the
    listed summary); a tool adds `__any_tool__ = True` +
    `@span(kind=...)` and a docstring on every public def (the span
    name derives as `<module>.<def>`). Refused loudly (nothing written): syntax errors,
    kernel-forbidden imports, an existing spec, a spec an overlay
    exports. After writing, the source is use()-probed: on success the
    program is live (a tool joins the inventory next turn); on failure
    you get {ok: false, saved: true, hint} — fix via edit_program.
    A program a trigger runs is called as `main(args)` (args = the
    trigger's `args`): define `def main(args)`; a non-tool program
    without one comes back with a hint.

    Where the app lists it: `__any_tool__` puts a program in YOUR
    prompt; a line `__any_collections__ = {"connector": {}}` puts it in
    the user's Connectors list. The two are independent. Name
    `connector` only for an integration with an external service or API
    made for the user's use (a connector you call sets both); a job, a
    helper or a tool over the user's own data names nothing and is not
    listed. A connector the user must not see as a row adds
    `"any_ui": {"hidden": True}`. One JSON object, double quotes;
    examples: list_programs of the connectors repo shows each
    program's `collections`.

    A program imports nothing of the runtime: `use`, `span`, `effect`,
    `http`, `now`, `print`, … are globals in a program module exactly as
    in a cell, and other programs come in with `use("agent:any@v1")`
    (the kernel's stdlib allowlist is the only `import`).

    Secrets: a program never sees a key. Each http call passes
    `credential={"ref": "local.key.<service>", "header", "prefix",
    "about": {"label", "hosts": ["host[:port]"], "help"}}`
    (help(http.get)); the first call with no stored value posts a
    credential card and the user enters the key there. `about.hosts` is
    mandatory — the only destination the key is ever sent to.
    `connector.key.*` refs belong to the reviewed connectors; a program
    of yours cannot use them for a new service.
    """
    body = dict(body or {})
    unknown = set(body) - {"name", "version", "source"}
    if unknown:
        raise ValueError(
            f"create_program: unknown key(s) {sorted(unknown)} — body takes "
            "name / source / version?")
    name = body.get("name")
    version = body.get("version") or "v1"
    _check_name_version(name, version)
    spec = f"{name}@{version}"
    summary = _validate_source(spec, body.get("source"))
    sid = _space_id(spaceConfig)
    if _find(sid, name, version):
        raise ValueError(
            f"{spec} already exists in this space — update_program / "
            "edit_program to change it, or bump the version")
    _shadow_guard(sid, name, version)
    _ensure_store(sid)
    _ensure_collections(sid, _collections_of(spec, body["source"]))
    oid = _any().create_object(sid, {
        "type": "program",
        "name": name,
        "initialProperties": {"program": {"name": name, "version": version,
                                          "any_tool": False,
                                          "summary": summary}},
    })["objectId"]
    return _write_and_probe(sid, oid, spec, body["source"], summary)


@span(kind="getter")  # noqa: F821 - guest global
def read_program(spaceConfig, spec):
    """A program's source → {spec, objectId, source}.

    `spec` is "name@vN" for a program in `spaceConfig` (yours: pass
    baoSpaceConfig), or alias-qualified ("agent:remind@v1",
    "connectors:gmail@v1") for a shipped one — spaceConfig is then
    ignored. Read before edit_program, or to reuse a filter or query a
    program already proved. help(mod) shows only the docstrings.
    """
    alias, _, bare = spec.rpartition(":") if isinstance(spec, str) else ("", "", spec)
    name, version = _parse_spec(bare)
    if alias:
        sid = _overlay_aliases().get(alias)
        if not sid:
            raise ValueError(f"{spec}: no repo alias {alias!r} — known: "
                             f"{sorted(_overlay_aliases())}")
    else:
        sid = _space_id(spaceConfig)
    oid = _find(sid, name, version)
    if not oid:
        raise ValueError(f"{spec} not found" + ("" if alias else " in this space"))
    recs = _any().query(sid, oid, "program_source")
    if not recs:
        raise ValueError(f"{spec} has no source record")
    return {"spec": spec, "objectId": oid, "source": recs[0].get("code") or ""}


@span(kind="mutator")  # noqa: F821 - guest global
def update_program(spaceConfig, spec, source):
    # ADR-004 §4
    """Replace a program's whole source → {ok, objectId, spec, anyTool, probe, hint?}.

    Full-source replace of an EXISTING working-space program (same
    validation and post-save probe as create_program; the edit is live
    on the next use()). Prefer edit_program for point
    changes; use this when intentionally restructuring.
    """
    name, version = _parse_spec(spec)
    summary = _validate_source(spec, source)
    sid = _space_id(spaceConfig)
    oid = _find(sid, name, version)
    if not oid:
        raise ValueError(f"{spec} not found in this space — create_program to add it")
    _shadow_guard(sid, name, version)
    return _write_and_probe(sid, oid, spec, source, summary)


@span(kind="mutator")  # noqa: F821 - guest global
def edit_program(spaceConfig, spec, edits):
    """Surgical text edits on a program's source → {ok, objectId, spec, anyTool, probe, hint?}.

    `edits`: [{"oldText", "newText", "replaceAll"?}] — matched against
    the current source, all-or-nothing; oldText must be unique unless
    replaceAll (mirrors edit_markdown). Refused: an edit whose result
    drops main() or the module docstring, or fails any create-time
    check — nothing is written on a refusal. The edited program is
    use()-probed like a create; live on the next use().
    """
    name, version = _parse_spec(spec)
    sid = _space_id(spaceConfig)
    oid = _find(sid, name, version)
    if not oid:
        raise ValueError(f"{spec} not found in this space")
    recs = _any().query(sid, oid, "program_source")
    if not recs:
        raise ValueError(f"{spec} has no source record")
    old_code = recs[0].get("code") or ""
    code = _apply_edits(spec, old_code, edits)
    summary = _validate_source(spec, code)
    if _has_main(old_code) and not _has_main(code):
        raise ValueError(
            f"{spec}: this edit drops main() — the entry point triggers and "
            "consumers call; rewrite it instead of deleting it")
    return _write_and_probe(sid, oid, spec, code, summary)


@span(kind="mutator")  # noqa: F821 - guest global
def delete_program(spaceConfig, spec):
    """Delete a working-space program object → {ok, objectId, spec}.

    Permanent (no undo); anything still use()-ing the spec errors on
    its next load. Overlay programs are not deletable here — deploy
    owns them.
    """
    name, version = _parse_spec(spec)
    sid = _space_id(spaceConfig)
    oid = _find(sid, name, version)
    if not oid:
        raise ValueError(f"{spec} not found in this space")
    _any().delete_object(sid, oid)
    return {"ok": True, "objectId": oid, "spec": spec}
