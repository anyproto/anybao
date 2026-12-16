"""Compile schemas/<repo>/*.json into repos/<repo>/programs/schemas@v1.py
(ADR-005 §1.8): one `accept` function per schema, importing the stdlib and
`rejected@v1` only.

    make schemas         write the generated programs
    make schemas-check   fail when a checked-in one is missing or stale
"""

import argparse
import json
import sys
from pathlib import Path

import fastjsonschema

ROOT = Path(__file__).resolve().parents[1]

# fastjsonschema ignores a keyword it does not know, so a typo would
# check nothing: only these pass, and a new one is added here first
KEYWORDS = {"type", "required", "properties", "items", "enum", "description"}

HEADER = '''\
"""GENERATED from schemas/{repo}/*.json by tools/gen_schemas.py — do not edit.

Edit the schema, then run `make schemas` (ADR-005 §1.8). Each function
returns its argument, or raises `Rejected` when it does not fit.
Compiled with fastjsonschema {version} (BSD-3-Clause, (c) Michal Horejsek).
"""

from decimal import Decimal

Rejected = use("{rejected}").Rejected


class JsonSchemaValueException(Rejected):
    def __init__(self, message, value=None, name=None, definition=None, rule=None):
        super().__init__(message)


JsonSchemaValuesException = JsonSchemaValueException
NoneType = type(None)
'''


class BadSchema(ValueError):
    """A schema that would not check what its author means."""


def _check(schema, where):
    if not isinstance(schema, dict):
        raise BadSchema(f"{where}: a schema is an object")
    unknown = sorted(set(schema) - KEYWORDS)
    if unknown:
        raise BadSchema(f"{where}: keywords not allowed: {', '.join(unknown)}")
    props = schema.get("properties", {})
    undeclared = sorted(set(schema.get("required", [])) - set(props))
    if undeclared:
        raise BadSchema(f"{where}: required but not in properties: {', '.join(undeclared)}")
    for key, sub in props.items():
        _check(sub, f"{where}.{key}")
    if "items" in schema:
        _check(schema["items"], f"{where}[]")


def compile_schema(name, schema):
    """The source of `def <name>(data, …)` for one schema."""
    if not name.isidentifier():
        raise BadSchema(f"{name}: the file name must be a Python identifier")
    _check(schema, name)
    if schema.get("type") != "object" or not schema.get("required"):
        raise BadSchema(f"{name}: the top level must be an object with a required key, "
                        "or it accepts any fragment")
    code = fastjsonschema.compile_to_code(schema, use_default=False, use_formats=False)
    prelude, marker, body = code.partition("def validate(")
    if not marker or "def " in body or "REGEX_PATTERNS" in prelude:
        raise BadSchema(f"{name}: fastjsonschema's output changed shape; review the generator")
    return f"def {name}({body.rstrip()}\n"


def generate(root, repo):
    """The program source for one repo, or None when it has no schemas."""
    paths = sorted((root / "schemas" / repo).glob("*.json"))
    if not paths:
        return None
    # another repo reaches the agent's programs by alias (ADR-009)
    rejected = "rejected@v1" if repo == "_agent" else "agent:rejected@v1"
    parts = [HEADER.format(repo=repo, version=fastjsonschema.VERSION, rejected=rejected)]
    parts += [compile_schema(p.stem, json.loads(p.read_text())) for p in paths]
    return "\n\n".join(parts)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare, write nothing")
    args = parser.parse_args(argv)
    stale = []
    for repo in sorted(p.name for p in (root / "repos").iterdir() if p.is_dir()):
        out = root / "repos" / repo / "programs" / "schemas@v1.py"
        want = generate(root, repo)
        have = out.read_text() if out.exists() else None
        if want == have:
            continue
        if args.check:
            stale.append(str(out.relative_to(root)))
        elif want is None:
            out.unlink()
        else:
            out.write_text(want)
    if stale:
        print(f"stale: {', '.join(stale)} — run `make schemas`", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
