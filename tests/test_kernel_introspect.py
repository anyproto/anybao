"""Native introspection (runtime/guest/app.py, ADR-010 §2): `inspect`
is tier-1 importable, describe() renders docstring + typed signatures
with span kind tags, help() prints through the cell's traced print.
Runs the REAL kernel via kernelenv — the only fake is the effect
boundary.
"""

import inspect as host_inspect
import types

import pytest
from kernelenv import load_kernel

SRC = '''\
"""Fake connector — one-liner summary.

Body line of the module docstring."""


def _hidden(x):
    """Never listed."""
    return x


@span("fake.list_things", kind="getter")
def list_things(owner: str, state: str | None = None) -> dict:
    """List things, newest first.

    Returns {ok, items}."""
    return {"ok": True, "items": [owner, state]}


@span("fake.delete_thing", kind="mutator")
def delete_thing(owner, number):
    """Delete one thing."""
    return {"ok": True}


def plain(a, b=2):
    return a + b


def main(args):
    return {}
'''


def guest_module(app, src=SRC, name="fake"):
    """A module exec'd exactly the way use() does it (ADR-004), minus
    the resolve effect.
    """
    mod = types.ModuleType(name)
    mod.__dict__.update(app._fresh_ns())
    exec(compile(src, f"<{name}@v1>", "exec"), mod.__dict__)
    return mod


def test_inspect_is_importable_and_sees_signatures():
    app = load_kernel()
    out = app._run_cell(
        "import inspect\n"
        "def f(a: int, b=1) -> int:\n"
        "    return a + b\n"
        "print(str(inspect.signature(f)))\n",
        "c1",
    )
    assert out["ok"], out
    assert out["prints"][0]["repr"] == "(a: int, b=1) -> int"


def test_describe_module_lists_public_methods():
    app = load_kernel()
    mod = guest_module(app)
    out = app.describe(mod)
    # module docstring leads, in full
    assert out.startswith("Fake connector — one-liner summary.")
    assert "Body line of the module docstring." in out
    # typed signature + kind tag + first doc line only
    assert ("list_things(owner: str, state: str | None = None) -> dict "
            "[getter] — List things, newest first.") in out
    assert "delete_thing(owner, number) [mutator] — Delete one thing." in out
    # undecorated public function: signature, no tag
    assert "plain(a, b=2)" in out
    # hidden: underscore names, main, and the kernel-injected globals
    assert "_hidden" not in out
    assert "\n  main(" not in out
    assert "Returns {ok, items}" not in out  # method bodies stay out
    for injected in ("use(", "subcell(", "uuid4("):
        assert injected not in out


def test_describe_function_gives_full_docstring():
    app = load_kernel()
    mod = guest_module(app)
    out = app.describe(mod.list_things)
    assert out.splitlines()[0] == (
        "list_things(owner: str, state: str | None = None) -> dict [getter]")
    assert "Returns {ok, items}." in out


def test_span_stamps_kind_and_preserves_signature():
    app = load_kernel()
    mod = guest_module(app)
    assert mod.list_things.__span_kind__ == "getter"
    assert mod.delete_thing.__span_kind__ == "mutator"
    sig = str(host_inspect.signature(mod.list_things))
    assert sig == "(owner: str, state: str | None = None) -> dict"


def test_help_prints_through_the_cell_printer():
    app = load_kernel()
    out = app._run_cell(
        "def f(a: int) -> int:\n"
        '    """Add one."""\n'
        "    return a + 1\n"
        "help(f)\n",
        "c1",
    )
    assert out["ok"], out
    assert out["prints"][0]["repr"] == "f(a: int) -> int\nAdd one."


def test_tool_docs_composes_from_real_programs():
    """The ## Tools block (toolcaller `_tool_docs`, ADR-010 §3) built
    from REAL program sources through the real kernel: one line per tool
    (its docstring summary), help() serves the methods; any@v1 declares
    `__any_listing__ = "names"` and keeps a section with its method names
    — listed ones only.
    """
    app = load_kernel(effect=lambda n, p: {})
    tc = app.use("toolcaller@v1")

    class C:
        def list_types(self, space):
            return [{"id": "progT", "xKey": "program"}]

        def query_objects(self, space, filter=None, **kw):
            return [
                {"id": "p0", "createdAt": 0, "program":
                    {"name": "any", "version": "v1", "any_tool": True}},
                {"id": "p1", "createdAt": 1, "program":
                    {"name": "webSearch", "version": "v1", "any_tool": True}},
                {"id": "p2", "createdAt": 2, "program":
                    {"name": "memory", "version": "v1", "any_tool": True}},
            ]

    docs = tc._tool_docs(C(), "space")
    assert docs.startswith("## Tools")
    assert ('- **webSearch** `use("webSearch@v1")` — Grounded web search — '
            "synthesized answers with real source urls.") in docs
    assert "- **memory** `use(\"memory@v1\")` — " in docs
    assert "search(*queries)" not in docs              # methods are help()'s
    assert "### any" in docs and 'Import: `use("any@v1")`' in docs
    names = docs.split("signature and doc): ", 1)[1].split("\n", 1)[0].split(", ")
    assert "create_object" in names and "query_objects" in names
    assert "append_turn" not in names and "create_memory" not in names   # unlisted
    assert "  create_object(" not in docs              # names, not signatures


def test_import_error_teaches_inspect_and_help():
    app = load_kernel()
    out = app._run_cell(
        "try:\n"
        "    import socket\n"
        "except ImportError as e:\n"
        "    print(str(e))\n",
        "c1",
    )
    assert out["ok"], out
    msg = out["prints"][0]["repr"]
    assert "inspect" in msg
    assert "help()" in msg


def test_inferschema_is_a_cell_global():
    # the data-shape counterpart of describe() (ADR-010 §2): filters
    # ground in an observed shape, not a guessed one (dev task A19)
    app = load_kernel()
    out = app._run_cell(
        'row = {"id": "o1", "any": {"name": "Ship", "type": "task"},'
        ' "task": {"status": "open"}}\n'
        "print(inferSchema(row))\n",
        "c1",
    )
    assert out["ok"], out
    shape = out["prints"][0]["repr"]
    assert shape.startswith("{id:str")          # id is top-level in the shape
    assert "any:{name:str" in shape
    assert "task:{status:str}" in shape


def test_span_name_derives_from_module_and_def():
    """ADR-003 §4b (2026-08-14): span(name=None) records the anchor
    `<module>.<def>` read off the decorated function; an explicit name
    stays a deliberate display override; no module context (cell code)
    falls back to the bare def name.
    """
    app = load_kernel()
    recorded = []
    app._effect = lambda name, payload=None: recorded.append((name, payload)) or {}

    mod = types.ModuleType("mytool")
    mod.span = app.span
    exec(compile(
        '@span(kind="getter")\n'
        "def go(x):\n"
        "    return x\n"
        "\n"
        "\n"
        '@span("mytool.public", kind="mutator")\n'
        "def _hidden(x):\n"
        "    return x\n",
        "<m>", "exec"), mod.__dict__)

    mod.go(1)
    assert recorded[0] == ("span.begin", {"name": "mytool.go",
                                          "input": {"x": 1}, "kind": "getter"})
    assert recorded[1][0] == "span.end"
    assert mod.go.__span_kind__ == "getter"

    recorded.clear()
    mod._hidden(2)
    assert recorded[0][1]["name"] == "mytool.public"   # override wins

    recorded.clear()
    g = dict(app._fresh_ns())          # cell-shaped namespace: no __name__
    exec(compile('@span(kind="getter")\ndef solo():\n    return 1\n',
                 "<c>", "exec"), g)
    g["solo"]()
    assert recorded[0][1]["name"] == "solo"


def test_module_print_reaches_the_calling_cells_digest():
    """ADR-003 §3 (2026-09-09): a program module's print() is the
    active cell's printer; outside a cell it is a no-op.
    """
    from kernelenv import load_kernel
    src = 'def hi():\n    print("from module")\n    return 1\n' \
          'print("at import")\n'
    k = load_kernel(module_source=lambda spec: src if spec == "p@v1" else None)
    r = k._run_cell('m = use("p@v1")\nm.hi()', "c1")
    assert r["ok"], r["error"]
    assert [p["repr"] for p in r["prints"]] == ["at import", "from module"]
    r = k._run_cell("m.hi()", "c2")
    assert [p["repr"] for p in r["prints"]] == ["from module"]
    k._ns["print"]   # restored after the cell: a module print now goes nowhere
    k._ns["m"].hi()


def test_help_on_http_verbs_and_env_teaches_credential_injection():
    """ADR-021 §8.7: `help(http.get)` names `credential=` and the
    `local.key.*` namespace, `help(env)` says it is never a secret —
    the anyscribe run (BOB-87) showed bao reaching for `env()` because
    `help(http.get)` printed only the signature.
    """
    app = load_kernel()
    for verb in ("get", "post", "put", "patch", "delete", "head"):
        out = app.describe(getattr(app.http, verb))
        assert out.splitlines()[0].startswith(f"{verb}(url, **kw)"), out
        assert "credential" in out and "local.key." in out, (verb, out)
        assert "about" in out and "hosts" in out, (verb, out)
    env_doc = app.describe(app.env)
    assert "secrets never enter guest code" in env_doc, env_doc
    assert "credential=" in env_doc, env_doc


def test_span_label_rides_span_begin_and_is_checked_at_load():
    # ADR-034 §3 layer 2: the label is a template over the method's own
    # arguments; the kernel sends it beside `kind`
    app = load_kernel()
    recorded = []
    app._effect = lambda name, payload=None: recorded.append((name, payload)) or {}
    mod = types.ModuleType("linear")
    mod.span = app.span
    exec(compile(
        '@span(kind="mutator", label="Creating the issue “{title}” in {team.key}")\n'
        "def create_issue(team, title, *, draft=False):\n"
        "    return 1\n"
        "\n"
        "\n"
        '@span(kind="getter")\n'
        "def plain(x):\n"
        "    return x\n",
        "<m>", "exec"), mod.__dict__)
    mod.create_issue({"key": "BAO"}, "Crash")
    assert recorded[0] == ("span.begin", {
        "name": "linear.create_issue", "kind": "mutator",
        "input": {"team": {"key": "BAO"}, "title": "Crash"},
        "label": "Creating the issue “{title}” in {team.key}"})
    assert mod.create_issue.__span_label__.startswith("Creating")
    recorded.clear()
    mod.plain(1)
    assert "label" not in recorded[0][1]      # no label, no field
    assert mod.plain.__span_label__ is None

    def load(src):
        m = types.ModuleType("bad")
        m.span = app.span
        exec(compile(src, "<m>", "exec"), m.__dict__)
        return m

    # a placeholder that names no argument fails when the module loads
    with pytest.raises(ValueError, match="names no argument"):
        load('@span(label="Updating {titel}")\ndef f(title):\n    pass\n')
    with pytest.raises(ValueError, match="non-empty"):
        load('@span(label=" ")\ndef f(title):\n    pass\n')
    # host-derived refs, keyword-only arguments and **kwargs methods pass
    load('@span(label="Updating {object} in {space} ×{n}")\ndef f(space, object_id):\n    pass\n')
    load('@span(label="{draft}")\ndef f(*, draft=False):\n    pass\n')
    load('@span(label="{anything.at.all}")\ndef f(**named):\n    pass\n')
    # alternatives: the first argument path that holds a value fills the slot
    load('@span(label="{body.name|title}")\ndef f(body, title=None):\n    pass\n')
    with pytest.raises(ValueError, match="names no argument"):
        load('@span(label="{body.name|titel}")\ndef f(body, title=None):\n    pass\n')


def test_a_loaded_module_knows_its_program_and_its_spans_say_it():
    # ADR-034 §2: use() stamps the program's identity on the module;
    # every @span in it sends it on span.begin
    begins = []
    src = '@span(kind="getter")\ndef whoami():\n    return 1\n'
    app = load_kernel(
        module_source=lambda spec: src if spec.endswith("linear@v1") else None,
        on_span=lambda n, p: begins.append(p) if n == "span.begin" else None)
    mod = app.use("connectors:linear@v1")
    assert mod.__any_program__ == {"spec": "linear@v1"}   # the fake has no space
    mod.whoami()
    assert begins[0]["program"] == {"spec": "linear@v1"}
    # a program object in a space is named by its link — programs live in
    # any space, so the link (space + object) is the identity
    assert app._program_of("connectors:linear@v1",
                           {"spaceId": "sp-conn", "objectId": "obj-linear"}) == {
        "spec": "linear@v1", "link": "any://o/sp-conn/obj-linear"}
    # the program object's picture rides along when it has one
    assert app._program_of("linear@v1", {
        "spaceId": "sp-conn", "objectId": "obj-linear",
        "icon": "any://f/sp-conn/file1"})["icon"] == "any://f/sp-conn/file1"
    # a source with no object behind it (local dir, inline) has no link
    assert app._program_of("dev@v1", {"spaceId": "local", "objectId": "dev@v1"}) == {
        "spec": "dev@v1"}
    assert app._program_of("x@v1", {"spaceId": "", "objectId": "inline"}) == {"spec": "x@v1"}
