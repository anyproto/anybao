"""programs/config@v1 — the agent config store surface, run under the
REAL guest kernel (kernelenv) with `config.get`/`config.set` faked.
The MCP row guard (ADR-032 §2/§3): a misspelt key ref never reaches
the store.
"""

import pytest
from kernelenv import load_kernel

URL = "https://api.oreilly.com/api/search/v1/mcp"


def kernel(rows=None):
    rows = rows if rows is not None else {}

    def eff(name, payload):
        if name == "config.get":
            if payload["key"] not in rows:
                raise KeyError(f"no config row {payload['key']!r}")
            return {"value": rows[payload["key"]]}
        if name == "config.set":
            rows[payload["key"]] = payload["value"]
            return {}
        raise AssertionError(f"unexpected effect {name}")

    app = load_kernel(effect=eff)
    return app.use("config@v1"), rows


def test_set_stores_a_well_formed_mcp_row_with_or_without_a_key():
    cfg, rows = kernel()
    row = {"transport": "http", "url": URL, "api_key_ref": "mcp.key.oreilly"}
    assert cfg.set("mcp.server.oreilly", row) == {"key": "mcp.server.oreilly", "value": row}
    assert rows["mcp.server.oreilly"] == row
    cfg.set("mcp.server.pub", {"url": "https://mcp.example/mcp", "api_key_ref": None})
    assert rows["mcp.server.pub"]["api_key_ref"] is None
    cfg.set("mcp.server.pub", None)          # unset passes untouched
    assert rows["mcp.server.pub"] is None


@pytest.mark.parametrize("ref", ["oreilly.key.mcp", "oreilly.mcp.key", "connector.key.oreilly",
                                 "llm.key.oreilly", 7])
def test_set_refuses_a_key_ref_outside_the_mcp_key_namespace(ref):
    cfg, rows = kernel()
    with pytest.raises(ValueError) as e:
        cfg.set("mcp.server.oreilly", {"transport": "http", "url": URL, "api_key_ref": ref})
    msg = str(e.value)
    assert "`mcp.key.oreilly`" in msg and "always `mcp.key.<id>`" in msg
    assert "mcp.server.oreilly" not in rows


def test_set_refuses_a_rowless_shape_and_a_bad_id():
    cfg, rows = kernel()
    with pytest.raises(ValueError, match="an MCP server row is"):
        cfg.set("mcp.server.x", {"transport": "http"})
    with pytest.raises(ValueError, match="an MCP server row is"):
        cfg.set("mcp.server.x", "not-an-object")
    with pytest.raises(ValueError, match=r"an MCP server id is \[a-z\]"):
        cfg.set("mcp.server.OReilly", {"url": URL, "api_key_ref": None})
    assert rows == {}


def test_other_keys_pass_straight_through():
    cfg, rows = kernel()
    tier = {"provider": "anthropic", "model": "m", "base_url": "https://api.anthropic.com",
            "api_key_ref": "llm.key.anthropic"}
    cfg.set("llm.tier.codegen", tier)
    assert rows["llm.tier.codegen"] == tier
    assert cfg.get("llm.tier.codegen") == tier
    assert cfg.set_model("llm.tier.codegen", "m2")["value"]["model"] == "m2"


# --- LLM role rows that point at a config (ADR-040 §4) ------------------------

RECORD = {"id": "a", "provider": "anthropic", "model": "m", "base_url": "https://x",
          "options": {"top_p": 1}}
POINTER = {"config": "a", "provider": "anthropic", "model": "m", "base_url": "https://x",
           "options": {"top_p": 1}, "api_key_ref": None}


def llm_kernel(rows):
    def eff(name, payload):
        if name == "config.get":
            return {"value": rows[payload["key"]]}
        if name == "llmconfig.get":
            return {"value": RECORD if payload["id"] == "a" else None}
        assert name == "config.set", name
        rows[payload["key"]] = payload["value"]
        return {}
    return load_kernel(effect=eff).use("config@v1")


def test_an_edit_beside_a_pointer_is_refused_not_lost():
    rows = {"llm.tier.codegen": POINTER}
    cfg = llm_kernel(rows)
    with pytest.raises(ValueError, match="no effect — `llm.use_config"):
        cfg.set("llm.tier.codegen", {**POINTER, "model": "m2"})
    for field, value in (("options", {"top_p": 2}), ("options", None), ("traits", {"vision": True}),
                         ("api_key_ref", "llm.key.x"), ("timeout", 9), ("stream", False),
                         ("backend", "openai"), ("profile", "gpt"), ("base_url", "https://y")):
        with pytest.raises(ValueError, match=f"'{field}' here has no effect"):
            cfg.set("llm.tier.codegen", {**POINTER, field: value})
    with pytest.raises(ValueError, match="no LLM config 'gone'"):
        cfg.set("llm.tier.codegen", {**POINTER, "config": "gone"})
    assert rows == {"llm.tier.codegen": POINTER}
    cfg.set("llm.tier.codegen", dict(POINTER))
    own = {k: v for k, v in POINTER.items() if k != "config"} | {"model": "m2"}
    cfg.set("llm.tier.codegen", own)
    assert rows["llm.tier.codegen"] == own


def test_a_row_written_back_as_it_is_passes():
    # the spelling of the record differs (slash, null), the copy is out of
    # date, the record is gone: nothing is edited, so nothing is lost
    for row in ({**POINTER, "base_url": "https://x/"}, {**POINTER, "model": "m-old"},
                {**POINTER, "config": "gone"}):
        rows = {"llm.tier.codegen": row}
        llm_kernel(rows).set("llm.tier.codegen", dict(row))
        assert rows["llm.tier.codegen"] == row
    # the same endpoint in the other spelling, over another row
    rows = {"llm.tier.codegen": None}
    llm_kernel(rows).set("llm.tier.codegen", {**POINTER, "base_url": "https://x/"})


def test_set_model_gives_a_pointing_role_its_own_endpoint():
    rows = {"llm.tier.codegen": POINTER}
    llm_kernel(rows).set_model("llm.tier.codegen", "m2")
    assert rows["llm.tier.codegen"] == {"provider": "anthropic", "model": "m2",
                                        "base_url": "https://x", "options": {"top_p": 1}}
