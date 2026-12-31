"""The Main Context page against a REAL any server (`-m integration`).

What the offline fakes cannot show: the page is the root of the DERIVED
bundle `bao.context/v1`, so its id is a function of the space alone —
the same for every run, device and member — and the body is seeded once.

    ANYBAO_TEST_SERVER=http://127.0.0.1:<port> uv run pytest -m integration \
        tests/test_space_context_integration.py

Two more variables switch on the two-server test (two devices of one
account, or two members of one shared space, both already holding the
space): ANYBAO_TEST_SERVER_2=<url of the second server> and
ANYBAO_TEST_SHARED_SPACE=<a space id both servers hold>.
"""

import os
import time

import pytest

pytestmark = pytest.mark.integration

BUNDLE = "bao.context/v1"
HEADINGS = ["## Purpose", "## Where things go", "## Conventions",
            "## Decisions", "## Do not"]


def _headings(md):
    return [ln.strip() for ln in md.splitlines() if ln.startswith("## ")]


def _new_run(use):
    """Forget the loaded guest modules: the next `use("any@v1")` is a
    fresh instance with empty caches, as a new run (or another device's
    run) has.
    """
    for cell in use.__closure__ or ():
        v = cell.cell_contents
        if isinstance(v, dict) and "any@v1" in v:
            v.clear()
    return use("any@v1")


def _context_rows(client, space):
    rows = client.call("GET", f"/v1/spaces/{space}/bundles")["bundles"]
    return [b for b in rows if b["id"] == BUNDLE]


@pytest.fixture
def user_space(client, bao_space):
    """A user space next to a provisioned bao space (the guest reads
    `bao.space` to tell its own stores from the user's structure).
    """
    import uuid
    return client.call("POST", "/v1/spaces", {"name": f"it-ctx-{uuid.uuid4().hex[:8]}"})["id"]


def test_get_space_context_shape_and_it_never_creates(client, user_space, guest_use):
    c = guest_use("any@v1")
    got = c.get_space_context(user_space)
    assert got["objectId"] is None and got["markdown"] == ""
    assert got["structure"] == {"types": [], "collections": []}
    assert _context_rows(client, user_space) == []          # a read never installs

    c.create_collection(user_space, {"name": "Clients",
                                     "description": "People and companies we sell to"})
    c.create_object(user_space, {"name": "Acme", "collections": ["clients"]})
    got = c.get_space_context(user_space)
    assert got["objectId"] is None and _context_rows(client, user_space) == []
    row = next(r for r in got["structure"]["collections"] if r["key"] == "clients")
    assert {"key", "name", "parent", "count", "description", "app"} <= set(row)
    assert (row["name"], row["parent"], row["count"], row["app"]) == (
        "Clients", None, 1, False)
    quick = c.get_space_context(user_space, counts=False)["structure"]
    assert quick["collections"][0]["count"] is None


def test_ensure_is_idempotent_and_seeds_the_body_once(client, user_space, guest_use):
    c = guest_use("any@v1")
    first = c.ensure_space_context(user_space)
    assert first["created"] is True and first["objectId"]
    assert first["link"] == f"any://o/{user_space}/{first['objectId']}"
    body = client.get_markdown(user_space, first["objectId"])
    assert _headings(body) == HEADINGS                       # the five, once each, in order

    again = c.ensure_space_context(user_space)
    assert again["objectId"] == first["objectId"] and again["created"] is False
    assert client.get_markdown(user_space, first["objectId"]) == body

    # markdown is only the body of a page that has none
    third = c.ensure_space_context(user_space, "## Purpose\n\nsomething else")
    assert third["created"] is False
    assert client.get_markdown(user_space, first["objectId"]) == body

    rows = _context_rows(client, user_space)
    assert len(rows) == 1 and rows[0]["rootId"] == first["objectId"]
    assert rows[0]["derived"] is True and rows[0]["name"] == "Main Context"
    obj = client.query_objects(user_space, filter={"id": first["objectId"]})[0]
    assert obj["any"]["type"] == "page" and obj["any"]["name"] == "Main Context"


def test_the_same_page_for_a_new_run(client, user_space, guest_use):
    made = guest_use("any@v1").ensure_space_context(
        user_space, "## Purpose\n\nOur clients.\n\n## Where things go\n\n"
                    "## Conventions\n\n## Decisions\n\n## Do not\n\n- Never delete a client.")
    assert made["created"] is True
    c2 = _new_run(guest_use)                                 # empty caches, as another run
    got = c2.get_space_context(user_space)
    assert got["objectId"] == made["objectId"]
    assert _headings(got["markdown"]) == HEADINGS
    assert "Our clients." in got["markdown"] and "- Never delete a client." in got["markdown"]
    again = c2.ensure_space_context(user_space)
    assert again == {"link": made["link"], "objectId": made["objectId"], "created": False}
    assert len(_context_rows(client, user_space)) == 1


def test_a_line_written_after_the_seed_survives_ensure(client, user_space, guest_use):
    c = guest_use("any@v1")
    oid = c.ensure_space_context(user_space)["objectId"]
    c.append_markdown(user_space, oid, "- Never create a collection without asking.")
    c.edit_markdown(user_space, oid, [{"oldText": "## Purpose",
                                       "newText": "## Purpose\n\nThe team's CRM."}])
    c2 = _new_run(guest_use)
    assert c2.ensure_space_context(user_space)["created"] is False
    md = c2.get_space_context(user_space)["markdown"]
    assert _headings(md) == HEADINGS
    assert md.index("The team's CRM.") < md.index("## Where things go")
    assert md.rstrip().endswith("- Never create a collection without asking.")


def test_structural_mutators_carry_the_nudge(client, user_space, guest_use):
    c = guest_use("any@v1")
    made = c.create_collection(user_space, {"name": "Clients", "description": "Who we sell to"})
    nudge = made["contextPage"]
    assert nudge["objectId"] is None and "ensure_space_context" in nudge["hint"]
    assert _context_rows(client, user_space) == []           # the nudge never creates
    # a create that changed nothing carries none
    assert "contextPage" not in c.create_collection(user_space, {"name": "Clients"})

    oid = c.ensure_space_context(user_space)["objectId"]
    made = c.create_collection(user_space, {"name": "Suppliers", "description": "Who we buy from"})
    assert made["contextPage"]["objectId"] == oid and "edit_markdown" in made["contextPage"]["hint"]
    # a new run finds the page with one registry read
    c2 = _new_run(guest_use)
    gone = c2.delete_collection(user_space, "suppliers")
    assert gone["contextPage"]["objectId"] == oid


def test_doubled_headings_are_reported_and_healed(client, user_space, guest_use):
    """Two members that seed the page at the same moment both write the
    five headings; the merged body holds them twice (seen on two real
    accounts, 2026-12-31). The page a merge leaves is rebuilt here by
    one writer: the block shape is the same.
    """
    c = guest_use("any@v1")
    if not hasattr(c, "_Client") or not hasattr(c._Client, "_heal_context"):
        pytest.skip("this any@v1 has no doubled-heading repair")
    oid = c.ensure_space_context(user_space)["objectId"]
    doubled = "\n\n".join(
        part for h in HEADINGS
        for part in (h, h, "- a line under " + h[3:]))
    client.put_markdown(user_space, oid, doubled)
    got = c.get_space_context(user_space)
    assert "doubledHeadings" in got
    healed = c.ensure_space_context(user_space)
    assert healed["created"] is False and healed["healed"] == 5
    md = c.get_space_context(user_space)
    assert "doubledHeadings" not in md and _headings(md["markdown"]) == HEADINGS
    for h in HEADINGS:                                       # no line was lost or moved
        line = "- a line under " + h[3:]
        assert md["markdown"].index(h) < md["markdown"].index(line)
    assert "healed" not in c.ensure_space_context(user_space)


def test_two_servers_resolve_the_same_page(client, guest_use, bao_space):
    """Two devices or two members: the page id is derived from the
    space, so the second server finds the SAME object once it has synced.
    """
    other_url = os.environ.get("ANYBAO_TEST_SERVER_2")
    shared = os.environ.get("ANYBAO_TEST_SHARED_SPACE")
    if not (other_url and shared):
        pytest.skip("set ANYBAO_TEST_SERVER_2 and ANYBAO_TEST_SHARED_SPACE")
    from conftest import AnyHttp
    other = AnyHttp(other_url)
    oid = guest_use("any@v1").ensure_space_context(shared)["objectId"]
    deadline = time.time() + 60
    rows = []
    while time.time() < deadline:
        rows = _context_rows(other, shared)
        if rows and other.get_markdown(shared, oid).strip():
            break
        time.sleep(1)
    assert [r["rootId"] for r in rows] == [oid] and rows[0]["derived"] is True
    assert other.get_markdown(shared, oid) == client.get_markdown(shared, oid)
