"""llm@v1 `json_values` (ADR-005 §1.8) against a brute-force oracle on
real strings, and the reply shapes it was written for.

The oracle holds the same rule as the code, but decodes with
`json.loads` over every substring instead of `raw_decode` and walks the
text one character at a time: it shows the code follows the rule, not
that the rule is right.
"""

import itertools
import json
import random

import pytest
from kernelenv import load_kernel

# the real programs, under the kernel's own builtins and import gate
_use = load_kernel().use
json_values, NoValues = _use("llm@v1").json_values, _use("llm@v1").NoValues
Rejected = _use("rejected@v1").Rejected
schemas = _use("schemas@v1")
extraction_item = schemas.extraction_item


# --- the oracle ----------------------------------------------------------------

def decode_at(text, i):
    """The JSON object that starts at text[i], and the index after it. A JSON
    object has no proper prefix that is also one: the first that parses is it.
    """
    for j in range(i + 1, len(text) + 1):
        if text[j - 1] == "}":
            try:
                return json.loads(text[i:j], strict=False), j
            except ValueError:
                continue
    return None


def oracle(text, fits):
    values, rejected, k = [], 0, 0
    while k < len(text):
        if text[k] == "{":
            hit = decode_at(text, k)
            if hit is not None and fits(hit[0]):
                values.append(hit[0])
                k = hit[1]
                continue
            rejected += 1
        k += 1
    return values, rejected


def scan(text, fits):
    def accept(obj):
        if not fits(obj):
            raise Rejected("does not fit")
    try:
        values, rejected = json_values(text, accept)
    except NoValues as e:
        return [], len(e.rejected)
    return values, len(rejected)


FRAGMENTS = [
    "ok", "[x]", "```json", ",", '"', "}", "\n",  # prose and decoys, no '{'
    '{"a": 1}',                                   # a good object
    '{"b": "x\ny"}',                              # raw newline inside a string
    '{"c": {"a": 2}, "e": "}{"}',                 # nested object, braces in a string
    '{"f": ',                                     # cut off, or a wrapper's start
    "{oops",                                      # broken, no string
    '{"g": "no close}',                           # broken, a '}' inside the string
]
FITS = {"every object": lambda o: True, "objects with a": lambda o: "a" in o}


@pytest.mark.parametrize("fits", FITS.values(), ids=FITS)
@pytest.mark.parametrize("n", range(5))
def test_matches_the_oracle_on_every_text(n, fits):
    for parts in itertools.product(FRAGMENTS, repeat=n):
        text = "".join(parts)
        assert scan(text, fits) == oracle(text, fits), repr(text)


@pytest.mark.parametrize("fits", FITS.values(), ids=FITS)
def test_matches_the_oracle_on_random_texts(fits):
    rnd = random.Random(20261214)
    for _ in range(3000):
        text = "".join(rnd.choice(FRAGMENTS) for _ in range(rnd.randint(5, 14)))
        assert scan(text, fits) == oracle(text, fits), repr(text)


def _value(rnd, depth=0):
    kind = rnd.choice(["str", "int", "bool", "null", "list", "obj"][:6 if depth < 3 else 2])
    if kind == "str":
        return "".join(rnd.choice('xyu_"{}[]\\\n é') for _ in range(rnd.randint(0, 6)))
    if kind == "list":
        return [_value(rnd, depth + 1) for _ in range(rnd.randint(0, 3))]
    if kind == "obj":
        return _object(rnd, depth + 1)
    return {"int": rnd.randint(-5, 5), "bool": rnd.random() < 0.5, "null": None}[kind]


def _object(rnd, depth=0):
    return {f"k{i}": _value(rnd, depth) for i in range(rnd.randint(0, 3))}


def test_objects_in_prose_come_back_unchanged():
    rnd = random.Random(7)

    def prose():
        return "".join(rnd.choice("ab [],:\"}`\\\n\t ") for _ in range(rnd.randint(0, 8)))
    for _ in range(2000):
        objs = [_object(rnd) for _ in range(rnd.randint(0, 4))]
        text = prose() + "".join(
            json.dumps(o, ensure_ascii=rnd.random() < 0.5) + prose() for o in objs)
        assert scan(text, lambda o: True) == (objs, 0), repr(text)


# --- reply shapes, with a real schema --------------------------------------------

A = '{"category": "fact", "context": "a", "fromSeq": 1}'
B = '{"category": "lesson", "context": "b", "fromSeq": 2}'


@pytest.mark.parametrize("text, contexts, n_rejected", [
    (f"{A}\n{B}", ["a", "b"], 0),
    (f"```jsonl\n{A}\n{B}\n```", ["a", "b"], 0),
    (f"[{A}, {B}]", ["a", "b"], 0),
    (f"Note [turn 349]:\n{A}\nSee [x].", ["a"], 0),
    (f"Note {{x}}: [{A}]", ["a"], 1),
    (f'{{"candidates": [{A}, {B}]}}', ["a", "b"], 1),               # a wrapper
    (f'{A}\n{{"category": "fact", "context": "oops \\"x}}\n{B}', ["a", "b"], 1),
    (f'{A}\n{{"category": "fact", "context": "trunc', ["a"], 1),
    (f'{A}\n{{"category": "fact", "meta": {{"src": 1}}, "context": "cut', ["a"], 2),
    ('{"category": "fact", "context": "l1\nl2"}', ["l1\nl2"], 0),
    (r'{"category": "fact", "context": "a\_b c\\_d \u00e9"}', ["a_b c\\_d é"], 0),
    (f'{{"category": "fact", "context": "n", "confidence": NaN}}{A}', ["a"], 1),
])
def test_reply_shapes(text, contexts, n_rejected):
    values, rejected = json_values(text, extraction_item)
    assert [v["context"] for v in values] == contexts
    assert len(rejected) == n_rejected


@pytest.mark.parametrize("text", [
    "NONE", " none \n", "None.", "null", "[]", "```\nNONE\n```", "```json\n[]\n```"])
def test_an_empty_answer_is_no_error(text):
    assert json_values(text, extraction_item) == ([], [])


@pytest.mark.parametrize("text, n_rejected", [
    ('{"category": "fact", "meta": {"src": 1}, "context": "cut', 2),
    ('{"candidates": []}', 1),
    ("I found nothing worth keeping.", 0),
    ("", 0),
])
def test_nothing_usable_raises(text, n_rejected):
    with pytest.raises(NoValues) as e:
        json_values(text, extraction_item)
    assert len(e.value.rejected) == n_rejected


@pytest.mark.parametrize("bug", [ValueError, KeyError, TypeError])
def test_a_bug_in_accept_is_not_a_rejected_item(bug):
    def accept(obj):
        raise bug("a mistake in the check")
    with pytest.raises(bug, match="a mistake in the check") as e:
        json_values(f"{A}\n{B}", accept)
    assert not isinstance(e.value, NoValues)


def nested(n, inner="1"):
    return '{"a":' * n + inner + "}" * n


def test_nesting_is_bounded():
    # past the bound the kernel's json parser traps the run
    assert scan(nested(100), lambda o: True) == ([json.loads(nested(100))], 0)
    deep = "nested deeper than 100"
    for text in (nested(101), '{"b": [], "a":' * 101, '{"b": "}", "a":' * 101):
        with pytest.raises(NoValues) as e:
            json_values(text, extraction_item)
        # ('[]' is a level too, so the second '{' of that text is still too deep)
        assert deep in e.value.rejected[0] and deep not in e.value.rejected[2]
    # brackets in a string, and objects side by side, are not nesting
    flat = [{"s": '{["' * 200}] * 200
    assert scan(json.dumps(flat), lambda o: True) == (flat, 0)


# --- the schemas ------------------------------------------------------------------

@pytest.mark.parametrize("item", [
    {"category": "fact", "context": "a"},
    {"category": "episode", "context": ""},       # the program's rule, not the shape's
    {"category": "fact", "context": "a", "body": None, "confidence": "8", "fromSeq": 3,
     "extra": {}},
])
def test_extraction_item_takes(item):
    assert extraction_item(item) is item


@pytest.mark.parametrize("item, why", [
    ({"src": 1}, "must contain"),
    ({"category": "fact"}, "context"),
    ({"category": ["fact"], "context": "a"}, "category must be string"),
    ({"category": "fact", "context": "a", "confidence": [8]}, "confidence"),
])
def test_extraction_item_refuses(item, why):
    with pytest.raises(Rejected, match=why):
        extraction_item(item)


@pytest.mark.parametrize("name, takes, refuses", [
    ("linkgen_link", {"to": "n1", "type": "part_of"}, {"to": "n1"}),
    ("reflection_verdict",
     {"insight": None, "contradictions": [{"a": "m1", "b": "m2"}]}, {"a": "m1", "b": "m2"}),
    ("reflection_verdict", {"insight": {"context": "c"}}, {"context": "c", "body": "b"}),
    ("evolution_update", {"context": "c", "tags": "a, b"}, {"context": ["c"]}),
    ("memory_verdict", {"action": "create", "mergedInto": None}, {"mergedInto": "m1"}),
    ("enrich_unit", {"statement": "s", "entities": None}, {"statement": "s", "sourceBlocks": [1]}),
    ("enrich_action", {"unitId": "u1", "outcome": "new", "update": {"value": 5}},
     {"kind": None, "field": None, "value": ""}),
    ("research_plan", {"followUps": ["q", 2]}, {"followUps": "q"}),
])
def test_each_schema_takes_an_item_and_refuses_a_fragment(name, takes, refuses):
    accept = getattr(schemas, name)
    assert accept(takes) is takes
    with pytest.raises(Rejected):
        accept(refuses)


def test_a_refused_list_item_is_named_by_its_index():
    with pytest.raises(Rejected, match=r"data\.entities\[1\] must be string"):
        schemas.enrich_unit({"statement": "s", "entities": ["a", 2]})
