# ADR-020
"""Model calls in the neutral message shape — the loop's own surface.

Use for one-off structured judgments (classification, extraction,
scoring) inside a cell — a sub-call, not a way to talk to the user.
`chat(messages, system=…, tier="classify")` → `{parts, stop:
done|tool|length, usage}`; Part is `{type: text|tool_call|file|…, …}`.
`read(file, prompt)` asks about one `any` file (image / pdf / text).
`judge(state, questions)`: yes/no / choice / score → probabilities,
the cheap way to classify or gate. Models: `config=` takes a role, a
saved id (`configs()` lists them) or a dict; `derive(ref, model=…)`
makes a dict, `save_config` names it, `use_config(id)` makes it the
chat model.
"""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# ADR-005 §1: three pure tables — adapter (wire family), backend (where
# the model is served), profile (which model, as TRAITS) — and the
# single http.post syscall as the effect boundary. The api key never
# enters the guest — the request names a `credential` (config ref +
# header), the HOST injects the header.

import base64
import json
import re

try:
    _price_of = use("prices@v1").price_of  # noqa: F821 - guest global; ADR-006 §8.2
except Exception:  # noqa: BLE001 - no table: every estimate is unknown, no call fails
    def _price_of(_backend, _model):
        return None


class UnsupportedMedia(Exception):
    """A File part this provider's wire cannot carry (ADR-020 §3) —
    raised while building the request, before any http call.
    """

    def __init__(self, media_type, provider, supported=None):
        self.media_type = media_type
        self.provider = provider
        supported = ", ".join(supported or _MEDIA.get(provider, ())) or "none"
        super().__init__(f"{provider} cannot read {media_type!r} files; supported: {supported}")


class FileTooLarge(Exception):
    """A text file past what the openai wire inlines (ADR-020 §3) —
    raised before its bytes are read, before any http call.
    """

    def __init__(self, name, size):
        self.size = size
        super().__init__(f"{name or 'the file'} is {size} bytes; at most {_MAX_INLINE_TEXT} "
                         "bytes of text ride inline — read a part of it instead")


# provider -> media classes carried natively (ADR-020 §3)
_MEDIA = {"anthropic": ("image/*", "application/pdf", "text/*"),
          "openai-compat": ("image/*", "text/*")}


def _wire_data(data, mime, data_uri=False):
    """A File part's `data` on the wire (ADR-026 §3/§5): a base64 str
    goes as-is; a Blob / ref goes as the ref the host expands — bare
    base64 inside JSON, or the `data:<mime>;base64,…` form for the
    OpenAI `image_url` / `file_data` fields.
    """
    if isinstance(data, Blob):  # noqa: F821 - guest global
        data = data.ref()
    if isinstance(data, dict) and "__blob" in data:
        return {**data, "encoding": "data-uri"} if data_uri else data
    return f"data:{mime};base64,{data}" if data_uri else data


# the openai wire inlines a text file whole: 1 MiB is past every
# context window it could reach, and the any-ui proxy's input cap
_MAX_INLINE_TEXT = 1 << 20


def _size_of(data):
    """A File part's payload size in bytes, without reading it."""
    if isinstance(data, Blob):  # noqa: F821 - guest global
        return data.size
    if isinstance(data, dict) and "__blob" in data:
        return int(data["bytes"])
    return len(data) * 3 // 4


def _document(name, text):
    """A text file as one framed text part (ADR-020 §3): the title
    attribute escaped, a closing tag inside the body broken — the file
    cannot end its own frame and pass as the prompt.
    """
    title = ""
    if name:
        attr = name.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
        title = f' title="{attr}"'
    body = re.sub(r"(?i)</document", lambda m: "<\\/" + m.group(0)[2:], text)
    return f"<document{title}>\n{body}\n</document>"


def _text_of(data):
    """A text File part's payload as str: base64 decoded, or a Blob /
    ref read through the host.
    """
    if isinstance(data, Blob) or (isinstance(data, dict) and "__blob" in data):  # noqa: F821
        return blob.of(data).text()  # noqa: F821 - guest global
    return base64.b64decode(data).decode("utf-8", "replace")


def _media_class(media_type):
    mt = (media_type or "").split(";", 1)[0].strip().lower()
    if mt.startswith("image/"):
        return "image"
    if mt == "application/pdf":
        return "pdf"
    if mt.startswith("text/") or mt in ("application/json", "application/xml"):
        return "text"
    return None


class LlmError(Exception):
    """Provider answered with an error status; carries the status and a
    body excerpt (never the request — that may quote the conversation).
    `hint` names the fix when the body is a known configuration
    mistake rather than a transient failure (ADR-005 §1.6).
    """

    def __init__(self, status, body):
        self.status = status
        self.body = body
        self.hint = _error_hint(status, body)
        msg = f"llm provider returned {status}: {body}"
        if self.hint:
            msg += f" — {self.hint}"
        super().__init__(msg)


class IncompleteReply(LlmError):
    """A 200 whose body is not a whole answer: a stream that ended
    without its terminator (`message_stop` / `[DONE]` or a
    `finish_reason`), an empty body, a non-JSON answer to a plain
    request. Carries 502 so the caller's transient-status path retries
    it (ADR-005 §1.6) — the old wire raised on `json.loads` of a
    truncated body; a stream cut mid-sentence must never be "done".
    """

    def __init__(self, detail):
        super().__init__(502, detail)
        self.args = (f"llm reply incomplete: {detail}",)


_ANTHROPIC_KEY_NOTE = (
    "Create the key scoped to a single workspace: Console → Settings → API keys "
    "→ Create key → choose a workspace. A key linked to your account with no "
    "workspace is rejected — the API then wants a workspace id on every request, "
    "which bao does not send.")


def _error_hint(status, body):
    """A known provider error → what to change. Anthropic's 400
    `anthropic-workspace-id is required …` is a key-type problem, not
    a billing one: a personal / service-account key created without a
    single workspace needs a workspace id per request; bao asks for a
    workspace-scoped key instead (the host also raises the credential
    card for it, ADR-021 §2).
    """
    if status == 400 and "anthropic-workspace-id" in body:
        return ("this is not a credit/billing error — the Anthropic key is not "
                "scoped to a workspace. " + _ANTHROPIC_KEY_NOTE +
                " Then enter the new key in the credential card (or Help → Import "
                "connector keys). Details: " + _ANTHROPIC_KEY_HELP)
    # Anthropic bills API use from prepaid credits, apart from any
    # Claude subscription; an empty balance is a 400 too. The key is
    # fine — no credential card, just the fix.
    if status == 400 and "credit balance is too low" in body:
        return ("the Anthropic account behind this key has no API credits — the key "
                "itself is fine. Add credits at Console → Plans & Billing "
                "(https://console.anthropic.com/settings/billing); a Claude "
                "subscription (Pro/Max) does not cover API use")
    return None


# --- Traits (ADR-005 §1.3): the closed vocabulary ---------------------------
# A profile declares intent in these terms; the backend spells the wire
# form, the loop budgets from the loop-facing ones. Unknown keys or
# values are a ConfigError at resolve time — never decorative.

TRAITS = {
    "system_role": ("native", "first_user"),
    "tool_mode": ("native", "fenced", "xml"),
    "reasoning": ("none", "advisory", "roundtrip"),
    "thinking": ("default", "on", "off"),
    "cache": ("auto", "markers", "none"),
    "context_window": int,
    "max_output": int,
    "sampling": dict,
    "prompt_style": ("full", "compact"),
    "instructions_at": ("system", "last_user"),
    "malformed_retries": int,
    "vision": bool,
    "signed_tool_calls": bool,
    "pdf_input": ("none", "file", "image_url"),
    "web_search": bool,
}

GENERIC_TRAITS = {
    "system_role": "native", "tool_mode": "native", "reasoning": "advisory",
    "thinking": "default", "cache": "auto", "context_window": 128000,
    "max_output": 8192, "sampling": {}, "prompt_style": "full",
    "instructions_at": "system", "malformed_retries": 2, "vision": True,
    "signed_tool_calls": False, "pdf_input": "none", "web_search": False,
}

# What a tier is FOR sets a default too (ADR-005 §1.3): `classify` is the
# one-off judgment — a short answer, no reasoning pass. Applied over the
# profile, under the tier row's own `traits`.
TIER_TRAITS = {
    "classify": {"thinking": "off"},
}

# --- Profiles (ADR-005 §1.7): one entry per model family ---------------------
# `match` is tried against the tier's `model` (first hit, in order)
# when the tier names no `profile`; `traits` are deviations from
# GENERIC_TRAITS. Supported = a golden parity trace in the tree
# (docs/llm-models.md lists the verified entries).

PROFILES = {
    "claude": {"match": r"claude", "traits": {
        "reasoning": "roundtrip", "cache": "markers",
        "context_window": 200000, "max_output": 32768}},
    # `context_window`: a longer prompt costs twice as much (the models
    # take 922000; a row can raise it). No `sampling`: they refuse it
    # while they reason
    "gpt-6": {"match": r"(^|/)gpt-6", "traits": {
        "reasoning": "roundtrip", "context_window": 272000, "max_output": 32000}},
    # the family after a provider namespace too (`openai/gpt-5-mini`,
    # the any-ui proxy's `codex/gpt-5.5`)
    "gpt": {"match": r"(^|/)(gpt-|o[1-9]|chatgpt)", "traits": {
        "context_window": 128000, "max_output": 16384}},
    "gemini": {"match": r"gemini", "traits": {
        "context_window": 1000000, "max_output": 65536,
        "signed_tool_calls": True}},
    # order matters: a family's newest generation lists before the family
    "deepseek-v4": {"match": r"deepseek-v4(?!-flash-vision)", "traits": {
        "reasoning": "roundtrip", "context_window": 1048576, "max_output": 65536,
        "vision": False}},
    "deepseek-r1": {"match": r"deepseek-(r1|reasoner)", "traits": {
        "system_role": "first_user", "instructions_at": "last_user",
        "reasoning": "roundtrip", "sampling": {"temperature": 0.6},
        "context_window": 64000}},
    "deepseek": {"match": r"deepseek", "traits": {
        "sampling": {"temperature": 0.0}, "context_window": 128000}},
    "qwen3": {"match": r"qwen3", "traits": {
        "context_window": 32768}},
    "llama": {"match": r"llama", "traits": {
        "prompt_style": "compact", "context_window": 128000}},
    "gemma": {"match": r"gemma", "traits": {
        "system_role": "first_user", "tool_mode": "fenced",
        "prompt_style": "compact", "context_window": 128000}},
    "mistral": {"match": r"mistral|mixtral|devstral|magistral", "traits": {
        "context_window": 128000}},
    "kimi-k3": {"match": r"kimi-k3", "traits": {
        "reasoning": "roundtrip", "context_window": 1048576, "max_output": 65536}},
    "kimi": {"match": r"kimi|moonshot", "traits": {
        "reasoning": "roundtrip", "context_window": 262144, "max_output": 32768}},
    # the 5.x flash line (and its glm-flash-latest alias) takes images;
    # the rest of glm-5 is text-only, glm-5v-* falls to `glm` (BOB-168)
    "glm-5-flash": {"match": r"glm-(5\.\d+-flash|flash-latest)", "traits": {
        "reasoning": "roundtrip", "context_window": 1310720, "max_output": 65536}},
    "glm-5": {"match": r"glm-5(?!v)", "traits": {
        "reasoning": "roundtrip", "context_window": 1310720, "max_output": 65536,
        "vision": False}},
    "glm": {"match": r"glm", "traits": {"context_window": 128000}},
    "mercury": {"match": r"mercury", "traits": {"vision": False}},  # inception: text-only
    # explicit-only profiles (no match): the tool-carriage fallbacks
    "fenced": {"match": None, "traits": {"tool_mode": "fenced"}},
    "xml": {"match": None, "traits": {"tool_mode": "xml"}},
    "generic": {"match": None, "traits": {}},
}


class ConfigError(Exception):
    """A tier names an unknown profile/backend, or a profile declares a
    trait outside the closed vocabulary.
    """


def _check_traits(traits, where):
    for k, v in traits.items():
        allowed = TRAITS.get(k)
        if allowed is None:
            raise ConfigError(f"{where}: unknown trait {k!r}")
        if isinstance(allowed, tuple):
            if v not in allowed:
                raise ConfigError(f"{where}: {k}={v!r} not in {allowed}")
        elif allowed is bool:
            if not isinstance(v, bool):
                raise ConfigError(f"{where}: {k} must be bool")
        elif not isinstance(v, allowed) or isinstance(v, bool):
            raise ConfigError(f"{where}: {k} must be {allowed.__name__}")


def _profile_name(prov):
    name = prov.get("profile")
    if name:
        if name not in PROFILES:
            raise ConfigError(f"unknown profile {name!r}")
        return name
    model = (prov.get("model") or "").lower()
    for name, entry in PROFILES.items():
        if entry["match"] and re.search(entry["match"], model):
            return name
    return "generic"


def _resolve_traits(prov, tier_name=None):
    """GENERIC_TRAITS, then the profile's deviations, then the tier's
    own default (`TIER_TRAITS`), then the tier row's `traits` — what
    this endpoint can do (`web_search`, `vision`) is the tier's to say,
    wherever the model family is.
    """
    name = _profile_name(prov)
    traits = dict(GENERIC_TRAITS)
    traits.update(PROFILES[name]["traits"])
    traits.update(TIER_TRAITS.get(tier_name, {}))
    _check_traits(traits, f"profile {name!r}")
    tier = prov.get("traits")
    if tier is not None:
        if not isinstance(tier, dict):
            raise ConfigError("tier traits must be an object")
        # the store returns numbers as floats: 64000.0 is the int it was
        tier = {k: int(v) if isinstance(v, float) and v.is_integer() else v
                for k, v in tier.items()}
        _check_traits(tier, "tier traits")
        traits.update(tier)
    return name, traits


# --- Provider adapters (ADR-005 §1.4): neutral <-> wire family ---------------

def _sse_events(text):
    """SSE text → `[(event, data)]`: `data:` lines of one event joined
    with newlines, a blank line ends the event; `id:`/`retry:` and `:`
    comments are dropped. The host records a streamed response as this
    text in one `http.post` body (ADR-002 §1, BOB-149). Lines end at
    `\\n` (a trailing `\\r` dropped) — never `splitlines()`, which also
    breaks on U+2028/U+2029/U+0085, legal raw inside a JSON string.
    """
    events, name, data = [], None, []
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if line == "":
            if data:
                events.append((name, "\n".join(data)))
            name, data = None, []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
    if data:
        events.append((name, "\n".join(data)))
    return events


# an Anthropic `error` event mid-stream, as the status the non-streaming
# wire would have answered with (so the caller's error handling is one)
# the `chat.completions` delta fields that arrive as text pieces and
# concatenate in the fold; every other scalar delta is first-wins
_STREAM_TEXT_FIELDS = ("content", "reasoning_content", "reasoning", "refusal")
# an OpenAI-style `error` chunk names its kind in `code` (a string or
# the HTTP status) and/or `type`: a known permanent kind is its 4xx (not
# retried), a known transient one 429/5xx, anything else 500 (retried)
_OPENAI_ERROR_STATUS = {
    "rate_limit_error": 429, "rate_limit_exceeded": 429, "insufficient_quota": 402,
    "authentication_error": 401, "invalid_api_key": 401, "permission_error": 403,
    "not_found_error": 404, "model_not_found": 404,
    "invalid_request_error": 400, "context_length_exceeded": 400,
    "server_error": 500, "overloaded_error": 529,
}


def _openai_error_status(err):
    if not isinstance(err, dict):
        return 500
    code = err.get("code")
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    if isinstance(code, int) and code >= 400:
        return code
    for key in (code, err.get("type")):
        if isinstance(key, str) and key.lower() in _OPENAI_ERROR_STATUS:
            return _OPENAI_ERROR_STATUS[key.lower()]
    return 500


_STREAM_ERROR_STATUS = {"overloaded_error": 529, "rate_limit_error": 429,
                        "api_error": 500, "authentication_error": 401,
                        "permission_error": 403, "invalid_request_error": 400,
                        "not_found_error": 404, "request_too_large": 413}


class AnthropicAdapter:
    """Native: thinking blocks round-trip via opaque provider_state.
    Caching: breakpoints at end of system and end of the conversation
    — the loop's prefix is append-only, so each call writes the cache
    the next call reads.
    """

    TOOL_CHOICE_NONE = {"type": "none"}
    STREAM_OPTIONS = None

    def build_request(self, messages, system, tools, model, traits):
        """Neutral messages → the Anthropic wire request dict."""
        api_msgs = [self._to_anthropic_msg(m, traits) for m in messages]
        req = {"model": model, "messages": api_msgs,
               "max_tokens": traits["max_output"]}
        if traits["cache"] == "markers":
            self._mark_cache(api_msgs)
            # Anthropic allows 4 breakpoints: the system blocks, the
            # conversation end, and caller-flagged parts (`cache: true`
            # — the boot end, ADR-005 §1.4) while the budget lasts
            n_system = len(system) if isinstance(system, list) else (1 if system else 0)
            self._cap_breakpoints(api_msgs, 4 - n_system)
        if system:
            # a list is separate cache blocks: each gets its own breakpoint,
            # so a change in a later block leaves the earlier ones cached
            texts = system if isinstance(system, list) else [system]
            blocks = []
            for text in texts:
                block = {"type": "text", "text": text}
                if traits["cache"] == "markers":
                    block["cache_control"] = {"type": "ephemeral"}
                blocks.append(block)
            req["system"] = blocks
        if tools:
            req["tools"] = [
                {"name": t["name"], "description": t.get("description", ""),
                 "input_schema": t.get("input_schema", {"type": "object"})}
                for t in tools
            ]
        return req

    def _to_anthropic_msg(self, m, traits):
        blocks = []
        for p in m["parts"]:
            t = p["type"]
            if t == "text":
                block = {"type": "text", "text": p["text"]}
                if p.get("cache") and traits["cache"] == "markers":
                    block["cache_control"] = {"type": "ephemeral"}   # ADR-005 §1.4
                blocks.append(block)
            elif t == "tool_call":
                blocks.append({"type": "tool_use", "id": p["id"],
                               "name": p["name"], "input": p["args"] or {}})
            elif t == "tool_result":
                blocks.append({"type": "tool_result", "tool_use_id": p["call_id"],
                               "content": p["content"], "is_error": p.get("is_error", False)})
            elif t == "thinking":
                if traits["reasoning"] != "roundtrip":
                    continue
                # round-trip the SIGNED block verbatim (provider_state);
                # an unsigned thinking part (another provider's, or one
                # lifted from <think> tags) has no valid wire form here —
                # Anthropic requires the signature — so it stays out
                state = p.get("provider_state")
                signed = isinstance(state, dict) and state.get("type") in (
                    "thinking", "redacted_thinking")
                if signed:
                    blocks.append(state)
            elif t == "file":
                blocks.append(self._file_block(p))
        return {"role": m["role"], "content": blocks}

    @staticmethod
    def _file_block(p):
        mt = p["media_type"]
        cls = _media_class(mt)
        if cls == "image":
            return {"type": "image",
                    "source": {"type": "base64", "media_type": mt,
                               "data": _wire_data(p["data"], mt)}}
        if cls == "pdf":
            return {"type": "document",
                    "source": {"type": "base64", "media_type": "application/pdf",
                               "data": _wire_data(p["data"], mt)}}
        if cls == "text":
            text = _text_of(p["data"])
            block = {"type": "document",
                     "source": {"type": "text", "media_type": "text/plain", "data": text}}
            if p.get("name"):
                block["title"] = p["name"]
            return block
        raise UnsupportedMedia(mt, "anthropic")

    @staticmethod
    def _cap_breakpoints(api_msgs, limit):
        """At most `limit` markers in the messages: the conversation
        end always, then the newest flagged parts — older flags drop.
        """
        marked = [b for msg in api_msgs for b in msg["content"] if "cache_control" in b]
        for b in marked[:max(0, len(marked) - limit)]:
            del b["cache_control"]

    @staticmethod
    def _mark_cache(api_msgs):
        for msg in reversed(api_msgs):
            blocks = msg["content"]
            for i in range(len(blocks) - 1, -1, -1):
                if blocks[i].get("type") in ("thinking", "redacted_thinking"):
                    continue  # cache_control is invalid on thinking blocks
                # copy — a provider_state block is shared with the neutral
                # message and must round-trip byte-exact next call
                blocks[i] = {**blocks[i],
                             "cache_control": {"type": "ephemeral"}}
                return

    def parse_response(self, raw):
        """Anthropic response JSON → the neutral Reply."""
        parts = []
        for block in raw.get("content", []):
            bt = block["type"]
            if bt == "text":
                parts.append({"type": "text", "text": block["text"]})
            elif bt == "tool_use":
                part = {"type": "tool_call", "id": block["id"],
                        "name": block["name"], "args": block["input"]}
                if block.get("input_error"):
                    # a streamed call cut mid-JSON (BOB-149): the run
                    # never dies on a malformed call — the loop answers
                    # the flagged call with an is_error result
                    part["error"] = block["input_error"]
                parts.append(part)
            elif bt in ("thinking", "redacted_thinking"):
                parts.append({"type": "thinking",
                              "text": block.get("thinking", ""),
                              "provider_state": block})
        stop = _NORM_STOP.get(raw.get("stop_reason", ""), "done")
        u = raw.get("usage", {})
        return {"parts": parts, "stop": stop,
                "usage": {"in": u.get("input_tokens", 0),
                          "out": u.get("output_tokens", 0),
                          "cacheRead": u.get("cache_read_input_tokens", 0),
                          "cacheWrite": u.get("cache_creation_input_tokens", 0)}}

    def parse_stream(self, text):
        """Anthropic SSE text → the final message JSON `parse_response`
        reads: blocks assembled from `content_block_start` + deltas
        (text, `input_json_delta` tool input, thinking + signature),
        `stop_reason` and output usage from `message_delta`, input
        usage from `message_start`. An `error` event raises `LlmError`
        with the status the plain wire would have sent. Tolerant of a
        lossy relay: a delta for a block that never started opens it
        (typed by the delta), a hole in the indices is dropped, a tool
        input cut mid-JSON (`max_tokens`) folds to `{}` with an
        `input_error` the neutral Reply carries as the part's `error`.
        No `message_stop` = the stream was cut: `IncompleteReply`.
        """
        msg, blocks, partial, done = {}, [], {}, False

        def block(i):
            while len(blocks) <= i:
                blocks.append({})
            return blocks[i]

        for name, data in _sse_events(text):
            ev = json.loads(data)
            t = ev.get("type", name)
            if t == "message_start":
                msg = dict(ev["message"])
                blocks = list(msg.get("content") or [])
                msg["content"] = blocks
            elif t == "content_block_start":
                i = ev["index"]
                block(i).update(ev["content_block"])
                partial[i] = ""
            elif t == "content_block_delta":
                i, d = ev["index"], ev["delta"]
                b, dt = block(i), d.get("type")
                if dt == "text_delta":
                    b.setdefault("type", "text")
                    b["text"] = b.get("text", "") + d["text"]
                elif dt == "input_json_delta":
                    partial[i] = partial.get(i, "") + d["partial_json"]
                elif dt == "thinking_delta":
                    b.setdefault("type", "thinking")
                    b["thinking"] = b.get("thinking", "") + d["thinking"]
                elif dt == "signature_delta":
                    b["signature"] = b.get("signature", "") + d["signature"]
            elif t == "content_block_stop":
                i = ev["index"]
                b, raw = block(i), partial.get(i, "")
                if b.get("type") == "tool_use" and raw.strip():
                    try:
                        b["input"] = json.loads(raw)
                        if not isinstance(b["input"], dict):
                            raise ValueError("input must be a JSON object")
                    except ValueError as e:
                        b["input"] = {}
                        b["input_error"] = f"unparseable tool input ({e}): {raw[:200]}"
            elif t == "message_delta":
                msg.update(ev.get("delta") or {})
                usage = dict(msg.get("usage") or {})
                usage.update(ev.get("usage") or {})
                msg["usage"] = usage
            elif t == "error":
                err = ev.get("error") or {}
                raise LlmError(_STREAM_ERROR_STATUS.get(err.get("type"), 500),
                               json.dumps(ev)[:_EXCERPT])
            elif t == "message_stop":
                done = True
            # ping carries nothing
        if not done:
            raise IncompleteReply(
                f"stream ended without message_stop after {len(text)} chars")
        blocks[:] = [b for b in blocks if b.get("type")]
        return msg


_NORM_STOP = {"end_turn": "done", "stop_sequence": "done",
              "tool_use": "tool", "max_tokens": "length"}


class OpenAICompatAdapter:
    """One adapter for every `/chat/completions` server. Reasoning text
    (`reasoning_content` after the backend's normalize) is captured as
    a Thinking part; the `reasoning` trait says whether it is resent
    (`roundtrip`: DeepSeek thinking mode / OpenRouter
    `reasoning_details` need it for tool-call continuity) or kept for
    the trace only (`advisory`).
    """

    TOOL_CHOICE_NONE = "none"
    STREAM_OPTIONS = {"include_usage": True}

    def build_request(self, messages, system, tools, model, traits):
        """Neutral messages → the OpenAI-compatible wire request dict."""
        api_msgs = []
        if system:
            api_msgs.append({"role": "system", "content": system})
        for m in messages:
            api_msgs.extend(self._to_openai_msgs(m, traits))
        req = {"model": model, "messages": api_msgs,
               "max_tokens": traits["max_output"]}
        if tools:
            req["tools"] = [
                {"type": "function",
                 "function": {"name": t["name"], "description": t.get("description", ""),
                              "parameters": t.get("input_schema", {"type": "object"})}}
                for t in tools
            ]
        if traits.get("web_search") and tools:
            # the endpoint searches natively, beside the tools (the any-ui
            # local AI proxy → Claude/Codex search; OpenRouter). Tool runs
            # only: a tool-less call with it is a web search (webSearch@v1),
            # which the local proxy fails when nothing gets searched
            req["web_search_options"] = {}
        return req

    def _to_openai_msgs(self, m, traits):
        texts = [p["text"] for p in m["parts"] if p["type"] == "text"]
        calls = [p for p in m["parts"] if p["type"] == "tool_call"]
        results = [p for p in m["parts"] if p["type"] == "tool_result"]
        out = []
        files = [p for p in m["parts"] if p["type"] == "file"]
        if results:  # tool results are their own role in openai
            for r in results:
                out.append({"role": "tool", "tool_call_id": r["call_id"],
                            "content": r["content"]})
            # text riding the same neutral message (the wrap-up
            # instruction after synthetic results, ADR-005 §2) is a
            # user message of its own, after the results
            if not (texts or files or calls):
                return out
        if files:
            # text documents ahead of the prompt, as on the Anthropic
            # wire; images and PDFs after it (the recorded parity order)
            docs = []
            content = [{"type": "text", "text": " ".join(texts)}] if texts else []
            for f in files:
                cls = _media_class(f["media_type"])
                if cls == "image":
                    content.append({"type": "image_url", "image_url": {
                        "url": _wire_data(f["data"], f["media_type"], data_uri=True)}})
                elif cls == "pdf" and traits.get("pdf_input") == "file":
                    # ADR-020 §3: the wire's document part — the backend
                    # (OpenAI natively, OpenRouter via its file-parser)
                    # reads it; the model never sees bytes
                    content.append({"type": "file", "file": {
                        "filename": f.get("name") or "document.pdf",
                        "file_data": _wire_data(f["data"], "application/pdf", data_uri=True)}})
                elif cls == "pdf" and traits.get("pdf_input") == "image_url":
                    # Gemini's OpenAI layer: no `file` part (400), but a
                    # PDF data URI under image_url is read as a document
                    content.append({"type": "image_url", "image_url": {
                        "url": _wire_data(f["data"], "application/pdf", data_uri=True)}})
                elif cls == "text":
                    # ADR-020 §3: the wire has no document part
                    if _size_of(f["data"]) > _MAX_INLINE_TEXT:
                        raise FileTooLarge(f.get("name"), _size_of(f["data"]))
                    docs.append({"type": "text", "text": _document(f.get("name"),
                                                                   _text_of(f["data"]))})
                else:
                    raise UnsupportedMedia(f["media_type"], "openai-compat")
            msg = {"role": m["role"], "content": docs + content}
        else:
            # an assistant turn that only calls tools carries null, never ""
            msg = {"role": m["role"], "content": " ".join(texts) or None}
            if msg["content"] is None and not calls:
                msg["content"] = ""
            if texts and traits["cache"] == "markers" \
                    and any(p.get("cache") for p in m["parts"] if p["type"] == "text"):
                # a caller-flagged breakpoint (ADR-005 §1.4) — OpenRouter
                # takes Anthropic's marker on a content part
                msg["content"] = [{"type": "text", "text": msg["content"],
                                   "cache_control": {"type": "ephemeral"}}]
        if calls:
            msg["tool_calls"] = []
            for c in calls:
                tc = {"id": c["id"], "type": "function",
                      "function": {"name": c["name"], "arguments": json.dumps(c["args"] or {})}}
                # opaque server state on the call (Gemini's thought
                # signature rides `extra_content`) — round-tripped verbatim
                # (another wire's state is not this one's to send)
                state = c.get("provider_state") or {}
                if "extra_content" in state:
                    tc["extra_content"] = dict(state["extra_content"])
                if traits.get("signed_tool_calls"):
                    # Gemini 3+ rejects unsigned functionCall parts (400).
                    # Calls we construct ourselves (autorecall injection,
                    # lifted fenced/xml calls) carry no signature — stamp
                    # the documented skip sentinel; real signatures from
                    # provider_state above are left untouched.
                    google = tc.setdefault("extra_content", {}).setdefault("google", {})
                    google.setdefault("thought_signature",
                                      "skip_thought_signature_validator")
                msg["tool_calls"].append(tc)
        if traits["reasoning"] == "roundtrip" and m["role"] == "assistant":
            for p in m["parts"]:
                if p["type"] != "thinking":
                    continue
                state = p.get("provider_state") or {}
                if state.get("reasoning_details"):
                    msg["reasoning_details"] = state["reasoning_details"]
                elif p.get("text"):
                    msg["reasoning_content"] = p["text"]
        out.append(msg)
        return out

    def parse_response(self, raw):
        """OpenAI-compatible response JSON → the neutral Reply."""
        choice = raw["choices"][0]
        msg = choice["message"]
        parts = []
        think = msg.get("reasoning_content")
        details = msg.get("reasoning_details")
        if think or details:
            part = {"type": "thinking", "text": think or ""}
            if details:
                part["provider_state"] = {"reasoning_details": details}
            parts.append(part)
        if msg.get("content"):
            parts.append({"type": "text", "text": msg["content"]})
        for tc in msg.get("tool_calls", []) or []:
            raw_args = tc["function"].get("arguments") or "{}"
            part = {"type": "tool_call", "id": tc["id"],
                    "name": tc["function"]["name"], "args": {}}
            if tc.get("extra_content"):
                part["provider_state"] = {"extra_content": tc["extra_content"]}
            try:
                args = json.loads(raw_args)
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
                part["args"] = args
            except ValueError as e:
                # the run never dies on a malformed call: the loop
                # answers the flagged call with an is_error result
                part["error"] = f"unparseable tool arguments ({e}): {raw_args[:200]}"
            parts.append(part)
        fr = choice.get("finish_reason", "stop")
        # a message carrying tool calls is a tool stop whatever the
        # finish_reason says: Gemini's stream closes one with "stop"
        # where its plain wire says "tool_calls"
        if fr == "length":
            stop = "length"
        elif fr == "tool_calls" or msg.get("tool_calls"):
            stop = "tool"
        else:
            stop = "done"
        u = raw.get("usage")
        if not u:
            # a server that ignores `stream_options.include_usage` (an
            # old build, a proxy) — the loop must know the count is no
            # count: `missing` says so; `stream: false` on the tier row
            # restores exact usage from the JSON body
            return {"parts": parts, "stop": stop,
                    "usage": {"in": 0, "out": 0, "cacheRead": 0, "cacheWrite": 0,
                              "missing": True}}
        det = u.get("prompt_tokens_details") or {}
        cached = det.get("cached_tokens", 0)
        written = det.get("cache_write_tokens", 0)  # OpenRouter, explicit markers
        # `in` is the UNCACHED prompt on every wire (Anthropic's
        # input_tokens semantics; prompt_tokens here includes the cached
        # and written parts) — the context in use is in + cacheRead + cacheWrite
        return {"parts": parts, "stop": stop,
                "usage": {"in": max(0, u.get("prompt_tokens", 0) - cached - written),
                          "out": u.get("completion_tokens", 0),
                          "cacheRead": cached,
                          "cacheWrite": written}}

    def parse_stream(self, text):
        """`chat.completions` chunk SSE → one completion JSON in the
        non-streaming shape: string deltas concatenated per field
        (`content`, `reasoning_content`, OpenRouter's `reasoning`),
        list deltas appended (`reasoning_details`), tool calls merged
        by `index` with their `arguments` concatenated, `finish_reason`
        from the chunk that carries it, `usage` from the last chunk
        that carries it, `[DONE]` ends. An `error` chunk raises.
        Only the text fields concatenate; every other scalar is
        first-wins (a repeated `role` is not `assistantassistant`).
        A tool-call `index` is coerced to int; a call without one
        opens a new call when it names the function, else continues
        the last; a null `id` never pins. Neither `[DONE]` nor a
        `finish_reason` = the stream was cut: `IncompleteReply`.
        """
        final, msg, calls, finish, done = {}, {}, {}, None, False

        def call_at(tc):
            fn = tc.get("function") or {}
            try:
                idx = int(tc["index"])
            except (KeyError, TypeError, ValueError):
                opener = tc.get("id") or fn.get("name")
                idx = len(calls) if opener or not calls else max(calls)
            cur = calls.setdefault(idx, {"index": idx,
                                         "function": {"name": "", "arguments": ""}})
            for kk, vv in tc.items():
                if kk == "function":
                    for fk, fv in fn.items():
                        if fk == "arguments":
                            cur["function"]["arguments"] += fv or ""
                        elif fv:
                            cur["function"][fk] = fv
                elif kk != "index" and vv and kk not in cur:
                    cur[kk] = vv

        for _name, data in _sse_events(text):
            if data.strip() == "[DONE]":
                done = True
                break
            ch = json.loads(data)
            if ch.get("error"):
                raise LlmError(_openai_error_status(ch["error"]), json.dumps(ch)[:_EXCERPT])
            if not final:
                final = {k: v for k, v in ch.items() if k not in ("choices", "usage")}
            if ch.get("usage"):
                final["usage"] = ch["usage"]
            if ch.get("service_tier"):    # the tier billed, once it is known
                final["service_tier"] = ch["service_tier"]
            for choice in ch.get("choices") or []:
                if choice.get("index", 0) != 0:
                    continue
                for k, v in (choice.get("delta") or {}).items():
                    if k == "tool_calls":
                        for tc in v or []:
                            call_at(tc)
                    elif isinstance(v, str) and k in _STREAM_TEXT_FIELDS:
                        msg[k] = msg.get(k, "") + v
                    elif isinstance(v, list):
                        msg[k] = (msg.get(k) or []) + v
                    elif v is not None and k not in msg:
                        msg[k] = v
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
        if not done and not finish:
            raise IncompleteReply(
                f"stream ended without [DONE] or a finish_reason after {len(text)} chars")
        if calls:
            msg["tool_calls"] = [calls[i] for i in sorted(calls)]
        final["choices"] = [{"index": 0, "message": msg, "finish_reason": finish}]
        return final


class OpenAIResponsesAdapter:
    """OpenAI's `/responses` wire (ADR-005 §1.9), stateless: every
    request carries the whole conversation as `input` items. The API
    silently drops a reasoning item when anything before it changed, so
    each part the model wrote keeps its raw item in `provider_state`
    and goes back as that item.
    """

    TOOL_CHOICE_NONE = "none"
    STREAM_OPTIONS = {"include_obfuscation": False}   # padding would only fill the trace

    def build_request(self, messages, system, tools, model, traits):
        """Neutral messages → the Responses wire request dict."""
        # not `instructions`: the newest models put those after the
        # input and never cache them
        items = [_responses_message("developer", system)] if system else []
        for m in messages:
            items.extend(self._to_items(m, traits))
        req = {"model": model, "input": items, "store": False,
               "max_output_tokens": traits["max_output"]}
        if tools:
            # `strict: false` said aloud: absent, the API tries strict
            # mode, which rewrites the schema
            req["tools"] = [
                {"type": "function", "name": t["name"], "description": t.get("description", ""),
                 "parameters": t.get("input_schema", {"type": "object"}), "strict": False}
                for t in tools
            ]
        return req

    def _to_items(self, m, traits):
        if m["role"] == "assistant":
            return [i for i in map(self._own_item, m["parts"]) if i]
        # tool results are items of their own, ahead of the text that
        # rides the same neutral message (the wrap-up, ADR-005 §2)
        items = [{"type": "function_call_output", "call_id": p["call_id"], "output": p["content"]}
                 for p in m["parts"] if p["type"] == "tool_result"]
        texts = [{"type": "input_text", "text": p["text"]}
                 for p in m["parts"] if p["type"] == "text"]
        docs, files = [], []
        for p in m["parts"]:
            if p["type"] == "file":
                block = self._file_block(p, traits)
                (docs if block["type"] == "input_text" else files).append(block)
        if docs or texts or files:
            items.append({"type": "message", "role": m["role"], "content": docs + texts + files})
        return items

    @staticmethod
    def _own_item(p):
        """An assistant part as an item: the raw one while the part
        still says what the model wrote, else a new one.
        """
        raw = p.get("provider_state")
        raw = raw if isinstance(raw, dict) else {}
        if p["type"] == "thinking":
            # another provider's reasoning has no form on this wire
            return raw if raw.get("type") == "reasoning" else None
        if p["type"] == "text":
            if raw.get("type") == "message" and _responses_text(raw) == p["text"]:
                return raw
            return _responses_message("assistant", p["text"])
        if p["type"] == "tool_call":
            if raw.get("type") == "function_call":
                try:
                    if json.loads(raw.get("arguments") or "{}") == p["args"]:
                        return raw
                except ValueError:
                    pass    # cut or malformed: the API would refuse it
            return {"type": "function_call", "call_id": p["id"], "name": p["name"],
                    "arguments": json.dumps(p["args"] or {})}
        return None

    @staticmethod
    def _file_block(p, traits):
        cls = _media_class(p["media_type"])
        if cls == "image":
            return {"type": "input_image",
                    "image_url": _wire_data(p["data"], p["media_type"], data_uri=True)}
        if cls == "pdf" and traits.get("pdf_input") == "file":
            return {"type": "input_file", "filename": p.get("name") or "document.pdf",
                    "file_data": _wire_data(p["data"], "application/pdf", data_uri=True)}
        if cls == "text":
            if _size_of(p["data"]) > _MAX_INLINE_TEXT:
                raise FileTooLarge(p.get("name"), _size_of(p["data"]))
            return {"type": "input_text", "text": _document(p.get("name"), _text_of(p["data"]))}
        raise UnsupportedMedia(p["media_type"], "openai-responses")

    def check(self, raw):
        """A response the model did not finish raises. It runs in the
        fold, inside the retry loop.
        """
        status = raw.get("status")
        if status == "failed":
            raise _responses_error(raw.get("error"))
        if status == "incomplete":
            reason = (raw.get("incomplete_details") or {}).get("reason")
            if reason != "max_output_tokens":
                raise LlmError(400, f"response incomplete: {reason}")
        elif status != "completed":
            raise IncompleteReply(f"response status {status!r}")
        return raw

    def parse_response(self, raw):
        """Responses JSON → the neutral Reply."""
        parts, called = [], False
        for item in raw.get("output") or []:
            kind = item.get("type")
            if kind == "reasoning":
                parts.append({"type": "thinking", "provider_state": item, "text": "\n\n".join(
                    s.get("text") or "" for s in item.get("summary") or [])})
            elif kind == "message":
                if _responses_text(item):
                    parts.append({"type": "text", "text": _responses_text(item),
                                  "provider_state": item})
            elif kind == "function_call":
                called = True
                part = {"type": "tool_call", "id": item["call_id"], "name": item["name"],
                        "args": {}, "provider_state": item}
                raw_args = item.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args)
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                    part["args"] = args
                except ValueError as e:
                    part["error"] = f"unparseable tool arguments ({e}): {raw_args[:200]}"
                parts.append(part)
        stop = "length" if raw.get("status") == "incomplete" else "tool" if called else "done"
        u = raw.get("usage")
        if not u:
            return {"parts": parts, "stop": stop,
                    "usage": {"in": 0, "out": 0, "cacheRead": 0, "cacheWrite": 0,
                              "missing": True}}
        det = u.get("input_tokens_details") or {}
        cached, written = det.get("cached_tokens") or 0, det.get("cache_write_tokens") or 0
        return {"parts": parts, "stop": stop,
                "usage": {"in": max(0, (u.get("input_tokens") or 0) - cached - written),
                          "out": u.get("output_tokens") or 0,
                          "cacheRead": cached, "cacheWrite": written}}

    def parse_stream(self, text):
        """The terminal event carries the whole response; the deltas
        before it are not needed. An `error` event raises; no terminal
        event = the stream was cut: `IncompleteReply`.
        """
        for name, data in _sse_events(text):
            if data.strip() == "[DONE]":
                break
            ev = json.loads(data)
            kind = ev.get("type") or name
            if kind == "error":
                raise _responses_error(ev.get("error") or ev)
            if kind in ("response.completed", "response.incomplete", "response.failed"):
                return self.check(ev["response"])
        raise IncompleteReply(f"stream ended without a terminal event after {len(text)} chars")


def _responses_message(role, text):
    return {"type": "message", "role": role, "content": text}


def _responses_text(item):
    """The text of a `message` item; a refusal is text too."""
    return "".join(c.get("text") or c.get("refusal") or "" for c in item.get("content") or [])


def _responses_error(err):
    """A failed response or an `error` event → the `LlmError` the retry
    loop reads: a server fault and a rate limit are transient, any
    other code is the request's own. No code at all = a server fault.
    """
    err = err if isinstance(err, dict) else {}
    code = err.get("code")
    status = {"rate_limit_exceeded": 429, "server_error": 500, None: 500}.get(code, 400)
    return LlmError(status, json.dumps(err)[:_EXCERPT])


ADAPTERS = {
    "anthropic": AnthropicAdapter,
    "openai-compat": OpenAICompatAdapter,
    "openai-responses": OpenAIResponsesAdapter,
}


# --- Profile hooks (ADR-005 §1.2): prepare / lift, driven by traits ---------

_FENCED_INSTR = (
    "\n\nTo run Python, reply with a fenced block:\n```cell\n<code>\n```\n"
    "Reply with plain text (no block) when done."
)


def _prepare(messages, system, tools, traits):
    """Prompt-level shaping before the wire: no-system-role models get
    the system text ahead of the first user turn; `fenced` carries the
    tool as a ```cell instruction with no tool API on the wire; a
    text-only model refuses IMAGE parts before any call (ADR-020 §3) —
    a PDF is the backend's to carry (`pdf_input`: OpenRouter's parser
    hands a text-only model the text), so the adapter decides that.
    """
    if not traits["vision"]:
        for m in messages:
            for p in m["parts"]:
                if p["type"] == "file" and _media_class(p["media_type"]) == "image":
                    raise UnsupportedMedia(p["media_type"], "this model (text-only)",
                                           supported=("text/*",))
    if traits["tool_mode"] == "fenced" and tools:
        system = (system or "") + _FENCED_INSTR
        tools = []
    if traits["system_role"] == "first_user" and system:
        messages = [dict(m) for m in messages]
        for m in messages:
            if m["role"] == "user":
                parts = list(m["parts"])
                i = next((i for i, p in enumerate(parts) if p["type"] == "text"), None)
                if i is None:
                    parts.insert(0, {"type": "text", "text": system})
                else:
                    parts[i] = {**parts[i], "text": system + "\n\n---\n\n" + parts[i]["text"]}
                m["parts"] = parts
                break
        system = ""
    return messages, system, tools


_THINK_RE = re.compile(r"<think>(.*?)</think>\s*", re.S)
# a leaked chat-template trailer: a run of <|token|> markers (with the
# template's own words between them) at the very end of the text
_TEMPLATE_TOKEN_RE = re.compile(r"(?:\s*<\|[^|<>]*\|>\w*)+\s*$")
_XML_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


_FENCED_RE = re.compile(r"```cell.*?(?:```|\Z)", re.S)


def _lift(reply, traits, text_only=False):
    """Lift what the server left in plain text: `<think>` blocks →
    Thinking parts (kept for the trace); ```cell (fenced) or
    `<tool_call>` JSON (xml) → ToolCall parts, stop → tool.
    `text_only` (`tool_choice: "none"`): such a call is dropped, the
    text around it stays.
    """
    parts = []
    lifted = []
    for p in reply["parts"]:
        if p["type"] != "text":
            parts.append(p)
            continue
        text = p["text"]
        if traits["reasoning"] != "none":
            for m in _THINK_RE.finditer(text):
                if m.group(1).strip():
                    parts.append({"type": "thinking", "text": m.group(1).strip()})
            text = _THINK_RE.sub("", text)
        if traits["tool_mode"] == "fenced":
            code = _extract_fenced(text)
            if code is not None:
                if text_only and _FENCED_RE.sub("", text).strip():
                    parts.append({"type": "text", "text": _FENCED_RE.sub("", text).strip()})
                lifted.append({"type": "tool_call", "id": f"fenced_{len(lifted)}",
                               "name": "run_cell", "args": {"code": code}})
                continue
        elif traits["tool_mode"] == "xml":
            calls = _XML_CALL_RE.findall(text)
            if calls:
                for body in calls:
                    part = {"type": "tool_call", "id": f"xml_{len(lifted)}",
                            "name": "run_cell", "args": {}}
                    try:
                        call = json.loads(body)
                        part["name"] = call.get("name") or "run_cell"
                        part["args"] = call.get("arguments") or call.get("args") or {}
                    except ValueError as e:
                        part["error"] = f"unparseable <tool_call> ({e}): {body[:200]}"
                    lifted.append(part)
                text = _XML_CALL_RE.sub("", text).strip()
                if text:
                    parts.append({"type": "text", "text": text})
                continue
        if text.strip():
            parts.append({**p, "text": text})
    if lifted and text_only:
        return {**reply, "parts": parts}
    if lifted:
        return {"parts": parts + lifted, "stop": "tool", "usage": reply["usage"]}
    if reply["stop"] == "done" and not any(p["type"] in ("text", "tool_call") for p in parts):
        # a finished reply that carries only reasoning IS the answer —
        # the server's template failed to split it (Kimi K3 on OpenRouter
        # returns the final text under `reasoning` with leaked
        # `<|close|>…` markers); silence would be worse than the text
        think = " ".join(p["text"] for p in parts if p["type"] == "thinking" and p.get("text"))
        think = _TEMPLATE_TOKEN_RE.sub("", think).strip()
        if think:
            parts = parts + [{"type": "text", "text": think}]
    return {**reply, "parts": parts}


def _extract_fenced(text):
    marker = "```cell"
    i = text.find(marker)
    if i == -1:
        return None
    rest = text[i + len(marker):]
    end = rest.find("```")
    return rest[:end].strip("\n") if end != -1 else rest.strip("\n")


# --- Backends (ADR-005 §1.1): where the model is served ----------------------
# Each entry: `path` (appended to base_url), `credential` (header +
# prefix + the ADR-021 `about` label/help), `finish` (request dict →
# request dict: parameter spelling, extras, cache markers), `normalize`
# (raw response → raw response: field-name unification). Missing hooks
# are identity.

def _thinking_reasoning_effort(req, traits):
    if traits["thinking"] == "on":
        req["reasoning_effort"] = "high"
    elif traits["thinking"] == "off":
        req["reasoning_effort"] = "none"
    return req


# `thinking: "off"` on the Anthropic wire, by model. Current models
# think when the request names no `thinking`, so off is a value to
# send: `disabled` where the model takes it, `between_tools` where that
# is its only off form, nothing where thinking cannot be turned off
# (first match). Those models get the least reasoning instead: `low`
# effort, and an output cap that leaves room for it, because reasoning
# counts toward `max_tokens` and could use up a small one.
_ANTHROPIC_THINKING_OFF = (
    (r"fable|mythos|opus-5-[56]|sonnet-5-6", None),
    (r"sonnet-5-5", {"type": "between_tools"}),
    (r"", {"type": "disabled"}),
)
_ALWAYS_THINKS_MIN_TOKENS = 2048


# `thinking: "on"`: the models that take a token budget. Every later
# model takes `adaptive` and answers a budget with a 400.
_ANTHROPIC_BUDGET_MODELS = r"claude-3|haiku-4|(opus|sonnet)-4-([0-5]|20\d{6})(-|$)"


def _finish_anthropic(req, traits):
    model = req.get("model") or ""
    if traits["thinking"] == "off":
        for pattern, value in _ANTHROPIC_THINKING_OFF:
            if re.search(pattern, model):
                if value:
                    req["thinking"] = dict(value)
                else:
                    req["output_config"] = {"effort": "low"}
                    req["max_tokens"] = max(req["max_tokens"], _ALWAYS_THINKS_MIN_TOKENS)
                break
    elif traits["thinking"] == "on":
        if not re.search(_ANTHROPIC_BUDGET_MODELS, model):
            req["thinking"] = {"type": "adaptive"}
        else:
            # budget_tokens must be ≥ 1024 and < max_tokens: a small
            # output cap leaves no room — send no thinking block
            budget = min(16000, req["max_tokens"] - 1)
            if budget >= 1024:
                req["thinking"] = {"type": "enabled", "budget_tokens": budget}
    return req


# --- `thinking: "off"` a provider refuses (ADR-005 §1.3) ---------------------
# Off is an intent, and some endpoints cannot honor it ("Reasoning is
# mandatory for this endpoint and cannot be disabled", a 400). The call
# then steps down: the least reasoning the wire can ask for, then no
# reasoning parameter at all. The rung that worked is kept for the run,
# so one model pays the refused attempt once.
_OFF_KEYS = ("thinking", "reasoning", "reasoning_effort", "chat_template_kwargs")
_REFUSED_OFF = re.compile(r"reason|think", re.I)
_OFF_RUNG = {}   # (backend, model) → index into the steps that answered


def _off_steps(req):
    """The request's `off` spelling, then each softer one, last none."""
    if "input" in req:                # OpenAI Responses
        # the model will reason, and that counts toward the output cap
        cap = {"max_output_tokens": max(req["max_output_tokens"], _ALWAYS_THINKS_MIN_TOKENS)}
        return [None, {"reasoning": {"effort": "low"}, **cap}, cap]
    if "reasoning" in req:            # OpenRouter
        softer = [{"reasoning": {"effort": "minimal"}}]
    elif "reasoning_effort" in req:   # OpenAI and the hosts that copy it
        softer = [{"reasoning_effort": "minimal"}, {"reasoning_effort": "low"}]
    else:
        softer = []
    return [None, *softer, {}]


def _post_off(payload, fold, key):
    """`_post` for a request that spells `thinking: "off"`, stepping
    down `_off_steps` while the provider refuses the reasoning setting.
    """
    first = payload["json"]
    steps = _off_steps(first)
    i = min(_OFF_RUNG.get(key, 0), len(steps) - 1)
    while True:
        req = first
        if steps[i] is not None:
            req = {k: v for k, v in first.items() if k not in _OFF_KEYS}
            req.update(steps[i])
        try:
            raw = _post({**payload, "json": req}, fold)
        except LlmError as e:
            if e.status != 400 or not _REFUSED_OFF.search(e.body or "") \
                    or i == len(steps) - 1:
                raise
            i += 1
            continue
        _OFF_RUNG[key] = i
        return raw


def _finish_openai(req, traits):
    req["max_completion_tokens"] = req.pop("max_tokens")
    return _thinking_reasoning_effort(req, traits)


def _finish_responses(req, traits):
    if traits["thinking"] != "default":
        req["reasoning"] = {"effort": "high" if traits["thinking"] == "on" else "none"}
    return req


def _mark_openrouter_cache(req):
    """Anthropic/Gemini through OpenRouter: explicit `cache_control` on
    the system text and on the last user/assistant text part — the
    same two breakpoints the native adapter sets.
    """
    msgs = req["messages"]
    for m in msgs:
        if m["role"] == "system" and isinstance(m.get("content"), str):
            m["content"] = [{"type": "text", "text": m["content"],
                             "cache_control": {"type": "ephemeral"}}]
            break
    for m in reversed(msgs):
        if m["role"] not in ("user", "assistant") or m.get("content") in (None, ""):
            continue
        if isinstance(m["content"], str):
            m["content"] = [{"type": "text", "text": m["content"],
                             "cache_control": {"type": "ephemeral"}}]
        else:
            last = m["content"][-1]
            m["content"][-1] = {**last, "cache_control": {"type": "ephemeral"}}
        break
    return req


def _has_file_part(req):
    return any(isinstance(m.get("content"), list)
               and any(p.get("type") == "file" for p in m["content"])
               for m in req["messages"])


# OpenRouter parses PDFs for every model through its file-parser plugin
# (ADR-020 §3). Its default engine is the PAID OCR (mistral-ocr, $2 per
# 1k pages), so a request carrying a file part pins the free text
# extractor unless the tier's `options` already choose (`plugins` in
# options wins — options merge after this hook).
_OPENROUTER_PDF_PLUGIN = {"id": "file-parser", "pdf": {"engine": "cloudflare-ai"}}


def _finish_openrouter(req, traits):
    if traits["thinking"] == "on":
        req["reasoning"] = {"enabled": True}
    elif traits["thinking"] == "off":
        req["reasoning"] = {"enabled": False}
    if traits["cache"] == "markers":
        _mark_openrouter_cache(req)
    if _has_file_part(req) and "plugins" not in req:
        req["plugins"] = [dict(_OPENROUTER_PDF_PLUGIN, pdf=dict(_OPENROUTER_PDF_PLUGIN["pdf"]))]
    return req


def _finish_chat_template(req, traits):
    """vLLM / llama.cpp: thinking is a chat-template switch."""
    if traits["thinking"] != "default":
        req["chat_template_kwargs"] = {"enable_thinking": traits["thinking"] == "on"}
    return req


def _finish_llamacpp(req, traits):
    req["cache_prompt"] = True
    return _finish_chat_template(req, traits)


def _normalize_openai_compat(raw):
    """`reasoning` (OpenRouter/Together) → `reasoning_content`;
    DeepSeek's `prompt_cache_hit_tokens` → `cached_tokens`.
    """
    for ch in raw.get("choices", []) or []:
        msg = ch.get("message") or {}
        if msg.get("reasoning") and not msg.get("reasoning_content"):
            msg["reasoning_content"] = msg["reasoning"]
    u = raw.get("usage") or {}
    details = u.get("prompt_tokens_details") or {}
    if "prompt_cache_hit_tokens" in u and not details.get("cached_tokens"):
        u["prompt_tokens_details"] = {**details, "cached_tokens": u["prompt_cache_hit_tokens"]}
    return raw


def _normalize_gemini(raw):
    """Gemini's OpenAI layer leaves the thinking tokens out of
    `completion_tokens` and counts them in `total_tokens`. They are
    output, and billed as output: put them back.
    """
    u = raw.get("usage") or {}
    out = (u.get("total_tokens") or 0) - (u.get("prompt_tokens") or 0)
    if out > (u.get("completion_tokens") or 0):
        u["completion_tokens"] = out
    return _normalize_openai_compat(raw)


def _openrouter_cost(raw):
    """OpenRouter sends `usage.cost` on every response. On the user's
    own provider key (`is_byok`) what it covers is not verified: None.
    """
    u = raw.get("usage") or {}
    cost = u.get("cost")
    if u.get("is_byok") or isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return None
    return cost


# What each response says about the price tier it was billed at (ADR-006
# §8.1): field → the values that mean the standard price, the one a row
# holds. The response decides — an account setting can change the tier
# of a request that names none.
_STANDARD_TIERS = {
    "anthropic": {"service_tier": ("standard",), "speed": ("standard",),
                  "inference_geo": ("global", "not_available")},
    "openai": {"service_tier": ("default",)},
    "gemini": {"service_tier": ("default", "standard")},
}


def _standard_price(raw, backend, req):
    """Was the call billed at the prices a row holds?"""
    u = raw.get("usage") or {}
    said = u if backend == "anthropic" else raw
    for field, standard in _STANDARD_TIERS.get(backend, {}).items():
        tier = said.get(field)
        if tier is None:
            tier = req.get(field)    # the response is silent: what was asked
        if tier is not None and tier not in standard:
            return False
    # an OpenAI cache write that lives longer than the default costs more
    if (req.get("prompt_cache_options") or {}).get("ttl", "30m") != "30m":
        return False
    # so does Anthropic's one-hour write
    return not (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens")


def _cost_of(raw, usage, backend, req, base_url):
    """What the call cost, and how we know (ADR-006 §8.1): the
    provider's own number, else tokens × the price row, else unknown.
    Never raises: the provider has answered, and the reply counts more.
    """
    try:
        backend = BACKENDS[backend].get("billed_as", backend)
        return _priced(raw, usage, backend, req, base_url)
    except Exception:  # noqa: BLE001 - see the docstring
        return {"usd": None, "source": "unknown"}


def _priced(raw, usage, backend, req, base_url):
    said = BACKENDS[backend].get("cost", lambda _r: None)(raw)
    if said is not None:
        return {"usd": said, "source": "provider"}
    if raw.get("stop_reason") == "refusal" and not raw.get("content"):
        # Anthropic bills some refusals before any output and not others,
        # and reports the tokens of both
        return {"usd": None, "source": "unknown"}
    prompt = sum(usage.get(k, 0) for k in ("in", "cacheRead", "cacheWrite"))
    row = _price_of(backend, req.get("model"))
    if row is None or usage.get("missing") or not prompt \
            or (_host(base_url), backend) not in _HOST_BACKENDS \
            or not _standard_price(raw, backend, req):
        return {"usd": None, "source": "unknown"}
    price = row
    for step in row["steps"]:
        if prompt > step["over"]:
            price = step
    usd = sum(usage.get(k, 0) * price[k] for k in ("in", "out", "cacheRead", "cacheWrite")) / 1e6
    return {"usd": round(usd, 9), "source": "estimate", "prices": row["checked"]}


_BEARER = {"header": "Authorization", "prefix": "Bearer "}

# backends that can write explicit cache breakpoints; elsewhere a
# profile's `cache: "markers"` resolves to "auto" (§1.5)
_MARKER_BACKENDS = ("anthropic", "openrouter")
# How each backend's wire carries a PDF (ADR-020 §3) — a host fact, not
# a model-family one: OpenAI reads the `file` part natively, OpenRouter
# parses it for any model, Anthropic has `document` (the native
# adapter ignores the carriage), Gemini's OpenAI layer rejects `file`
# but reads a PDF data URI under `image_url` (probed 2026-09-01).
# Absent = the wire has no known carriage: refuse before any call.
_PDF_CARRIAGE = {"anthropic": "file", "openai": "file", "openai-responses": "file",
                 "openrouter": "file", "gemini": "image_url"}

_ANTHROPIC_KEY_HELP = ("https://platform.claude.com/docs/en/manage-claude/"
                       "authentication#select-a-workspace")

BACKENDS = {
    "anthropic": {"path": "/v1/messages", "headers": {"anthropic-version": "2023-06-01"},
                  "credential": {"header": "x-api-key", "label": "Anthropic API key",
                                 "help": _ANTHROPIC_KEY_HELP, "note": _ANTHROPIC_KEY_NOTE},
                  "finish": _finish_anthropic},
    "openai": {"path": "/chat/completions",
               "credential": {**_BEARER, "label": "OpenAI API key",
                              "help": "https://platform.openai.com/api-keys"},
               "finish": _finish_openai, "normalize": _normalize_openai_compat},
    # the same service on its other wire (ADR-005 §1.9): the same key
    # and the same prices
    "openai-responses": {"path": "/responses",
                         "credential": {**_BEARER, "label": "OpenAI API key",
                                        "help": "https://platform.openai.com/api-keys"},
                         "finish": _finish_responses, "billed_as": "openai"},
    "openrouter": {"path": "/chat/completions",
                   "credential": {**_BEARER, "label": "OpenRouter API key",
                                  "help": "https://openrouter.ai/settings/keys"},
                   "finish": _finish_openrouter, "normalize": _normalize_openai_compat,
                   "cost": _openrouter_cost},
    "gemini": {"path": "/chat/completions",
               "credential": {**_BEARER, "label": "Google AI Studio API key",
                              "help": "https://aistudio.google.com/apikey"},
               "finish": _thinking_reasoning_effort, "normalize": _normalize_gemini},
    "deepseek": {"path": "/chat/completions",
                 "credential": {**_BEARER, "label": "DeepSeek API key",
                                "help": "https://platform.deepseek.com/api_keys"},
                 "normalize": _normalize_openai_compat},
    "groq": {"path": "/chat/completions",
             "credential": {**_BEARER, "label": "Groq API key",
                            "help": "https://console.groq.com/keys"},
             "normalize": _normalize_openai_compat},
    "together": {"path": "/chat/completions",
                 "credential": {**_BEARER, "label": "Together API key",
                                "help": "https://api.together.ai/settings/api-keys"},
                 "normalize": _normalize_openai_compat},
    # local servers: no middlebox to keep alive, and usage-on-stream is
    # not a given on every build — the plain JSON wire by default
    # (`stream: true` on the tier row opts in; ADR-005 §1.2)
    "vllm": {"path": "/chat/completions", "credential": {**_BEARER, "label": "vLLM API key"},
             "finish": _finish_chat_template, "normalize": _normalize_openai_compat,
             "stream": False},
    "llamacpp": {"path": "/chat/completions",
                 "credential": {**_BEARER, "label": "llama.cpp API key"},
                 "finish": _finish_llamacpp, "normalize": _normalize_openai_compat,
                 "stream": False},
    "ollama": {"path": "/chat/completions", "credential": {**_BEARER, "label": "Ollama API key"},
               "normalize": _normalize_openai_compat, "stream": False},
    "generic": {"path": "/chat/completions", "credential": {**_BEARER, "label": "API key"},
                "normalize": _normalize_openai_compat},
    # the any-ui local AI proxy (PRO-1365): one CLI generation at a
    # time, silent while queued or thinking — the plain JSON wire, and
    # a total under the proxy's own 600 s so ours fires first and is
    # not retried (ADR-005 §1.6)
    "anyai": {"path": "/chat/completions", "credential": {**_BEARER, "label": "Local AI key"},
              "normalize": _normalize_openai_compat, "stream": False, "timeout": 590},
}

# well-known hosts → backend, when the tier names none
_HOST_BACKENDS = (
    ("api.anthropic.com", "anthropic"), ("openrouter.ai", "openrouter"),
    ("api.openai.com", "openai"), ("generativelanguage.googleapis.com", "gemini"),
    ("api.deepseek.com", "deepseek"), ("api.groq.com", "groq"),
    ("api.together.xyz", "together"),
)


def _host(base_url):
    return base_url.split("//", 1)[-1].split("/", 1)[0]


# ADR-021 §8.1: the SaaS providers' keys, declared with the one API host
# each is ever sent to — a `base_url` edit cannot redirect them. A
# self-hosted backend (vllm, llama.cpp, ollama, generic) has no fixed
# host: its `llm.key.<name>` resolves like an open ref, bound to the
# tier's base_url host when its row is created.
__any_credentials__ = [
    {"ref": "llm.key.anthropic",
     "about": {"label": "Anthropic API key", "hosts": ["api.anthropic.com"],
               "help": "https://platform.claude.com/docs/en/manage-claude/authentication#select-a-workspace",  # noqa: E501
               "note": "Create the key scoped to a single workspace: Console → Settings → API keys → Create key → choose a workspace. A key linked to your account with no workspace is rejected — the API then wants a workspace id on every request, which bao does not send."}},  # noqa: E501
    {"ref": "llm.key.openai",
     "about": {"label": "OpenAI API key", "hosts": ["api.openai.com"],
               "help": "https://platform.openai.com/api-keys"}},
    {"ref": "llm.key.openrouter",
     "about": {"label": "OpenRouter API key", "hosts": ["openrouter.ai"],
               "help": "https://openrouter.ai/settings/keys"}},
    {"ref": "llm.key.gemini",
     "about": {"label": "Google AI Studio API key", "hosts": ["generativelanguage.googleapis.com"],
               "help": "https://aistudio.google.com/apikey"}},
    {"ref": "llm.key.deepseek",
     "about": {"label": "DeepSeek API key", "hosts": ["api.deepseek.com"],
               "help": "https://platform.deepseek.com/api_keys"}},
    {"ref": "llm.key.groq",
     "about": {"label": "Groq API key", "hosts": ["api.groq.com"],
               "help": "https://console.groq.com/keys"}},
    {"ref": "llm.key.together",
     "about": {"label": "Together API key", "hosts": ["api.together.xyz"],
               "help": "https://api.together.ai/settings/api-keys"}},
    # the judge wire (ADR-030 §4)
    {"ref": "llm.key.typesafe",
     "about": {"label": "TypeSafe API key", "hosts": ["api.typesafe.ai"],
               "help": "https://console.typesafe.ai"}}
]


def _backend_name(prov):
    name = prov.get("backend")
    if name:
        if name not in BACKENDS:
            raise ConfigError(f"unknown backend {name!r}")
        if (name == "openai-responses") != (prov["provider"] == "openai-responses"):
            raise ConfigError(f"backend {name!r} does not speak {prov['provider']!r}")
        return name
    if prov["provider"] in ("anthropic", "openai-responses"):
        return prov["provider"]
    host = _host(prov.get("base_url", ""))
    for h, b in _HOST_BACKENDS:
        if host == h and b != "anthropic":
            return b
    return "generic"


def _credential(prov, backend):
    """The ADR-021 §1 credential: ref + header + `about` — or None when
    the tier names no key (`api_key_ref: null`, a local server).
    """
    ref = prov.get("api_key_ref")
    if not ref:
        return None
    spec = BACKENDS[backend]["credential"]
    host = _host(prov["base_url"])
    label = spec["label"] if spec["label"] != "API key" else f"{host} API key"
    cred = {"ref": ref, "header": spec["header"],
            "about": {"label": label, "hosts": [host], "help": spec.get("help")}}
    if spec.get("note"):  # shown on the credential card at entry (ADR-021 §2)
        cred["about"]["note"] = spec["note"]
    if spec.get("prefix"):
        cred["prefix"] = spec["prefix"]
    return cred


def _effective(traits, backend, tier=None):
    """Traits as this backend can honor them: a profile's `cache:
    "markers"` needs a backend that writes breakpoints, else it is the
    implicit prefix cache (`auto`); `pdf_input` (the PDF carriage) is
    granted by the backend, whatever the model family says. A trait the
    tier row set itself (`tier`) is the endpoint's own word and wins —
    and a tier asking for markers no hook can write is a ConfigError,
    never a silent downgrade.
    """
    tier = tier or {}
    if traits["cache"] == "markers" and backend not in _MARKER_BACKENDS:
        if "cache" in tier:
            raise ConfigError(f"tier traits: cache='markers' needs a backend that writes "
                              f"breakpoints ({', '.join(_MARKER_BACKENDS)}), not {backend!r}")
        traits = {**traits, "cache": "auto"}
    carriage = _PDF_CARRIAGE.get(backend)
    if carriage and traits["pdf_input"] == "none" and "pdf_input" not in tier:
        traits = {**traits, "pdf_input": carriage}
    return traits


# --- Config refs (ADR-040 §6) ------------------------------------------------
# What names a model: a role (`llm.tier.<role>`), the id of a config
# record, or a dict of endpoint fields that is used as given and never
# saved.

_DEFAULT_ROLE = "codegen"
# the fields that make an endpoint, and the ones a dict may carry beside
# them (ADR-040 §1; the host holds the same lists, runtime/src/config.rs)
_ENDPOINT = ("provider", "model", "base_url", "api_key_ref", "backend", "profile",
             "traits", "options", "stream", "timeout")
_ABOUT = ("id", "name", "kind", "owner", "group", "pairs", "listed", "pos", "note")

# What key material looks like. The host refuses the same (KEY_* in
# runtime/src/llmconfig.rs; a test keeps the patterns equal): its check
# is the one a direct effect call cannot pass by.
_KEY_REF = re.compile(r"[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*\.key\.[A-Za-z0-9_.-]+")
_KEY_NAME = re.compile(
    r"(api[_-]?key|authorization|secret|password|passwd|credential|bearer"
    r"|(access|auth|refresh|session)[_-]?token)s?$|^token$", re.I)
_KEY_TEXT = re.compile(
    r"\b(sk|rk|pk|tgp)[-_][A-Za-z0-9_-]{12,}|\b(gsk|xai|pplx)[-_][A-Za-z0-9]{20,}"
    r"|\b(hf|fw|r8|ghp)_[A-Za-z0-9]{16,}|\b(nvapi|csk|glpat)-[A-Za-z0-9_-]{16,}"
    r"|\bAIza[A-Za-z0-9_-]{20,}|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{16,}|//[^/@\s]+@"
    r"|[?&;#][^=&;#\s]*(key|token|secret|password|auth|authorization|sig|signature)=", re.I)
# a long run of letters and digits: no name, in the fields that are names
_KEY_RUN = re.compile(r"[A-Za-z0-9]{32,}")
_NAMES = ("id", "name", "owner", "api_key_ref")


def _refuse_keys(value, where):
    """A config names its key by ref (ADR-040 §1); no message quotes the value."""
    if isinstance(value, dict):
        for k, v in value.items():
            _refuse_keys(str(k), where)
            if _KEY_NAME.search(str(k)):
                raise ConfigError(f"{where}.{k}: a config never holds a key — name it in "
                                  "`api_key_ref`; the user enters it in Settings → Credentials")
            _refuse_keys(v, f"{where}.{k}")
    elif isinstance(value, list):
        for v in value:
            _refuse_keys(v, where)
    elif isinstance(value, str) and (
            _KEY_TEXT.search(value)
            or where.rpartition(".")[2] in _NAMES and _KEY_RUN.search(value)):
        raise ConfigError(f"{where}: the value looks like a key — name the key in "
                          "`api_key_ref`; the user enters it in Settings → Credentials")


def _check_config(config, where="config"):
    """An ad-hoc config, or one to save: a bad one fails before any call."""
    if not isinstance(config, dict):
        raise ConfigError(f"{where}: a config is a role name, a config id or a dict, "
                          f"not {type(config).__name__}")
    unknown = sorted(set(map(str, config)) - {*_ENDPOINT, *_ABOUT})
    _refuse_keys(config, where)
    if unknown:
        raise ConfigError(f"{where}: unknown field {unknown[0]!r}; a config has "
                          f"{', '.join(_ENDPOINT)}")
    ref = config.get("api_key_ref")
    if ref is not None and not (isinstance(ref, str) and _KEY_REF.fullmatch(ref)):
        raise ConfigError(f"{where}: api_key_ref is the NAME of a credential "
                          "(`llm.key.<name>`) or None, never the key itself")
    for field in ("model", "base_url"):
        if not isinstance(config.get(field), str) or not config[field]:
            raise ConfigError(f"{where}: `{field}` is missing")
    if not config["base_url"].startswith(("https://", "http://")):
        raise ConfigError(f"{where}: base_url must start with https:// or http://")
    if not isinstance(config.get("options") or {}, dict):
        raise ConfigError(f"{where}: options must be an object")
    _endpoint(config, where)


def _role_row(role):
    """The row of a role, or None when it has none (or is unset: null)."""
    try:
        return effect("config.get", {"key": f"llm.tier.{role}"})["value"]  # noqa: F821 - guest global
    except EffectError as e:  # noqa: F821 - guest global
        if "no config value" in str(e):
            return None
        raise


def _record(config_id):
    """The live record of a config id; None when missing or archived."""
    rec = effect("llmconfig.get", {"id": config_id})["value"]  # noqa: F821 - guest global
    return None if rec is None or rec.get("archived") else rec


def _follow(row):
    """A role row → its endpoint (ADR-040 §4): the record it points at,
    else the copy in the row — a record that is gone, incomplete or out
    of reach stops no chat turn.
    """
    if not (isinstance(row, dict) and row.get("config")):
        return row
    try:
        rec = _record(row["config"])
    except EffectError as e:  # noqa: F821 - guest global
        if str(e).startswith(("ConfigError", "unknown_effect")):
            return row
        raise
    whole = rec and rec.get("provider") in ADAPTERS and rec.get("model") and rec.get("base_url")
    return rec if whole else row


def _load(ref):
    """A config ref → (the config, its role or None, how messages name it)."""
    if not isinstance(ref, str):
        _check_config(ref)
        return ref, None, "config"
    role = _DEFAULT_ROLE if ref == "default" else ref
    row = _role_row(role)
    if row is not None:
        return _follow(row), role, f"llm.tier.{role}"
    rec = None if ref == "default" else _record(ref)
    if rec is None:
        raise ConfigError(f"no LLM config {ref!r}: no role row llm.tier.{role} and no "
                          "config with this id — `configs()` lists the ids")
    return rec, None, f"config {ref!r}"


def _endpoint(prov, where, role=None):
    """(profile name, backend, effective traits) of one config."""
    if prov.get("provider") not in ADAPTERS:
        raise ConfigError(f"{where}: unknown provider {prov.get('provider')!r}")
    name, traits = _resolve_traits(prov, role)
    if traits["web_search"] and prov["provider"] != "openai-compat":
        # only the openai-compat wire carries it (`web_search_options`)
        raise ConfigError(f"{where}: web_search needs provider 'openai-compat', "
                          f"not {prov['provider']!r}")
    backend = _backend_name(prov)
    return name, backend, _effective(traits, backend, prov.get("traits"))


def _resolve(config=None, tier=None):
    """The endpoint and traits of one call (ADR-040 §6). `config` beside a
    `tier`: the one names the endpoint, the other the role whose default
    traits apply.
    """
    ref = tier if config is None else config
    prov, role, where = _load("default" if ref is None else ref)
    if config is not None and isinstance(tier, str):
        role = _DEFAULT_ROLE if tier == "default" else tier
    return (prov, *_endpoint(prov, where, role))


@span(kind="getter")  # noqa: F821 - guest global
def config(ref="default"):
    # ADR-040 §6
    """The model config behind a ref, as a dict you can change and pass back.

    `ref`: "default" (the chat model), a role ("classify", "vision", …),
    an id from `configs()`, or a dict. Returns `{provider, model,
    base_url, api_key_ref, …}`, and `id`, `name`, `kind`, `pairs` of a
    saved one. The API key is never in it: `api_key_ref` names it. What a
    role adds ("classify" runs without reasoning) is not in it either:
    pass `tier="classify"` beside `config=` to keep that.
    """
    prov, role, where = _load(ref)
    _endpoint(prov, where, role)
    return {k: prov[k] for k in (*_ENDPOINT, *_ABOUT) if k in prov}


@span(kind="getter")  # noqa: F821 - guest global
def derive(ref="default", **changes):
    # ADR-040 §6
    """A new config dict: the endpoint of `ref` with `changes`. Saves nothing.

    `chat(msgs, config=derive("default", model="claude-haiku-5-5"))`.
    A change to None drops the field.
    """
    base = config(ref)
    out = {k: base[k] for k in _ENDPOINT if k in base}
    out.update(changes)
    out = {k: v for k, v in out.items() if v is not None or k == "api_key_ref"}
    _check_config(out)
    return out


@span(kind="getter")  # noqa: F821 - guest global
def configs(kind=None):
    # ADR-040 §6
    """The saved model configs: `[{id, name, kind, group, provider, model}]`.

    `kind`: "system" (shipped) or "user" (the user's own, or yours).
    Each `id` is good for `config=`, a trigger's `args.llm`, `use_config`.
    """
    payload = {} if kind is None else {"kind": kind}
    live = [r for r in effect("llmconfig.list", payload)["records"]  # noqa: F821 - guest global
            if not r.get("archived")]
    live.sort(key=lambda r: (r.get("pos") is None, r.get("pos") or 0, r.get("name") or r["id"]))
    return [{k: r.get(k) for k in ("id", "name", "kind", "group", "provider", "model")}
            for r in live]


# the roles of every space: never a config id (ADR-040 §4)
_ROLES = ("default", "codegen", "classify", "vision", "judge")


@span(kind="mutator")  # noqa: F821 - guest global
def save_config(id, config, name=None, owner="bao"):  # noqa: A002 - the tool surface
    # ADR-040 §6
    """Save a model config under `id` ([a-z][a-z0-9_.-]*), or replace it.

    `save_config("my-qwen", {"provider": "openai-compat", "model": …,
    "base_url": …, "api_key_ref": "llm.key.<name>" | None}, name="My
    Qwen")`. `config` is any ref; the record gets a copy of it. The key
    itself is never part of it: the user enters it in Settings →
    Credentials. Shipped configs do not change — save a copy under
    another id. A replace keeps the name and no other old value. Roles
    that use `id` run on the new values at once.
    """
    source, _role, _where = _load(config)
    source = {k: source.get(k) for k in (*_ENDPOINT, "pairs", "group", "note")}
    _check_config({k: v for k, v in source.items() if v is not None})
    _refuse_keys({"id": id, "name": name, "owner": owner}, "config")
    if id in _ROLES or _role_row(id) is not None:
        raise ConfigError(f"{id!r} is the name of a role; choose another id")
    old = _record(id)
    fields = {**source, "owner": owner, "archived": False,   # None drops an old value
              "name": name or (old or {}).get("name") or id}
    if old is None:   # what an archived record under this id still holds
        fields.update(listed=None, pos=None)
    effect("llmconfig.set", {"id": id, "fields": fields})  # noqa: F821 - guest global
    return {"id": id, **{k: v for k, v in fields.items() if v is not None}}


@span(kind="mutator")  # noqa: F821 - guest global
def remove_config(id):  # noqa: A002 - the tool surface
    # ADR-040 §6
    """Delete a saved config. Refused for a shipped one and for one a role uses."""
    if _record(id) is None:
        raise ConfigError(f"no LLM config {id!r}")
    effect("llmconfig.set", {"id": id, "fields": {"archived": True}})  # noqa: F821 - guest global
    return {"removed": id}


@span(kind="mutator")  # noqa: F821 - guest global
def use_config(id, role="default"):  # noqa: A002 - the tool surface
    # ADR-040 §4
    """Make a role run on a saved config; live for the next call.

    "default" is the chat model: it also sets "classify" and "vision",
    to the companions the config names or to the config itself. Any
    other role changes alone. Returns `{role: config id}`.
    """
    role = _DEFAULT_ROLE if role == "default" else role
    if role == "judge":
        raise ConfigError("the judge role is another wire; set its row `llm.tier.judge`")
    main = _record(id)
    if main is None:
        raise ConfigError(f"no LLM config {id!r} — `configs()` lists the ids")
    if role not in _ROLES and _record(role) is not None:
        raise ConfigError(f"{role!r} is the id of a config; choose another role name")
    picks = {role: main}
    if role == _DEFAULT_ROLE:
        pairs = main.get("pairs") or {}
        for companion in ("classify", "vision"):
            picks[companion] = (_record(pairs[companion]) if pairs.get(companion) else None) or main
    values = {}
    for name, rec in picks.items():
        copy = {k: rec[k] for k in _ENDPOINT if k in rec}
        _check_config(copy, f"config {rec['id']!r}")
        values[f"llm.tier.{name}"] = {"config": rec["id"], "api_key_ref": None, **copy}
    effect("config.set", {"values": values})  # noqa: F821 - guest global
    return {name: rec["id"] for name, rec in picks.items()}


# the streamed call's `{idle, total}` timeouts (ADR-005 §1.2, BOB-149)
_TIMEOUT = {"idle": 60, "total": 900}
# BOB-148: one transient failure must not end a run. Waits between
# attempts (so len+1 attempts); a `retry-after` header wins, capped.
_RETRY_DELAYS_S = (1, 4)
_RETRY_AFTER_CAP_S = 60

_EXCERPT = 400


# --- The wall (ADR-035 §1, §5): handles on the way in, links on the way out --
# The model reads and writes `ref:<kind>/<key>`; every caller of `chat`
# holds `any://` links. One table per call, made from the call's own
# text, dropped when the call returns.

# an object key is the short id of the server (any docs/03-api.md
# § Object ids): the first five characters after `bafyrei`
_KEY_LEN = 5

_SPACE_ID = r"bafy[a-z2-7]{55}\.[A-Za-z0-9]+"
_OBJECT_ID = r"bafy[a-z2-7]{55}"
_SEG = r"[A-Za-z0-9_-]+"
# an id starts here: not inside a word, a path or a longer id
_ID_START = r"(?<![A-Za-z0-9_/.:-])"
# a link ends here: the end of the text, a `#type` fragment, or a
# character that cannot be part of a link (a dot counts as part of the
# link only when a letter or a digit follows it)
_LINK_END = r"(?![A-Za-z0-9_/?&=%-]|\.[A-Za-z0-9])"

# one pass, so the keys are given in text order across every kind:
# a well-formed link of the server's registry | the stamp's
# `space: <id>, object: <id>` | a bare space id | a bare object id (a
# handle whose space the call may never show) | a handle-shaped text
_WALL_IN = re.compile(
    r"any://(?:(?:"
    rf"o/(?P<o_s>{_SPACE_ID})/(?P<o_o>{_OBJECT_ID})(?:/{_SEG}/{_SEG})?"
    rf"|f/(?P<f_s>{_SPACE_ID})/(?P<f_f>[A-Za-z0-9]{{8,}})"
    rf"|s/(?P<s_s>{_SPACE_ID})"
    r"|u/(?P<u_i>[A-Za-z0-9]{40,})"
    rf"){_LINK_END}"
    # a property link: the match stops after the object, the
    # `/<propId>` tail stays in the text as it is
    rf"|p/(?P<p_s>{_SPACE_ID})/(?P<p_o>{_OBJECT_ID})(?=/{_SEG}{_LINK_END}))"
    rf"|{_ID_START}(?P<v_s>{_SPACE_ID}), object: (?P<v_o>{_OBJECT_ID}){_LINK_END}"
    rf"|{_ID_START}(?P<b_s>{_SPACE_ID}){_LINK_END}"
    rf"|{_ID_START}(?P<b_o>{_OBJECT_ID}){_LINK_END}"
    rf"|{_ID_START}ref:(?:object|file|space|user|prop)/(?P<h_key>[A-Za-z0-9]+)")

# a typed link as a text may spell it, well-formed or not: the kind and
# one or two segments. The model fills the link form it knows with the
# keys it holds (`any://f/bow/WKo`); the outward rule reads those keys.
_LINK_SEG = r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
_WALL_LINK = (rf"any://(?:(?P<l_kind>[ofpm])/(?P<l_space>{_LINK_SEG})/(?P<l_id>{_LINK_SEG})"
              rf"|(?P<l_one>[su])/(?P<l_only>{_LINK_SEG}))")
_WALL_TYPED = re.compile(_WALL_LINK)
_WELL_FORMED = {"space": re.compile(_SPACE_ID), "object": re.compile(_OBJECT_ID),
                "file": re.compile(r"[A-Za-z0-9]{8,}"),
                "user": re.compile(r"[A-Za-z0-9]{40,}")}

_WALL_OUT = re.compile(
    rf"{_ID_START}ref:(?P<kind>object|file|space|user|prop)/(?P<key>[A-Za-z0-9]+)"
    r"(?:#[A-Za-z0-9_-]+)?"
    rf"|{_WALL_LINK}")


def _wall_table():
    """The table of one call: `keys` (kind, key) → entry and `ids`
    (kind, id) → key; an id with no key maps to None. `foreign` holds
    the typed links the call's own text carried: the outward rule
    never reads a key out of those.
    """
    return {"keys": {}, "ids": {}, "foreign": set()}


def _wall_key(table, kind, ident, entry):
    """The key of an id (ADR-035 §1): its first five letters and
    digits, after the header of a `bafy` id and after the first two
    characters of an identity. The key is a function of the id alone.
    None when another id of the kind holds that key in this call — the
    first id seen keeps it, and the caller leaves the later id in the
    text as it is.
    """
    ids = table["ids"]
    if (kind, ident) in ids:
        known = ids[(kind, ident)]
        if known is not None:
            held = table["keys"][(kind, known)]
            if held.get("space") is None and entry.get("space") is not None:
                # the id stood bare first; a link now names its space
                held["space"] = entry["space"]
        return known
    chars = "".join(c for c in ident if c.isalnum())
    if ident.startswith("bafy"):
        chars = chars[7:]       # multibase, codec and hash header
    elif kind == "user":
        chars = chars[2:]       # the first two take few values
    key = chars[:_KEY_LEN]
    if len(key) < _KEY_LEN or (kind, key) in table["keys"]:
        key = None
    else:
        table["keys"][(kind, key)] = entry
    ids[(kind, ident)] = key
    return key


def _wall_handle(table, m):
    """One inward match → its replacement."""
    whole = m.group(0)
    if m["h_key"] is not None:
        # a handle the call did not make: it must never expand
        return f"ref:unknown/{m['h_key']}"
    if m["o_o"] is not None:
        key = _wall_key(table, "object", m["o_o"], {"space": m["o_s"], "id": m["o_o"]})
        return whole if key is None else f"ref:object/{key}{whole[m.end('o_o') - m.start():]}"
    if m["p_o"] is not None:
        key = _wall_key(table, "object", m["p_o"], {"space": m["p_s"], "id": m["p_o"]})
        return whole if key is None else f"ref:prop/{key}"
    if m["f_f"] is not None:
        key = _wall_key(table, "file", m["f_f"], {"space": m["f_s"], "id": m["f_f"]})
        return whole if key is None else f"ref:file/{key}"
    if m["s_s"] is not None or m["b_s"] is not None:
        sid = m["s_s"] or m["b_s"]
        key = _wall_key(table, "space", sid, {"id": sid})
        return whole if key is None else f"ref:space/{key}"
    if m["u_i"] is not None:
        key = _wall_key(table, "user", m["u_i"], {"id": m["u_i"]})
        return whole if key is None else f"ref:user/{key}"
    if m["v_o"] is not None:
        skey = _wall_key(table, "space", m["v_s"], {"id": m["v_s"]})
        okey = _wall_key(table, "object", m["v_o"], {"space": m["v_s"], "id": m["v_o"]})
        if skey is None or okey is None:
            return whole
        return f"ref:space/{skey}, object: ref:object/{okey}"
    # a bare object id: a handle with no space, until a link of the
    # call names one. Outward it is the bare id again (ADR-035 §5)
    key = _wall_key(table, "object", m["b_o"], {"space": None, "id": m["b_o"]})
    return whole if key is None else f"ref:object/{key}"


def _wall_map(value, f):
    """`f` over every string of a JSON value; keys and other values stay."""
    if isinstance(value, str):
        return f(value)
    if isinstance(value, list):
        return [_wall_map(v, f) for v in value]
    if isinstance(value, dict):
        return {k: _wall_map(v, f) for k, v in value.items()}
    return value


def _wall_parts(parts, f):
    """`f` over the text of text parts, tool_call args and tool_result
    content. Thinking parts are signed by their provider and file parts
    are bytes: both pass through as they are.
    """
    out = []
    for p in parts:
        t = p["type"]
        if t == "text":
            p = {**p, "text": f(p["text"])}
        elif t == "tool_call":
            p = {**p, "args": _wall_map(p.get("args"), f)}
        elif t == "tool_result":
            p = {**p, "content": _wall_map(p.get("content"), f)}
        out.append(p)
    return out


def _wall_in(table, messages, system):
    """The inward rewrite, in text order: the system text, then the
    messages. Returns (messages, system) for the adapter; the caller's
    values are not changed.
    """
    def f(text):
        if "any://" in text:
            table["foreign"].update(m.group(0) for m in _WALL_TYPED.finditer(text))
        if "bafy" not in text and "ref:" not in text and "any://u/" not in text:
            return text
        return _WALL_IN.sub(lambda m: _wall_handle(table, m), text)
    if isinstance(system, list):
        system = [f(s) if s else s for s in system]
    elif system:
        system = f(system)
    messages = [{**m, "parts": _wall_parts(m["parts"], f)} for m in messages]
    return messages, system


def _wall_out(table, reply):
    """The outward rewrite of a neutral Reply: each handle of this
    call's table becomes its link, a `#type` fragment dropped. A space
    handle becomes `any://s/<id>` as the target of a markdown link and
    the bare space id anywhere else. A handle the table does not hold
    becomes `ref:unknown/<key>` and is listed, as the model wrote it,
    in `unresolvedRefs`. A typed link written with keys where ids
    belong (`any://f/bow/WKo`) becomes the link of those keys. An
    object handle whose id the call showed only bare, in no link, is
    that bare id again; as the target of a markdown link or as a
    property handle it has no link to become, so it is listed as
    unresolved too.
    """
    unresolved = []

    def well(kind, seg):
        return _WELL_FORMED[kind].fullmatch(seg) is not None

    def typed(m):
        """A typed link of the reply. It changes only when the call's
        text did not carry it and a segment is a key of the table.
        """
        whole = m.group(0)
        if whole in table["foreign"]:
            return whole
        if m["l_one"] is not None:
            kind = "space" if m["l_one"] == "s" else "user"
            entry = None if well(kind, m["l_only"]) else table["keys"].get((kind, m["l_only"]))
            return whole if entry is None else f"any://{m['l_one']}/{entry['id']}"
        letter, seg, ident = m["l_kind"], m["l_space"], m["l_id"]
        space = None if well("space", seg) else table["keys"].get(("space", seg))
        if letter == "m":
            return whole if space is None else f"any://m/{space['id']}/{ident}"
        kind = "file" if letter == "f" else "object"
        if well(kind, ident):
            return whole if space is None else f"any://{letter}/{space['id']}/{ident}"
        entry = table["keys"].get((kind, ident))
        if entry is not None:
            # the key names the thing, and the thing knows its space; a
            # thing the call showed only as a bare id takes the space
            # the link names
            home = (entry["space"] or (space or {}).get("id")
                    or (seg if well("space", seg) else None))
            if home is not None:
                return f"any://{letter}/{home}/{entry['id']}"
        if space is None:
            return whole    # no key in it: a name or a sample, as written
        if whole not in unresolved:
            unresolved.append(whole)
        return f"ref:unknown/{ident}"

    def expand(m):
        if m["kind"] is None:
            return typed(m)
        kind, key = m["kind"], m["key"]
        entry = table["keys"].get(("object" if kind == "prop" else kind, key))
        if entry is None:
            written = f"ref:{kind}/{key}"
            if written not in unresolved:
                unresolved.append(written)
            return f"ref:unknown/{key}"
        if kind == "space":
            linked = m.string[max(0, m.start() - 2):m.start()] == "]("
            return f"any://s/{entry['id']}" if linked else entry["id"]
        if kind == "user":
            return f"any://u/{entry['id']}"
        if entry["space"] is None:
            # the call showed this id bare and in no link
            linked = m.string[max(0, m.start() - 2):m.start()] == "]("
            if kind == "object" and not linked:
                return entry["id"]
            written = f"ref:{kind}/{key}"
            if written not in unresolved:
                unresolved.append(written)
            return f"ref:unknown/{key}"
        letter = {"object": "o", "prop": "p", "file": "f"}[kind]
        return f"any://{letter}/{entry['space']}/{entry['id']}"

    def f(text):
        return _WALL_OUT.sub(expand, text) if "ref:" in text or "any://" in text else text
    reply = {**reply, "parts": _wall_parts(reply["parts"], f)}
    if unresolved:
        reply["unresolvedRefs"] = unresolved
    return reply


@span(kind="getter")  # noqa: F821 - guest global
def profile(config=None, tier=None):
    # ADR-005 §1.3
    """The resolved profile of a config → {profile, backend, model, traits}.

    `config` and `tier`: as in `chat`.

    The traits are the loop's budget inputs (`context_window`, `max_output`,
    `prompt_style`, `instructions_at`, `tool_mode`, `malformed_retries`).
    """
    prov, name, backend, traits = _resolve(config, tier)
    return {"profile": name, "backend": backend, "model": prov["model"],
            "traits": traits}


@span(kind="getter")  # noqa: F821 - guest global
def chat(messages, system="", tier=None, tools=None, max_tokens=None,
         tool_choice=None, config=None):
    # ADR-026 §5
    """One model call; returns the neutral Reply.

    `messages`: `[{"role": "user"|"assistant", "parts": [Part]}]` —
    Part is `{"type": "text", "text"}` for plain turns; `{"type":
    "file", "media_type", "data": <Blob | base64>, "name"?}` puts a
    file in the turn (image / pdf / text natively — a Blob from
    `any.file_content(...)["blob"]` / `http.get(...).blob` rides as its
    ref, the host puts the bytes on the wire; `read()` is
    the one-call form);
    `tool_call`/`tool_result`/`thinking` parts round-trip loop
    traffic. `system`: a text, or a list of texts cached as separate
    blocks (stable first; joined for providers without cache markers).
    `tier`: "codegen" (default, the strong model),
    "classify" (fast/cheap — one-off judgments) or "vision" (file
    reads). `config` picks the model instead: "default", a role, an id
    from `configs()`, or a `{provider, model, base_url, api_key_ref}`
    dict used as given and never saved (`derive()` makes one). Both:
    the call runs on `config` with the defaults of the role `tier` —
    `tier="classify", config="my-small"` runs it without reasoning. `tools`: `[{name,
    description, input_schema?}]`, empty for plain completions.
    `tool_choice`: "none" keeps `tools` on the wire but asks for text
    only — a conversation that ran with tools must keep sending them.
    `max_tokens` overrides the profile's output cap (lower it for
    small classify-style calls; a model that always reasons gets at
    least 2048 when thinking is off). Returns `{parts, stop:
    "done"|"tool"|"length", usage: {in, out, cacheRead, cacheWrite,
    cost: {usd, source: "provider"|"estimate"|"unknown"}}}`
    — `usage.missing: true` when the provider streamed no usage (the
    zeros are no count; `stream: false` on the tier row restores
    exact usage); a ≥400 provider status raises `LlmError(status,
    body_excerpt)`, a stream cut before its end `IncompleteReply`
    after the retries; a text file past 1 MiB on an openai-compat tier
    raises `FileTooLarge` before any call — send a slice of it.
    """
    if tool_choice not in (None, "none"):
        raise ValueError(f'tool_choice: "none" or absent, not {tool_choice!r}')
    prov, _name, backend, traits = _resolve(config, tier)
    if max_tokens:
        traits = {**traits, "max_output": max_tokens}
    adapter = ADAPTERS[prov["provider"]]()
    # ADR-035 §5: the wall. From here to `_wall_out` the text holds
    # handles; the span around this call records links only
    table = _wall_table()
    messages, system = _wall_in(table, messages, system)
    if isinstance(system, list):
        # system blocks survive only where they buy something: native
        # Anthropic with cache markers; everywhere else one joined text
        system = [p for p in system if p]
        if not (isinstance(adapter, AnthropicAdapter) and traits["cache"] == "markers"
                and traits["system_role"] == "native" and traits["tool_mode"] != "fenced"):
            system = "\n\n".join(system)
    messages, system, tools = _prepare(messages, system, tools or [], traits)
    req = adapter.build_request(messages, system, tools, prov["model"], traits)
    if tool_choice and req.get("tools"):   # no tools on the wire: nothing to choose
        req["tool_choice"] = adapter.TOOL_CHOICE_NONE
        if backend == "anyai":
            # to the local proxy "none" is a tool-less call, and that with
            # search options is a web search (see build_request)
            req.pop("web_search_options", None)
    req.update(traits["sampling"])
    be = BACKENDS[backend]
    req = be.get("finish", lambda r, _t: r)(req, traits)
    # the tier row's `stream` wins over the backend's default; an
    # `options.stream` flips the body field and the host follows it
    req["stream"] = bool(prov.get("stream", be.get("stream", True)))
    if req["stream"] and adapter.STREAM_OPTIONS:
        req.setdefault("stream_options", dict(adapter.STREAM_OPTIONS))
    req.update(prov.get("options") or {})
    stream = bool(req.get("stream"))
    if not stream:
        req.pop("stream_options", None)
    timeout = _timeout_of(prov, be)
    payload = {"url": prov["base_url"].rstrip("/") + be["path"],
               "headers": dict(be.get("headers", {})), "json": req,
               "stream": stream, "timeout": timeout if stream else timeout["total"]}
    cred = _credential(prov, backend)
    if cred:
        payload["credential"] = cred
    fold = lambda body: _fold(adapter, body, stream)  # noqa: E731
    # an `off` the row's own `options` spell is the row's word: sent as is;
    # a request that names no reasoning has no softer step to take
    if traits["thinking"] == "off" and set(_OFF_KEYS) & set(req) \
            and not set(_OFF_KEYS) & set(prov.get("options") or {}):
        raw = _post_off(payload, fold, (backend, prov["model"]))
    else:
        raw = _post(payload, fold)
    raw = be.get("normalize", lambda r: r)(raw)
    reply = _lift(adapter.parse_response(raw), traits, text_only=tool_choice == "none")
    reply["usage"]["cost"] = _cost_of(raw, reply["usage"], backend, req, prov["base_url"])
    return _wall_out(table, reply)


def _fold(adapter, body, stream):
    """A 200 body → the provider's JSON: a JSON body as-is (a server
    that ignores `stream` answers JSON — one reader either way), SSE
    text through the adapter's fold; anything else is incomplete.
    """
    if body.lstrip().startswith("{"):
        try:
            raw = json.loads(body)
        except ValueError as e:
            raise IncompleteReply(f"unparseable JSON body ({e}) after {len(body)} chars") from None
        return adapter.check(raw) if hasattr(adapter, "check") else raw
    if stream and body.strip():
        return adapter.parse_stream(body)
    raise IncompleteReply("empty body" if not body.strip()
                          else f"non-JSON body: {body[:_EXCERPT]!r}")


def _timeout_of(prov, be):
    """A tier row's `timeout` as the `{idle, total}` the host takes:
    a plain number (the ADR-002 whole-request spelling) is the total,
    an object overrides the defaults key by key, absent = defaults
    (the backend's `timeout` is its default total).
    """
    base = {**_TIMEOUT, "total": be.get("timeout", _TIMEOUT["total"])}
    t = prov.get("timeout")
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return {**base, "total": t}
    return {**base, **(t or {})}


def _retry_after(resp):
    """`retry-after` in whole seconds (the host lowercases header
    names), capped; None when absent or not a number (an HTTP date).
    """
    try:
        return min(int((resp.get("headers") or {}).get("retry-after")), _RETRY_AFTER_CAP_S)
    except (TypeError, ValueError):
        return None


# the host's total-deadline failure (broker `http.post`, ADR-002 §1):
# the provider generated for the whole `total` — a retry would cost
# the same again (3 × 900 s is past every run deadline), so it is the
# one URLError that is not retried
_TOTAL_TIMEOUT_MARK = "exceeded the total timeout"


def _transient(status):
    return status == 429 or status >= 500


def _post(payload, fold):
    """The provider call with a bounded retry (ADR-005 §1.6, BOB-148),
    returning the FOLDED provider JSON — the fold runs inside the loop
    so what it learns can be retried.

    Retried: a transport failure (`URLError` — DNS, connection reset,
    a stalled read; NOT the total-deadline failure), a transient
    provider status (429, 5xx incl. 529 overloaded), and the same
    statuses arriving as a mid-stream `error` event under a 200, and an
    incomplete body (a stream cut before its terminator, an empty
    200). Not retried: any other 4xx, and any other effect failure (a
    denied capability, a missing secret, a mock miss). Each attempt is
    its own `http.post` record and the wait crosses the boundary as a
    `sleep` effect, so the trace shows every attempt and replay never
    waits. The last failure raises unchanged.
    """
    attempt = 0
    while True:
        try:
            resp = effect("http.post", payload)  # noqa: F821 - guest global
        except EffectError as e:  # noqa: F821 - guest global
            retry = str(e).startswith("URLError") and _TOTAL_TIMEOUT_MARK not in str(e)
            if not retry or attempt >= len(_RETRY_DELAYS_S):
                raise
            wait = _RETRY_DELAYS_S[attempt]
        else:
            status = resp["status"]
            if status >= 400:
                if not _transient(status) or attempt >= len(_RETRY_DELAYS_S):
                    raise LlmError(status, resp["body"][:_EXCERPT])
                wait = _retry_after(resp) or _RETRY_DELAYS_S[attempt]
            else:
                try:
                    return fold(resp["body"])
                except LlmError as e:
                    if not _transient(e.status) or attempt >= len(_RETRY_DELAYS_S):
                        raise
                    wait = _RETRY_DELAYS_S[attempt]
        effect("sleep", {"seconds": wait})  # noqa: F821 - guest global
        attempt += 1


@span(kind="getter")  # noqa: F821 - guest global
def read(file, prompt, tier="vision", system="", max_tokens=None, space=None,
         config=None):
    # ADR-020 §5
    """Ask the model about ONE file and return its answer text.

    `file`: an `any://f/<spaceId>/<fileId>` URI (the `[attachment …]`
    line of a chat message — pass it verbatim), a bare fileId with
    `space=`, a Blob (`http.get(url).blob`), or a `{mime|media_type,
    blob | data: <base64>, name?}` dict (`any.file_content(...)`'s
    result). Natively readable:
    images (png/jpeg/gif/webp), text, and PDF on a backend whose wire
    carries documents (Anthropic, OpenAI, Gemini, any model via
    OpenRouter — the `pdf_input` trait); anything else raises `UnsupportedMedia`
    before any call — convert to text first, or route the read to a
    tier whose backend can. A text file past 1 MiB on an openai-compat
    tier raises `FileTooLarge` before any call: read a slice of it
    (`blob.of(...).text()[:N]`) and pass that as text instead.
    `prompt` is the question; `system` optional; `config` as in `chat`. Returns the reply's
    text (str). Bytes cross the wire once per read — re-read rather
    than keeping files in the conversation.
    """
    if isinstance(file, str):
        any_ = use("any@v1")  # noqa: F821 - guest global
        if not file.startswith("any://f/") and not space:
            raise TypeError("a bare fileId needs space=; or pass the any://f/ URI")
        file = any_.file_content(space, file) if space else any_.file_content(file)
    if isinstance(file, Blob):  # noqa: F821 - guest global
        file = {"mime": file.mime, "blob": file}
    part = {"type": "file",
            "media_type": file.get("media_type") or file.get("mime"),
            "data": file["blob"] if file.get("blob") is not None else file["data"]}
    if file.get("name"):
        part["name"] = file["name"]
    reply = chat([{"role": "user", "parts": [part, {"type": "text", "text": prompt}]}],
                 system=system, tier=tier, max_tokens=max_tokens, config=config)
    return "\n".join(p["text"] for p in reply["parts"] if p["type"] == "text")


# --- JSON out of a reply (ADR-005 §1.8) --------------------------------------

class NoValues(ValueError):
    """`json_values` accepted nothing and the reply is no empty answer.
    `rejected`: why each `{` was refused.
    """

    def __init__(self, text, rejected):
        self.rejected = rejected
        why = f"{len(rejected)} rejected, first: {rejected[0]}" if rejected else "no JSON object"
        super().__init__(f"no usable item in the reply ({why}): {text[:200]!r}")


def _refuse_constant(name):
    raise ValueError(f"{name} is not JSON")


# raw newlines and tabs inside a string are accepted (models emit them)
_REPLY_JSON = json.JSONDecoder(strict=False, parse_constant=_refuse_constant)
# a legal escape (kept), or a lone backslash (dropped)
_ESCAPE = re.compile(r'\\(["\\/bfnrt]|u[0-9a-fA-F]{4})?')
_FENCED = re.compile(r"```\w*\s*(.*?)\s*```", re.S)


# In the wasm kernel the json parser does not raise RecursionError on deep
# nesting: it overruns the stack and traps the run. Refuse before decoding.
_MAX_NESTING = 100
_NESTING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[\[\]{}]', re.S)


def _check_nesting(text, i):
    depth = 0
    for m in _NESTING.finditer(text, i):
        if m.group() in ("{", "["):
            depth += 1
            if depth > _MAX_NESTING:
                raise ValueError(f"nested deeper than {_MAX_NESTING}")
        elif m.group() in ("}", "]"):
            depth -= 1
            if depth == 0:
                return


def json_values(text, accept, empty=("NONE", "null", "[]")):
    # ADR-005 §1.8
    """Read the JSON objects out of a model reply → `(values, rejected)`.

    `values`: the objects that `accept` takes, in reply order.
    `accept(obj)` raises `Rejected` (of `rejected@v1`) when `obj` is not
    the wanted item — a function of `schemas@v1`, or your own; any other
    exception is a bug in it and is not caught. Prose, code fences, and
    an array or an object around the items are skipped. `rejected`: one
    message per `{` that did not decode or was not accepted. Raises
    `NoValues` when nothing was accepted, unless the whole reply is one
    of `empty`. For ONE object take `values[0]`, the first that fits.
    """
    # loaded here: a chat must not depend on a program it does not need
    Rejected = use("rejected@v1").Rejected  # noqa: F821 - guest global
    source = _ESCAPE.sub(lambda m: m.group(0) if m.group(1) else "", text)
    values, rejected, i = [], [], source.find("{")
    while i != -1:
        try:
            _check_nesting(source, i)
            obj, end = _REPLY_JSON.raw_decode(source, i)
        except ValueError as e:      # the decoder's only: accept is outside
            rejected.append(str(e))
            i = source.find("{", i + 1)
            continue
        try:
            accept(obj)
        except Rejected as e:
            rejected.append(str(e))
            end = i + 1
        else:
            values.append(obj)
        i = source.find("{", end)
    if not values:
        bare = text.strip()
        fenced = _FENCED.fullmatch(bare)
        bare = (fenced.group(1) if fenced else bare).rstrip(".").lower()
        if bare not in {e.lower() for e in empty}:
            raise NoValues(text, rejected)
    return values, rejected


# --- Judge (ADR-030): typed questions over a state ---------------------------
# A second call shape beside `chat`: noul / choice / score questions,
# answered with probabilities. Its wires are their own table, keyed by
# the judge tier's `provider`; an absent tier raises, never emulated.

class JudgeUnavailable(Exception):
    """No judge tier configured (ADR-030 §3) — `judge()` never falls
    back to a chat model; the caller keeps its regular path.
    """


_JUDGE_TIMEOUT_S = 30
_CHOICE_MAX = 255
_SCORE_LEVELS = (2, 10)


def _check_questions(questions):
    """ADR-030 §1: a malformed question fails here, before any call."""
    if not isinstance(questions, dict) or not questions:
        raise ValueError("questions must be a non-empty {id: Question} dict")
    for qid, q in questions.items():
        where = f"question {qid!r}"
        if not isinstance(q, dict) or q.get("type") not in ("noul", "choice", "score"):
            raise ValueError(f"{where}: type must be noul, choice or score")
        if q.get("instructions") in (None, ""):
            raise ValueError(f"{where}: instructions are required")
        crit = q.get("criteria")
        if q["type"] == "noul":
            if crit is not None and (not isinstance(crit, dict)
                                     or set(crit) - {"true", "false"}):
                raise ValueError(f"{where}: noul criteria are {{'true': …, 'false': …}}")
        elif q["type"] == "choice":
            if not isinstance(crit, dict) or not 1 <= len(crit) <= _CHOICE_MAX:
                raise ValueError(f"{where}: choice criteria are 1..{_CHOICE_MAX} "
                                 "{option: description | None}")
        elif not isinstance(crit, list) or not _SCORE_LEVELS[0] <= len(crit) <= _SCORE_LEVELS[1]:
            raise ValueError(f"{where}: score criteria are {_SCORE_LEVELS[0]}.."
                             f"{_SCORE_LEVELS[1]} ordered levels")


def _typesafe_request(state, questions, prov):
    req = {"model": prov["model"], "state": state, "questions": questions}
    req.update(prov.get("options") or {})
    return req


def _typesafe_headers(prov):
    # 262k context instead of 64k — slower and less accurate (ADR-030 §2)
    return {"TypeSafe-Danger-Zone-Long-Context": "true"} if prov.get("long_context") else {}


def _typesafe_normalize(raw):
    u = raw.get("usage") or {}
    return {"answers": raw.get("answers") or {}, "model": raw.get("model"),
            "usage": {"in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0)}}


JUDGES = {
    "typesafe": {"path": "/v1/systemone",
                 "credential": {**_BEARER, "label": "TypeSafe API key",
                                "help": "https://console.typesafe.ai"},
                 "request": _typesafe_request, "headers": _typesafe_headers,
                 "normalize": _typesafe_normalize},
}


def _judge_row(tier):
    """The judge tier row, or None when the space has none (ADR-030 §3:
    unseeded — no credential card for a feature nobody turned on).
    """
    try:
        prov = effect("config.get", {"key": f"llm.tier.{tier}"})["value"]  # noqa: F821
    except EffectError as e:  # noqa: F821 - guest global
        if str(e).startswith("ConfigError: no config value"):
            return None
        raise
    if prov.get("provider") not in JUDGES:
        raise ConfigError(f"llm.tier.{tier}: {prov.get('provider')!r} is not a judge wire "
                          f"({', '.join(JUDGES)})")
    return prov


def _judge_credential(prov, wire):
    ref = prov.get("api_key_ref")
    if not ref:
        return None
    spec = JUDGES[wire]["credential"]
    cred = {"ref": ref, "header": spec["header"],
            "about": {"label": spec["label"], "hosts": [_host(prov["base_url"])],
                      "help": spec.get("help")}}
    if spec.get("prefix"):
        cred["prefix"] = spec["prefix"]
    return cred


@span(kind="getter")  # noqa: F821 - guest global
def judge_available(tier="judge"):
    # ADR-030 §3
    """True when a judge model (Jev) is configured; no call is made.

    Check before fanning out: when True, judge every item with many
    questions per call; when False, keep the regular
    `chat(tier="classify")` path. A configured tier whose key is
    missing still counts — the first call asks for the key.
    """
    return _judge_row(tier) is not None


@span(kind="getter")  # noqa: F821 - guest global
def judge(state, questions, tier="judge"):
    # ADR-030
    """Typed questions about a state → calibrated answers, no text.

    `state`: the content judged (str, or a JSON dict/list — a chat log,
    a record; point questions at fields by name in backticks).
    `questions`: `{id: Question}` — ask everything that shares a state in
    ONE call. Question is `{"type": "noul", "instructions", "criteria"?:
    {"true", "false"}}` (yes/no), `{"type": "choice", "instructions",
    "criteria": {option: description | None}}` (1..255 options) or
    `{"type": "score", "instructions", "criteria": [level, …]}` (2..10
    ordered levels). Returns `{answers: {id: Answer}, model, usage: {in,
    out}}` — Answer `{type: "noul", noul: P(yes)}`, `{type: "choice",
    choice, probabilities, confidence}`, `{type: "score", score,
    probabilities, legend, confidence}`. Needs a judge model: check
    `judge_available()` first — with none this raises `JudgeUnavailable`
    (no chat fallback; keep your `classify` path). An answer is advice:
    never use it as a security check (the state can steer it). A
    malformed question raises `ValueError` before any call.
    """
    _check_questions(questions)
    prov = _judge_row(tier)
    if prov is None:
        raise JudgeUnavailable(f"no llm.tier.{tier} row — check judge_available() and "
                               "keep the regular chat(tier='classify') path")
    wire = JUDGES[prov["provider"]]
    payload = {"url": prov["base_url"].rstrip("/") + wire["path"],
               "headers": wire["headers"](prov),
               "json": wire["request"](state, questions, prov),
               "stream": False, "timeout": prov.get("timeout", _JUDGE_TIMEOUT_S)}
    cred = _judge_credential(prov, prov["provider"])
    if cred:
        payload["credential"] = cred
    raw = _post(payload, lambda body: _fold(None, body, False))
    return wire["normalize"](raw)
