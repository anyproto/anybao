"""llm@v1 on OpenAI's Responses wire (ADR-005 §1.9): the items sent,
the items sent BACK, stops, failures, the stream and the cost.
"""

import json

import pytest
from kernelenv import use_prices
from test_llm_module import LLM, MSGS, FakeHost, T, load

ROW = {"provider": "openai-responses", "model": "gpt-6-sol",
       "base_url": "https://api.openai.com/v1", "api_key_ref": "llm.key.openai"}
TOOL = {"name": "run_cell", "description": "d", "input_schema": {"type": "object"}}
TRAITS = T(pdf_input="file", reasoning="roundtrip")

REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "ENC"}
MESSAGE = {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
           "phase": "commentary",
           "content": [{"type": "output_text", "text": "Let me compute.", "annotations": []}]}
CALL = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "run_cell",
        "arguments": '{"code":"1+1"}', "status": "completed"}
USAGE = {"input_tokens": 1000, "output_tokens": 200,
         "input_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 300},
         "output_tokens_details": {"reasoning_tokens": 150}}


def response(*output, status="completed", **over):
    return {"id": "resp_1", "object": "response", "status": status, "output": list(output),
            "usage": USAGE, "service_tier": "default", **over}


def sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def build(msgs, system="", tools=(), traits=TRAITS):
    return LLM["OpenAIResponsesAdapter"]().build_request(msgs, system, list(tools), "m", traits)


def parse(raw):
    return LLM["OpenAIResponsesAdapter"]().parse_response(raw)


def chat(body, row=ROW, tier="codegen", **kw):
    host = FakeHost(row, body=body)
    return load(host)["chat"](MSGS, tier=tier, **kw), host


def test_the_request():
    reply, host = chat(sse({"type": "response.completed", "response": response(MESSAGE)}),
                       system=["RULES", "TAIL"], tools=[TOOL])
    [post] = host.posts
    assert post["url"] == "https://api.openai.com/v1/responses"
    assert post["credential"]["about"]["label"] == "OpenAI API key"
    assert post["json"] == {
        "model": "gpt-6-sol", "store": False, "max_output_tokens": 32000,
        "stream": True, "stream_options": {"include_obfuscation": False},
        "input": [{"type": "message", "role": "developer", "content": "RULES\n\nTAIL"},
                  {"type": "message", "role": "user",
                   "content": [{"type": "input_text", "text": "hi"}]}],
        "tools": [{"type": "function", "name": "run_cell", "description": "d",
                   "parameters": {"type": "object"}, "strict": False}]}
    assert reply["stop"] == "done"


def test_output_items_go_back_as_they_came():
    raw = response(REASONING, MESSAGE, CALL)
    reply = parse(raw)
    assert reply["stop"] == "tool"
    assert [p["type"] for p in reply["parts"]] == ["thinking", "text", "tool_call"]
    assert reply["parts"][2]["id"] == "call_1" and reply["parts"][2]["args"] == {"code": "1+1"}
    # `in` is the uncached prompt; `out` includes the reasoning
    assert reply["usage"] == {"in": 100, "out": 200, "cacheRead": 600, "cacheWrite": 300}
    msgs = [{"role": "assistant", "parts": reply["parts"]},
            {"role": "user", "parts": [
                {"type": "tool_result", "call_id": "call_1", "content": "2", "is_error": False},
                {"type": "text", "text": "wrap up"}]}]
    assert build(msgs)["input"] == [
        *raw["output"],
        {"type": "function_call_output", "call_id": "call_1", "output": "2"},
        {"type": "message", "role": "user", "content": [{"type": "input_text",
                                                         "text": "wrap up"}]}]


def test_a_part_that_changed_is_a_new_item():
    parts = parse(response(REASONING, MESSAGE, CALL))["parts"]
    parts[1]["text"] = "other"
    parts[2]["args"] = {"code": "2+2"}
    assert build([{"role": "assistant", "parts": parts}])["input"] == [
        REASONING,
        {"type": "message", "role": "assistant", "content": "other"},
        {"type": "function_call", "call_id": "call_1", "name": "run_cell",
         "arguments": '{"code": "2+2"}'}]


def test_links_the_wall_rewrote_still_send_the_raw_item():
    # ADR-035 §5: the model wrote a handle, the loop holds the link, and
    # the next call shows the model its handle again
    space = "bafy" + "a" * 55 + ".2lhdbvetdrq52"
    link = f"any://o/{space}/bafyrei{'b' * 52}"
    seen = {}

    class Host(FakeHost):
        def __call__(self, name, payload):
            if name == "http.post":
                sent = payload["json"]["input"]
                handle = sent[0]["content"][0]["text"]
                if "raw" not in seen:
                    seen["raw"] = {**MESSAGE, "content": [
                        {"type": "output_text", "text": f"see {handle}"}]}
                self.body = json.dumps(response(seen["raw"]))
            return super().__call__(name, payload)
    host = Host(ROW)
    llm = load(host)
    msgs = [{"role": "user", "parts": [{"type": "text", "text": link}]}]
    reply = llm["chat"](msgs)
    assert reply["parts"][0]["text"] == f"see {link}"
    llm["chat"]([*msgs, {"role": "assistant", "parts": reply["parts"]}, *MSGS])
    assert "ref:object/" in json.dumps(seen["raw"])
    assert host.posts[1]["json"]["input"][1] == seen["raw"]


def test_a_wire_sends_only_its_own_state():
    ours = {"role": "assistant", "parts": parse(response(REASONING, MESSAGE, CALL))["parts"]}
    for adapter in ("AnthropicAdapter", "OpenAICompatAdapter"):
        req = LLM[adapter]().build_request([ours], "", [], "m", TRAITS)
        wire = json.dumps(req)
        assert "ENC" not in wire and "phase" not in wire and "fc_1" not in wire, adapter
    claude = {"type": "thinking", "thinking": "hmm", "signature": "SIG"}
    theirs = {"role": "assistant", "parts": [
        {"type": "thinking", "text": "hmm", "provider_state": claude},
        {"type": "tool_call", "id": "toolu_1", "name": "run_cell", "args": {},
         "provider_state": {"extra_content": {"google": {"thought_signature": "s"}}}}]}
    assert build([theirs])["input"] == [
        {"type": "function_call", "call_id": "toolu_1", "name": "run_cell", "arguments": "{}"}]


def test_files():
    parts = [{"type": "text", "text": "what is it?"},
             {"type": "file", "media_type": "image/png", "data": "aGk="},
             {"type": "file", "media_type": "application/pdf", "data": "aGk=", "name": "a.pdf"},
             {"type": "file", "media_type": "text/plain", "data": "aGk=", "name": "a.txt"}]
    [msg] = build([{"role": "user", "parts": parts}])["input"]
    doc, text, image, pdf = msg["content"]
    assert doc["type"] == "input_text" and "hi" in doc["text"]
    assert text == {"type": "input_text", "text": "what is it?"}
    assert image == {"type": "input_image", "image_url": "data:image/png;base64,aGk="}
    assert pdf == {"type": "input_file", "filename": "a.pdf",
                   "file_data": "data:application/pdf;base64,aGk="}
    with pytest.raises(LLM["UnsupportedMedia"]):
        build([{"role": "user", "parts": [parts[2]]}], traits=T(pdf_input="none"))
    with pytest.raises(LLM["UnsupportedMedia"]):
        build([{"role": "user", "parts": [{**parts[1], "media_type": "audio/mpeg"}]}])


def test_the_output_cap_is_a_length_stop_whatever_was_written():
    cut = {**CALL, "arguments": '{"code": "1+', "status": "incomplete"}
    raw = response(REASONING, cut, status="incomplete",
                   incomplete_details={"reason": "max_output_tokens"})
    reply, _ = chat(raw)
    assert reply["stop"] == "length"
    call = reply["parts"][1]
    assert call["args"] == {} and "unparseable" in call["error"]
    # the cut call goes back as one the API can read
    assert build([{"role": "assistant", "parts": reply["parts"]}])["input"] == [
        REASONING,
        {"type": "function_call", "call_id": "call_1", "name": "run_cell", "arguments": "{}"}]


def test_a_refusal_is_text():
    refusal = {**MESSAGE, "content": [{"type": "refusal", "refusal": "I can't."}]}
    reply, _ = chat(response(refusal))
    assert reply["stop"] == "done" and reply["parts"][0]["text"] == "I can't."


def failed(code):
    return {"type": "response.failed", "response": response(
        status="failed", error={"code": code, "message": "m"})}


@pytest.mark.parametrize("body, status, attempts", [
    (sse(failed("server_error")), 500, 3),
    (sse(failed("rate_limit_exceeded")), 429, 3),
    (sse(failed("invalid_prompt")), 400, 1),
    (json.dumps(failed("server_error")["response"]), 500, 3),      # `stream: false`
    (sse({"type": "error", "code": "server_error", "message": "m"}), 500, 3),
    (sse({"type": "error", "code": "invalid_prompt", "message": "m"}), 400, 1),
    (sse({"type": "error", "code": None, "message": "m"}), 500, 3),
    (json.dumps(response(status="incomplete",
                         incomplete_details={"reason": "content_filter"})), 400, 1),
    # cut before a terminal event
    (sse({"type": "response.output_text.delta", "delta": "x"}), 502, 3),
])
def test_failures(body, status, attempts):
    host = FakeHost(ROW, body=body)
    llm = load(host)
    with pytest.raises(llm["LlmError"]) as e:
        llm["chat"](MSGS)
    assert e.value.status == status and len(host.posts) == attempts


def test_the_stream_is_read_from_its_terminal_event():
    body = sse({"type": "response.created", "response": response(status="in_progress")},
               {"type": "response.output_text.delta", "delta": "Let me"},
               {"type": "response.output_item.done", "item": MESSAGE},
               {"type": "response.completed", "response": response(MESSAGE)})
    streamed, _ = chat(body)
    plain, host = chat(response(MESSAGE), row={**ROW, "stream": False})
    assert streamed == plain
    assert "stream_options" not in host.posts[0]["json"]


def test_thinking_and_tool_choice():
    def sent(tier="codegen", traits=None, **kw):
        row = {**ROW, "traits": traits} if traits else ROW
        return chat(response(MESSAGE), row=row, tier=tier, **kw)[1].posts[0]["json"]
    assert "reasoning" not in sent()
    assert sent(traits={"thinking": "on"})["reasoning"] == {"effort": "high"}
    assert sent(tier="classify")["reasoning"] == {"effort": "none"}
    last = sent(tools=[TOOL], tool_choice="none")
    assert last["tool_choice"] == "none" and last["tools"]


def test_off_steps_down_to_low_then_to_nothing_with_room_to_reason():
    class Refuses(FakeHost):
        def __call__(self, name, payload):
            if name != "http.post":
                return super().__call__(name, payload)
            self.posts.append(payload)
            if "reasoning" in payload["json"]:
                return {"status": 400, "headers": {}, "body": json.dumps(
                    {"error": {"param": "reasoning.effort", "message": "unsupported value"}})}
            return {"status": 200, "headers": {}, "body": json.dumps(response(MESSAGE))}
    host = Refuses(ROW)
    load(host)["chat"](MSGS, tier="classify", max_tokens=100)
    assert [(p["json"].get("reasoning"), p["json"]["max_output_tokens"]) for p in host.posts] == [
        ({"effort": "none"}, 100), ({"effort": "low"}, 2048), (None, 2048)]


def test_it_is_billed_as_openai():
    row = use_prices("prices@v1").price_of("openai", "gpt-6-sol")
    want = (100 * row["in"] + 200 * row["out"] + 600 * row["cacheRead"]
            + 300 * row["cacheWrite"]) / 1e6
    cost = chat(response(MESSAGE))[0]["usage"]["cost"]
    assert cost["source"] == "estimate" and cost["usd"] == pytest.approx(want)
    assert chat(response(MESSAGE, service_tier="priority"))[0]["usage"]["cost"]["usd"] is None
    elsewhere = {**ROW, "base_url": "https://gateway.example/v1"}
    assert chat(response(MESSAGE), row=elsewhere)[0]["usage"]["cost"]["usd"] is None


@pytest.mark.parametrize("row", [
    {**ROW, "backend": "openai"},
    {**ROW, "provider": "openai-compat", "backend": "openai-responses"},
    {**ROW, "traits": {"web_search": True}},
])
def test_a_row_that_mixes_wires_is_a_config_error(row):
    llm = load(FakeHost(row))
    with pytest.raises(llm["ConfigError"]):
        llm["chat"](MSGS)


def test_profile():
    p = load(FakeHost(ROW))["profile"]()
    assert (p["profile"], p["backend"]) == ("gpt-6", "openai-responses")
    assert p["traits"]["context_window"] == 272000 and p["traits"]["pdf_input"] == "file"
