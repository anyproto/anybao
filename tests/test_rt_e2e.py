"""The runtime binary end-to-end, OFFLINE: `anyrt run toolcaller@v1`
as a subprocess against a stdlib fake serving BOTH backends (any server
+ anthropic, the local store included — the trace lands there, ADR-023
§1) on localhost. No project imports — the binary's CLI and
the wire are the whole contract. Skips without the binary or kernel.
"""

import json
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / "bin" / "kernel.wasm"


def rt_binary():
    for profile in ("release", "debug"):
        p = ROOT / "runtime" / "target" / profile / "anyrt"
        if p.exists():
            return p
    return None


pytestmark = pytest.mark.skipif(
    rt_binary() is None or not KERNEL.exists(),
    reason="needs runtime/target/*/anyrt (make runtime) + bin/kernel.wasm")


class FakeBackends(BaseHTTPRequestHandler):
    """One localhost server answering /llm/* as anthropic and /v1/* as
    the any server (state on the class: fresh per test via reset).
    """

    llm_replies: list = []
    llm_requests: list = []
    llm_stalls: int = 0       # streamed calls that start, then go silent
    turns: list = []
    chat_posts: list = []
    datasets: dict = {}
    local: dict = {}          # local-store collections: name -> {id: doc}
    mcp_requests: list = []   # /mcp: a scripted MCP server (ADR-032)

    @classmethod
    def reset(cls, llm_replies, stalls=0):
        cls.llm_replies = list(llm_replies)
        cls.llm_stalls = stalls
        cls.llm_requests, cls.turns, cls.chat_posts = [], [], []
        cls.mcp_requests = []
        cls.local = {}
        cls.datasets = {"agent_turns": cls.turns, "agent_chunks": [],
                        "agent_memory_items": [], "agent_roi_injections": []}

    def log_message(self, *a):
        pass

    def _reply(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # compose_system reads the space at boot: type catalog + the
        # ADR-017 store plumbing (bundles + dataset defs)
        if self.path.endswith("/v1/spaces"):
            # empty catalog -> space-name resolution passes strings
            # through (degenerate-env rule, ADR-010 §8)
            return self._reply({"spaces": []})
        path = self.path.partition("?")[0]
        if path.endswith("/collections"):   # the second catalog surface (ADR-029)
            return self._reply({"collections": []})
        if "/types/" in path and path.endswith("/datasets"):
            # defs pre-exist with matching search leaves — no PATCH;
            # the collection is the server's (ADR-027 §2): `<typeId>_<key>`
            tid = path.rsplit("/types/", 1)[1].split("/")[0]

            def ds(n, key, **rest):
                return {"id": n, "key": key, "collection": f"{tid}_{key}",
                        "module": "records", **rest}
            return self._reply({"datasets": [
                ds("d1", "agent_memory_items",
                   search={"title": "context", "text": "body", "scope": "agent"}),
                ds("d2", "agent_job_state"), ds("d5", "agent_roi_injections"),
                ds("d3", "agent_turns",
                   search={"title": "userText", "text": "searchText",
                           "scope": "history"}),
                ds("d4", "agent_chunks", search={"text": "summary", "scope": "history"})]})
        if path.endswith("/types"):
            # the brain is a LISTED store (ADR-027 §2): no heal, no PATCH
            return self._reply({"types": [
                {"id": "br", "name": "Agent Brain", "xKey": "agent_brain",
                 "iconCid": "icon:v2:{}"},
                {"id": "lg", "name": "Agent Log", "xKey": "agent_log", "hidden": True}]})
        if path.endswith("/v1/catalog"):
            return self._reply({"usecases": []})
        if self.path.endswith("/properties"):
            # builtin-group filter paths resolve against these (A19);
            # program.any_tool rides the compose's tool query
            return self._reply({"properties": [
                {"id": "name"}, {"id": "type"}, {"id": "any_tool"}]})
        if self.path.endswith("/bundles"):
            # the test chat c1 is the catalog's chat root (ADR-027 §1)
            return self._reply({"bundles": [
                {"id": "system:general-chat/v1", "rootId": "c1", "derived": True}],
                "synced": True})
        return self._reply({"error": {"code": "unknown", "message": self.path}}, 404)

    def do_PUT(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        if self.path.endswith("/v1/local/collections"):
            return self._reply({})      # ensure: idempotent, nothing to say
        return self._reply({"error": {"code": "unknown", "message": self.path}}, 404)

    def _local(self, body):
        """/v1/local/* — enough of the any local store (ADR-023 §2) for
        a run to stream its trace and land its summary.
        """
        cls = type(self)
        coll = cls.local.setdefault(body["coll"]["name"], {})
        op = self.path.rsplit("/", 1)[1]
        if op == "upsert":
            for d in body.get("docs") or []:
                coll[d["id"]] = d
            return self._reply({"ids": [d["id"] for d in body.get("docs") or []]})
        if op == "get":
            doc = coll.get(body["id"])
            if doc is None:
                return self._reply({"error": {"code": "local.doc_not_found",
                                              "message": body["id"]}}, 404)
            return self._reply({"record": doc})
        if op == "query":
            flt = body.get("filter") or {}
            rows = [d for d in coll.values()
                    if all(d.get(k) == v for k, v in flt.items()
                           if not isinstance(v, dict))]
            for key in reversed(body.get("sort") or []):
                rows.sort(key=lambda d: d.get(key.lstrip("-")) or 0,
                          reverse=key.startswith("-"))
            off = body.get("offset") or 0
            return self._reply({"records": rows[off:off + (body.get("limit") or len(rows))]})
        if op == "aggregate":
            return self._reply({"records": []})
        return self._reply({"error": {"code": "unknown", "message": self.path}}, 404)

    @staticmethod
    def _store(collection):
        # the guest addresses a store by its collection `<typeId>_<key>`;
        # the fake keeps records by key
        return collection.split("_", 1)[1] if "_" in collection else collection

    def _mcp(self, body):
        """A scripted MCP server over streamable HTTP (ADR-032 §4): a
        bearer, a session issued by `initialize` and required after,
        one tool `echo`, JSON answers except `tools/call`, which answers
        in SSE so the binary's stream fold is on the path.
        """
        cls = type(self)
        cls.mcp_requests.append({"headers": {k.lower(): v for k, v in self.headers.items()},
                                 "body": body})
        if self.headers.get("Authorization") != "Bearer mcp-e2e-token":
            return self._reply({"error": "unauthorized"}, 401)
        method = body.get("method")
        if body.get("id") is None:          # a notification: 202, no body
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        reply = {"jsonrpc": "2.0", "id": body["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                               "serverInfo": {"name": "fake-mcp", "version": "0"}}
            out = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "e2e-sess")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        if self.headers.get("Mcp-Session-Id") != "e2e-sess":
            return self._reply({"error": "no such session"}, 404)
        if method == "tools/list":
            reply["result"] = {"tools": [{"name": "echo", "description": "Echo the arguments.",
                                          "inputSchema": {"type": "object"}}]}
            return self._reply(reply)
        if method == "tools/call":
            reply["result"] = {"content": [{"type": "text", "text":
                                            "echo: " + json.dumps(body["params"]["arguments"])}],
                               "structuredContent": body["params"]["arguments"]}
            out = _sse_events(("message", reply)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        reply["error"] = {"code": -32601, "message": f"unknown method {method}"}
        return self._reply(reply)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        cls = type(self)
        if "/v1/local/" in self.path:
            return self._local(body)
        if self.path.endswith("/mcp"):
            return self._mcp(body)
        if self.path.endswith("/v1/messages"):
            assert self.headers.get("x-api-key") == "sk-test", "credential missing"
            cls.llm_requests.append(body)
            if not body.get("stream"):
                return self._reply(cls.llm_replies.pop(0))
            if cls.llm_stalls > 0:
                # the reporter's failure (BOB-149): headers + the first
                # event arrive, then nothing — the client's idle timeout
                # must end it, and the reply stays for the retry
                cls.llm_stalls -= 1
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(_sse_events(
                    ("message_start", {"type": "message_start", "message": {
                        "id": "msg_stall", "content": [], "usage": {"input_tokens": 1}}})).encode())
                self.wfile.flush()
                time.sleep(4)
                return
            body = _sse_of(cls.llm_replies.pop(0)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.endswith("/search"):
            return self._reply({"hits": [], "mode": "fts"})
        if self.path.endswith("/objects/query"):
            return self._reply({"records": []})
        if self.path.endswith("/query"):
            rows = cls.datasets.get(self._store(body.get("dataset", "")), [])
            return self._reply({"records": rows})
        if "/types/" in self.path and self.path.endswith("/parts"):
            return self._reply({"partId": "pX"}, 201)
        if self.path.endswith("/children"):
            seed = body.get("seed", "")
            oid = {"bao/brain/v1": "brain1", "bao/log/v1": "log1"}.get(
                seed, f"child-{seed}")
            return self._reply({"objectId": oid})
        if self.path.endswith("/upsert"):
            recs = [dict(r.get("fields") or {}, id=r["id"])
                    for r in body.get("records") or []]
            cls.datasets.setdefault(self._store(body["dataset"]), []).extend(recs)
            return self._reply({"created": len(recs), "updated": 0,
                                "skipped": 0, "rejections": [],
                                "pages": [{"recordIds": [r["id"] for r in recs]}]})
        if self.path.endswith("/chat/messages"):
            cls.chat_posts.append(body)
            return self._reply({"recordIds": [f"m{len(cls.chat_posts)}"]})
        if self.path.endswith("/modify"):
            rec = body["records"][0]
            cls.datasets.setdefault(self._store(body["dataset"]), []).append(
                {"id": rec["id"], **rec["ops"][0]["value"]})
            return self._reply({"versionId": "v", "changeId": "c",
                                "recordIds": [rec["id"]]})
        return self._reply({"error": {"code": "unknown", "message": self.path}}, 404)


def _sse_events(*events):
    return "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events)


def _sse_of(reply):
    """A scripted (non-streaming) Anthropic reply as the SSE the
    streamed wire carries: one text or tool_use block per event group.
    """
    u = reply.get("usage", {})
    ev = [("message_start", {"type": "message_start", "message": {
        "id": "msg_fake", "type": "message", "role": "assistant", "model": "t",
        "content": [], "stop_reason": None,
        "usage": {"input_tokens": u.get("input_tokens", 0), "output_tokens": 1}}})]
    for i, b in enumerate(reply["content"]):
        if b["type"] == "text":
            ev.append(("content_block_start", {"type": "content_block_start", "index": i,
                                               "content_block": {"type": "text", "text": ""}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                                               "delta": {"type": "text_delta", "text": b["text"]}}))
        else:
            ev.append(("content_block_start", {"type": "content_block_start", "index": i,
                                               "content_block": {"type": "tool_use", "id": b["id"],
                                                                 "name": b["name"], "input": {}}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                                               "delta": {"type": "input_json_delta",
                                                         "partial_json": json.dumps(b["input"])}}))
        ev.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    ev.append(("message_delta", {"type": "message_delta",
                                 "delta": {"stop_reason": reply["stop_reason"],
                                           "stop_sequence": None},
                                 "usage": {"output_tokens": u.get("output_tokens", 0)}}))
    ev.append(("message_stop", {"type": "message_stop"}))
    return _sse_events(*ev)


@pytest.fixture
def backends():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBackends)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def run_rt(base, spec, args, extra=(), cmd="run", tier=None, programs=None,
           config=None, secrets=""):
    """`anyrt run <spec> --args …` (or `anyrt replay <run_id>` with
    cmd="replay": `spec` is then the run id) against the fake. `tier`
    adds fields to both tier rows (e.g. a `timeout`); `config` adds
    keys to the run's config, `secrets` lines to its secrets file.
    """
    scratch = Path(tempfile.mkdtemp())
    row = {"provider": "anthropic", "model": "t", "base_url": f"{base}/llm",
           "api_key_ref": "llm.key", **(tier or {})}
    (scratch / "config.json").write_text(json.dumps({
        "any.base_url": base,
        "bao.space": "s1",          # the memory home (ADR-017 §0), lifted to runtime
        "llm.tier.codegen": dict(row),
        "llm.tier.classify": dict(row),
        **(config or {}),
    }))
    (scratch / "secrets.env").write_text("llm.key=sk-test\n" + secrets)
    head = [spec, "--args", json.dumps(args)] if cmd == "run" else [spec]
    proc = subprocess.run(
        [rt_binary(), cmd, *head, *extra,
         "--kernel", KERNEL, "--programs", programs or ROOT / "repos" / "_agent" / "programs",
         "--traces-dir", scratch / "traces",
         "--config", scratch / "config.json",
         "--secrets-file", scratch / "secrets.env"],
        capture_output=True, text=True, timeout=300)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    return proc, out, scratch


def test_full_conversation_through_the_binary(backends):
    FakeBackends.reset([
        {"content": [{"type": "tool_use", "id": "t1", "name": "run_cell",
                      "input": {"code": "x = 40 + 2\nprint(x)\nx"}}],
         "stop_reason": "tool_use",
         "usage": {"input_tokens": 10, "output_tokens": 5}},
        {"content": [{"type": "text", "text": "It is 42."}],
         "stop_reason": "end_turn",
         "usage": {"input_tokens": 20, "output_tokens": 6}},
    ])
    proc, out, scratch = run_rt(backends, "toolcaller@v1",
                                {"space": "s1", "chatId": "c1",
                                 "userText": "what is 40+2?"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["status"] == "ok"
    assert out["value"]["stop"] == "done"
    assert out["value"]["replies"] == ["It is 42."]
    # the model's cell ran in the kernel — its digest reached request 2
    results = [b for m in FakeBackends.llm_requests[1]["messages"]
               for b in m["content"] if b.get("type") == "tool_result"]
    assert any("#0 42" in str(b.get("content")) for b in results)
    # turn + done bubble persisted through the any side
    assert FakeBackends.turns[0]["userText"] == "what is 40+2?"
    assert FakeBackends.chat_posts[-1]["agent"]["done"] is True
    # the trace landed in the space's local store and speaks only syscalls
    records = FakeBackends.local["trace_records"].values()
    assert any(r.get("kind") == "header" for r in records)
    effects = {r["effect"] for r in records if r.get("kind") == "effect"}
    assert all(e.split(".")[0] in
               ("http", "mailbox", "module", "kernel", "trace", "config", "runtime",
                "time", "random", "env", "uuid4", "sleep", "batch")
               for e in effects), effects


def test_error_status_on_guest_failure(backends):
    FakeBackends.reset([])  # llm immediately fails → toolcaller errors
    proc, out, _ = run_rt(backends, "toolcaller@v1",
                          {"space": "s1", "chatId": "c1", "userText": "hi"})
    assert proc.returncode == 1
    assert out["status"] == "error"


REPLIES_42 = [
    {"content": [{"type": "tool_use", "id": "t1", "name": "run_cell",
                  "input": {"code": "x = 40 + 2\nprint(x)\nx"}}],
     "stop_reason": "tool_use",
     "usage": {"input_tokens": 10, "output_tokens": 5}},
    {"content": [{"type": "text", "text": "It is 42."}],
     "stop_reason": "end_turn",
     "usage": {"input_tokens": 20, "output_tokens": 6}},
]


def _run_records(run_id):
    return [r for r in FakeBackends.local["trace_records"].values()
            if r.get("runId") == run_id]


def test_mock_and_replay_serve_recorded_effects(backends):
    """ADR-028 §4: `--mock <run>` serves every effect from the
    recording (the model is never called again), `replay <run>` walks
    it strictly, `--mock-except` keeps a glob live.
    """
    FakeBackends.reset(REPLIES_42)
    args = {"space": "s1", "chatId": "c1", "userText": "what is 40+2?"}
    proc, out, _ = run_rt(backends, "toolcaller@v1", args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    live = out["traceRef"]
    live_calls = len(FakeBackends.llm_requests)
    assert live_calls == 2
    # the fake has no replies left: any live llm call would now fail
    FakeBackends.llm_replies = []

    proc, out, _ = run_rt(backends, "toolcaller@v1", args, extra=["--mock", live])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["value"]["replies"] == ["It is 42."]
    assert len(FakeBackends.llm_requests) == live_calls
    recs = _run_records(out["traceRef"])
    header = next(r for r in recs if r.get("kind") == "header")
    assert header["run"]["mock"] == {"from": live}
    assert header["run"]["args"] == args
    posts = [r for r in recs if r.get("kind") == "effect" and r["effect"] == "http.post"]
    assert posts
    for r in posts:
        assert r["meta"]["mocked"] is True
        assert r["meta"]["mock"]["from"] == live
        assert isinstance(r["meta"]["mock"]["seq"], int)
    # the trace's own reads are never served from the mock (§7)
    views = [r for r in recs if r.get("kind") == "effect" and r["effect"].startswith("trace.")]
    assert views and all(r["meta"]["mocked"] is False and "mock" not in r["meta"]
                         for r in views)

    proc, out, _ = run_rt(backends, live, None, cmd="replay")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["value"]["replies"] == ["It is 42."]
    assert len(FakeBackends.llm_requests) == live_calls
    header = next(r for r in _run_records(out["traceRef"]) if r.get("kind") == "header")
    assert header["run"]["replayOf"] == live
    assert header["run"]["program"] == "toolcaller@v1"

    # outside the mockable set the call is plainly live: the model IS
    # called, and nothing on those records says mock
    FakeBackends.llm_replies = list(REPLIES_42)
    proc, out, _ = run_rt(backends, "toolcaller@v1", args,
                          extra=["--mock", live, "--mock-except", "http.*"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(FakeBackends.llm_requests) == live_calls + 2
    recs = _run_records(out["traceRef"])
    assert next(r for r in recs if r.get("kind") == "header")["run"]["mock"] == {
        "from": live, "except": ["http.*"]}
    posts = [r for r in recs if r.get("kind") == "effect" and r["effect"] == "http.post"]
    assert posts and all(r["meta"]["mocked"] is False and "mock" not in r["meta"]
                         for r in posts)
    # a mockable non-http effect IS served; kernel plumbing never is (§7)
    clocks = [r for r in recs if r.get("kind") == "effect" and r["effect"] == "time.now"]
    assert clocks and all(r["meta"]["mocked"] is True for r in clocks)
    boots = [r for r in recs if r.get("kind") == "effect" and r["effect"] == "kernel.boot"]
    assert boots and all(r["meta"]["mocked"] is False and "mock" not in r["meta"]
                         for r in boots)


def test_mcp_call_through_the_binary_and_replays(backends):
    """ADR-032: `mcp@v1` against a scripted streamable-HTTP server —
    one `http.post` per JSON-RPC message, the bearer injected by the
    host and absent from the trace, an SSE answer folded into one
    record, and a strict replay that touches the server no more.
    """
    FakeBackends.reset([])
    mcp = {"mcp.server.test": {"transport": "http", "url": f"{backends}/mcp",
                               "api_key_ref": "mcp.key.test", "timeout": 20}}
    args = {"server": "test", "tool": "echo", "arguments": {"q": "hi"}}
    proc, out, _ = run_rt(backends, "mcp@v1", args, config=mcp,
                          secrets="mcp.key.test=mcp-e2e-token\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["status"] == "ok", out
    value = out["value"]
    assert value["ok"] is True
    assert value["text"] == 'echo: {"q": "hi"}'
    assert value["structuredContent"] == {"q": "hi"}
    # the wire: initialize, the initialized notification, the call —
    # every one with the host-injected bearer and the issued session
    methods = [r["body"].get("method") for r in FakeBackends.mcp_requests]
    assert methods == ["initialize", "notifications/initialized", "tools/call"]
    assert all(r["headers"]["authorization"] == "Bearer mcp-e2e-token"
               for r in FakeBackends.mcp_requests)
    assert all(r["headers"]["mcp-session-id"] == "e2e-sess"
               for r in FakeBackends.mcp_requests[1:])
    assert all(r["headers"]["accept"] == "application/json, text/event-stream"
               for r in FakeBackends.mcp_requests)
    live_calls = len(FakeBackends.mcp_requests)
    # the trace: three posts, the key in none of them, the SSE text in
    # the call's recorded body, the catalogue-shaped result on the span
    recs = _run_records(out["traceRef"])
    posts = [r for r in recs if r.get("kind") == "effect" and r["effect"] == "http.post"]
    assert [p["input"]["json"].get("method") for p in posts] == methods
    assert "mcp-e2e-token" not in json.dumps(list(recs))
    assert posts[0]["input"]["credential"]["ref"] == "mcp.key.test"
    assert posts[2]["input"]["stream"] is True
    spans = [r for r in recs if r.get("kind") == "span" and r.get("phase") == "end"
             and r.get("name") == "mcp.call"]
    assert spans and spans[0]["output"]["text"] == 'echo: {"q": "hi"}'
    # strict replay: the same value, no new request reaches the server
    proc, out2, _ = run_rt(backends, out["traceRef"], None, cmd="replay", config=mcp,
                           secrets="mcp.key.test=mcp-e2e-token\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out2["value"]["text"] == 'echo: {"q": "hi"}'
    assert len(FakeBackends.mcp_requests) == live_calls


def test_mock_spec_errors_before_the_run(backends):
    FakeBackends.reset(REPLIES_42)
    args = {"space": "s1", "chatId": "c1", "userText": "hi"}
    proc, out, _ = run_rt(backends, "toolcaller@v1", args,
                          extra=["--mock", "run_0000000000000000"])
    assert proc.returncode != 0
    assert "--mock" in proc.stderr and "run_0000000000000000" in proc.stderr
    assert not FakeBackends.llm_requests


# --- BOB-148: a transport failure on the provider call is retried ------------
#
# The failure is scripted through the native mock spec (ADR-028 §1/§4):
# an inline `http.post` record carrying the URLError a reporter's export
# recorded verbatim (BOB-147, run_e65db6ee66464ea3 seq 1253), scoped by
# `only: ["llm.*"]` to the effects under the llm.chat facade so every
# any-server call stays live, and a repeating `sleep` record so the
# backoff is served, not slept. Everything unmatched runs live against
# the fake — the retried call reaches it.

READ_STALL = ("https://api.anthropic.com/v1/messages: Network Error: Network "
              "Error: Error encountered in the status line: timed out reading response")
DNS_BLIP = ("https://api.anthropic.com/v1/messages: Dns Failed: resolve dns name "
            "'api.anthropic.com:443': failed to lookup address information: "
            "nodename nor servname provided, or not known")


def _mock_spec(scratch_dir, failures):
    spec = {"only": ["llm.*"],
            "records": [{"effect": "http.post",
                         "error": {"type": "URLError", "message": m}} for m in failures]
                       + [{"effect": "sleep", "output": {"slept": 0}, "repeat": True}],
            "unmatched": "live"}
    path = Path(scratch_dir) / "mock.json"
    path.write_text(json.dumps(spec))
    return str(path)


def _llm_posts(run_id):
    return sorted((r for r in _run_records(run_id)
                   if r.get("effect") == "http.post"
                   and r["input"]["url"].endswith("/v1/messages")),
                  key=lambda r: r["seq"])


def test_one_transport_failure_is_retried_through_the_binary(backends):
    FakeBackends.reset(REPLIES_42)
    spec = _mock_spec(tempfile.mkdtemp(), [READ_STALL])
    proc, out, _ = run_rt(backends, "toolcaller@v1",
                          {"space": "s1", "chatId": "c1", "userText": "what is 40+2?"},
                          extra=["--mock", spec])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["status"] == "ok"
    assert out["value"]["replies"] == ["It is 42."]
    # both scripted replies were consumed live — the retry reached the fake
    assert len(FakeBackends.llm_requests) == 2
    posts = _llm_posts(out["traceRef"])
    run_id = out["traceRef"]
    # attempt 1: the served failure; attempts 2 and 3 (second turn): live
    assert [p.get("error", {}).get("type") if p.get("error") else None
            for p in posts] == ["URLError", None, None]
    assert posts[0]["meta"]["mocked"] is True and READ_STALL in posts[0]["error"]["message"]
    assert all(p["meta"]["mocked"] is False for p in posts[1:])
    # the backoff crossed the boundary as a sleep effect and was served
    sleeps = [r for r in _run_records(run_id) if r.get("effect") == "sleep"]
    assert len(sleeps) == 1 and sleeps[0]["meta"]["mocked"] is True
    assert sleeps[0]["input"]["seconds"] == 1


def test_persistent_transport_failure_still_ends_the_run(backends):
    FakeBackends.reset(REPLIES_42)
    spec = _mock_spec(tempfile.mkdtemp(), [DNS_BLIP] * 3)
    proc, out, _ = run_rt(backends, "toolcaller@v1",
                          {"space": "s1", "chatId": "c1", "userText": "hi"},
                          extra=["--mock", spec])
    assert proc.returncode == 1
    assert out["status"] == "error"
    assert "nodename nor servname" in json.dumps(out)
    # three attempts, all served failures, then the typed error — and
    # the fourth record was never asked for (the fake saw nothing)
    assert FakeBackends.llm_requests == []
    run_id = out["traceRef"]
    posts = _llm_posts(run_id)
    assert len(posts) == 3 and all(p["error"]["type"] == "URLError" for p in posts)
    sleeps = [r["input"]["seconds"] for r in _run_records(run_id) if r.get("effect") == "sleep"]
    assert sleeps == [1, 4]


# --- BOB-149: the provider call streams; a stalled stream is retried ---------


def test_streamed_conversation_through_the_binary(backends):
    FakeBackends.reset(REPLIES_42)
    proc, out, _ = run_rt(backends, "toolcaller@v1",
                          {"space": "s1", "chatId": "c1", "userText": "what is 40+2?"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["value"]["replies"] == ["It is 42."]
    # every provider call asked for a stream and recorded the SSE text
    assert all(r.get("stream") is True for r in FakeBackends.llm_requests)
    posts = _llm_posts(out["traceRef"])
    assert len(posts) == 2
    assert all(p["input"]["stream"] is True and p["input"]["timeout"] == {"idle": 60, "total": 900}
               for p in posts)
    assert all(p["output"]["body"].startswith("event: message_start") for p in posts)
    # the cell's digest reached the second request, as before
    results = [b for m in FakeBackends.llm_requests[1]["messages"]
               for b in m["content"] if b.get("type") == "tool_result"]
    assert any("#0 42" in str(b.get("content")) for b in results)


def test_stalled_stream_is_retried_through_the_binary(backends):
    FakeBackends.reset(REPLIES_42, stalls=1)
    proc, out, _ = run_rt(backends, "toolcaller@v1",
                          {"space": "s1", "chatId": "c1", "userText": "what is 40+2?"},
                          tier={"timeout": {"idle": 1, "total": 30}})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["value"]["replies"] == ["It is 42."]
    # the stalled attempt, its retry, and the second turn all reached the fake
    assert len(FakeBackends.llm_requests) == 3
    posts = _llm_posts(out["traceRef"])
    assert [p.get("error", {}).get("type") if p.get("error") else None
            for p in posts] == ["URLError", None, None]
    assert "idle" in posts[0]["error"]["message"]
    # the stall cost the idle timeout, not the whole-request cap
    assert posts[0]["meta"]["durMs"] < 3000


def test_kernel_image_has_every_preimported_codec(backends):
    # ADR-002 §4 / ADR-031 §7: a lazily-loaded codec exists only if
    # app.py imports it literally — host-side tests always have them, so
    # only the wasm image can show one missing (pypdf's CMap path needs
    # utf-16-be; a one-page PDF failed on it before the pre-imports)
    import re

    FakeBackends.reset([])
    app_py = (ROOT / "runtime" / "guest" / "app.py").read_text()
    codecs = re.findall(r"^import encodings\.(\w+)", app_py, re.M)
    assert "utf_16_be" in codecs and "gbk" in codecs
    programs = Path(tempfile.mkdtemp())
    (programs / "codecs@v1.py").write_text(
        "def main(args):\n"
        "    missing = []\n"
        "    for c in args['codecs']:\n"
        "        try:\n"
        "            'x'.encode(c)\n"
        "        except LookupError:\n"
        "            missing.append(c)\n"
        "    return missing\n")
    proc, out, _ = run_rt(backends, "codecs@v1", {"codecs": codecs}, programs=programs)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["value"] == [], f"codecs missing from the kernel image: {out['value']}"


def test_pdf_converts_in_the_wasm_kernel(backends):
    # ADR-031 §7: pypdf runs in the wasm image, non-ASCII text strings
    # included (the form value is UTF-16BE with a byte-order mark).
    import base64
    import shutil

    from pdfgen import body_lines, pdf
    FakeBackends.reset([])
    programs = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "repos" / "_agent" / "programs" / "toMarkdown@v1",
                    programs / "toMarkdown@v1")
    (programs / "pdfcheck@v1.py").write_text(
        "import base64\n"
        "def main(args):\n"
        "    return use('toMarkdown@v1').pdf(base64.b64decode(args['pdf']))\n")
    doc = pdf([[("Report", 20, False, 720)]
               + body_lines(["Body text converted inside the kernel."], top=680)],
              fields={"city": "Zürich – Привет",
                      "sig": ("/Sig", "<< /Type /Sig /Contents <ABCD> >>")})
    proc, out, _ = run_rt(backends, "pdfcheck@v1",
                          {"pdf": base64.b64encode(doc).decode()}, programs=programs)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["status"] == "ok", out
    assert out["value"]["markdown"] == ("# Report\n\nBody text converted inside the kernel."
                                        "\n\n## Fields\n\n- city: Zürich – Привет"
                                        "\n- sig: signed (signature not verified)")


def test_html_and_selectors_run_in_the_wasm_kernel(backends):
    # ADR-012 §6 / ADR-031: bs4 imports soupsieve inside a try, so a
    # soupsieve dependency missing from the wasm image (threading, copyreg
    # in 4.x) would only show as select() failing — host tests can't see it
    import shutil

    FakeBackends.reset([])
    programs = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "repos" / "_agent" / "programs" / "toMarkdown@v1",
                    programs / "toMarkdown@v1")
    (programs / "htmlcheck@v1.py").write_text(
        "import bs4\n"
        "def main(args):\n"
        "    soup = bs4.BeautifulSoup(args['html'], 'html.parser')\n"
        "    return {'md': use('toMarkdown@v1').html(args['html'])['markdown'],\n"
        "            'links': [a['href'] for a in soup.select('div > a[href]')],\n"
        "            'has': len(soup.select('div:has(> a)'))}\n")
    page = ('<div><a href="https://ex.com/a">A</a></div>'
            '<template><div><a href="https://ex.com/t">T</a></div></template>'
            '<h2>Title</h2><p>body</p>')
    proc, out, _ = run_rt(backends, "htmlcheck@v1", {"html": page}, programs=programs)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["status"] == "ok", out
    md = out["value"]["md"]
    assert md.startswith("[A](https://ex.com/a)") and md.endswith("## Title\n\nbody")
    # soupsieve >= 4: <template> content is not part of the document
    assert out["value"]["links"] == ["https://ex.com/a"]
    assert out["value"]["has"] == 1
