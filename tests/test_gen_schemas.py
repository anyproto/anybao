"""tools/gen_schemas.py (ADR-005 §1.8): what it refuses, and that a
stale generated program fails the check.
"""

import importlib.util
import json
import symtable
from pathlib import Path
from types import SimpleNamespace

import pytest
from kernelenv import load_kernel

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("gen_schemas", ROOT / "tools" / "gen_schemas.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

GOOD = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}}


def test_the_checked_in_programs_are_current():
    assert gen.main(["--check"]) == 0


@pytest.mark.parametrize("schema, why", [
    ({**GOOD, "requird": ["a"]}, "requird"),
    ({**GOOD, "properties": {"a": {"$ref": "https://example.com/s"}}}, r"\$ref"),
    ({"type": "object", "properties": {"a": {}}}, "required key"),
    ({"type": "array", "items": GOOD}, "required key"),
    ({**GOOD, "required": ["b"]}, "not in properties: b"),
    ({**GOOD, "properties": {"a": {"type": "strin"}}}, "(?i)type"),
])
def test_refuses_a_schema_that_would_check_too_little(schema, why):
    with pytest.raises(ValueError, match=why):
        gen.compile_schema("x", schema)


@pytest.mark.parametrize("repo, spec", [
    ("_agent", "rejected@v1"), ("_connectors", "agent:rejected@v1")])
def test_every_repo_raises_the_class_of_the_agent_repo(tmp_path, repo, spec):
    (tmp_path / "schemas" / repo).mkdir(parents=True)
    (tmp_path / "schemas" / repo / "item.json").write_text(json.dumps(GOOD))
    class Rejected(Exception):
        pass
    g = {"use": {spec: SimpleNamespace(Rejected=Rejected)}.__getitem__}
    exec(gen.generate(tmp_path, repo), g)
    assert g["item"]({"a": "x"}) == {"a": "x"}
    with pytest.raises(Rejected, match="must contain"):
        g["item"]({})


@pytest.mark.parametrize("path", sorted((ROOT / "repos").glob("*/programs/schemas@v1.py")),
                         ids=lambda p: p.parts[-3])
def test_the_generated_code_uses_only_names_the_kernel_has(path):
    """Python looks a name up when its line runs, so a missing builtin
    would show only on the one bad item that reaches it.
    """
    def read(table):
        out = {s.get_name() for s in table.get_symbols() if s.is_referenced() and s.is_global()}
        return out.union(*map(read, table.get_children()))
    top = symtable.symtable(path.read_text(), str(path), "exec")
    own = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()}
    assert read(top) - own <= set(load_kernel()._fresh_ns()["__builtins__"]) | {"use"}


def test_check_fails_until_regenerated(tmp_path, capsys):
    programs = tmp_path / "repos" / "_r" / "programs"
    source = tmp_path / "schemas" / "_r" / "item.json"
    for d in (programs, source.parent):
        d.mkdir(parents=True)
    out = programs / "schemas@v1.py"

    def check():
        return gen.main(["--check"], root=tmp_path)

    source.write_text(json.dumps(GOOD))
    assert check() == 1 and not out.exists()                      # missing
    assert "make schemas" in capsys.readouterr().err
    assert gen.main([], root=tmp_path) == 0 and check() == 0
    source.write_text(json.dumps({**GOOD, "required": ["a", "b"], "properties": {
        "a": {"type": "string"}, "b": {"type": "string"}}}))
    assert check() == 1                                           # schema edited
    gen.main([], root=tmp_path)
    out.write_text(out.read_text().replace("must be string", "must be text"))
    assert check() == 1                                           # output edited
    source.unlink()
    assert check() == 1                                           # schema gone
    gen.main([], root=tmp_path)
    assert not out.exists() and check() == 0
