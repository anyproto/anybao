//! `anyrt trace show` — the human-side trace render (ADR-006 §1's
//! "debug view"). v3 traces carry ONE host cell per run; semantics ride
//! spans: a turn is an `llm.chat` span, a model cell is a `cell` span.
//!
//! The render is a skim view: clipped lines are locators, `#seq` is the
//! drill-down key (`--seq N` dumps one record, blob-resolved). Errors
//! are never clipped — when a run went wrong, the error text is the
//! payload. `--full` lifts every other clip.

use crate::replay::resolve_blobs;
use crate::tracestore::{resolve_record, TraceStore};
use serde_json::{json, Value};
use std::collections::BTreeMap;

#[derive(Default)]
pub struct ShowOpts {
    pub full: bool,
    pub system: bool,
    pub boot: bool,
}

struct Limits {
    user: usize,
    assistant: usize,
    effect: usize,
    code_lines: usize,
    result: usize,
}

impl Limits {
    fn new(full: bool) -> Self {
        if full {
            Limits {
                user: usize::MAX,
                assistant: usize::MAX,
                effect: usize::MAX,
                code_lines: usize::MAX,
                result: usize::MAX,
            }
        } else {
            Limits {
                user: 200,
                assistant: 300,
                effect: 200,
                code_lines: 20,
                result: 500,
            }
        }
    }
}

fn s(v: &Value) -> String {
    v.as_str()
        .map(str::to_string)
        .unwrap_or_else(|| v.to_string())
}

fn clip(text: &str, limit: usize) -> String {
    let t = text.trim();
    if t.chars().count() <= limit {
        t.into()
    } else {
        let cut: String = t.chars().take(limit).collect();
        format!("{cut}…")
    }
}

/// Clip for skim-view CONTENT: the tail is a locator, not just an
/// ellipsis — how much is hidden and that --full lifts it (dev C1).
/// Plain `clip` stays for identifiers (titles, hashes) where the
/// locator would be noise.
fn clip_loc(text: &str, limit: usize) -> String {
    let t = text.trim();
    let n = t.chars().count();
    if n <= limit {
        t.into()
    } else {
        let cut: String = t.chars().take(limit).collect();
        format!("{cut}… (+{} chars — --full)", n - limit)
    }
}

/// Indent a multi-line block, clipping to `max_lines`.
fn indent_block(text: &str, pad: &str, max_lines: usize) -> String {
    let lines: Vec<&str> = text.lines().collect();
    let shown = lines.len().min(max_lines);
    let mut out: Vec<String> = lines[..shown].iter().map(|l| format!("{pad}{l}")).collect();
    if lines.len() > shown {
        out.push(format!(
            "{pad}… (+{} more lines — --full)",
            lines.len() - shown
        ));
    }
    out.join("\n")
}

/// Pair span begin/end records by id (end may be missing on a trap).
/// A model tool call's span: `cell` (run_cell) — it carries the
/// tool-use id in `input.cell`.
fn is_cell_span(r: &Value) -> bool {
    r["name"] == "cell"
}

fn cell_spans(records: &[Value]) -> Vec<(&Value, Option<&Value>)> {
    spans_of(records, "cell")
}

fn spans_of<'a>(records: &'a [Value], name: &str) -> Vec<(&'a Value, Option<&'a Value>)> {
    let mut out = Vec::new();
    for r in records {
        if r["kind"] == "span" && r["phase"] == "begin" && r["name"] == name {
            let id = &r["span"];
            let end = records
                .iter()
                .find(|e| e["kind"] == "span" && e["phase"] == "end" && &e["span"] == id);
            out.push((r, end));
        }
    }
    out
}

fn between(records: &[Value], from_seq: i64, to_seq: i64) -> Vec<&Value> {
    records
        .iter()
        .filter(|r| {
            let seq = r["seq"].as_i64().unwrap_or(-1);
            seq > from_seq && seq < to_seq
        })
        .collect()
}

/// URL → its meaningful tail: strip scheme+host, stub CID-ish segments.
fn short_path(url: &str) -> String {
    let path = url
        .splitn(4, '/')
        .nth(3)
        .map(|p| format!("/{p}"))
        .unwrap_or_else(|| url.to_string());
    path.split('/')
        .map(|seg| {
            if seg.len() > 24 && seg.starts_with("bafy") {
                format!("{}…", &seg[..8])
            } else {
                seg.to_string()
            }
        })
        .collect::<Vec<_>>()
        .join("/")
}

/// Pretty-print a JSON Value as an indented block (--full). Unbounded —
/// --full means "show everything", so no line cap.
fn pretty_json(v: &Value, pad: &str) -> String {
    let text = serde_json::to_string_pretty(v).unwrap_or_else(|_| v.to_string());
    indent_block(&text, pad, usize::MAX)
}

/// Pretty-print a string that may hold JSON (an http body): parsed +
/// indented when it's JSON, indented raw otherwise.
fn pretty_body(raw: &str, pad: &str) -> String {
    match serde_json::from_str::<Value>(raw) {
        Ok(v) => pretty_json(&v, pad),
        Err(_) => indent_block(raw, pad, usize::MAX),
    }
}

/// Binary payloads elided for the eye (ADR-020 §6): a raw blob ref
/// (ADR-026 §7) renders as `<blob mime N bytes sha256:…>`; a base64
/// `data` string next to a `media_type` (a File part / provider source
/// block) as `<base64 N bytes mime>`. `--seq N` bypasses this.
fn elide_binary(v: &Value) -> Value {
    match v {
        Value::Object(_) if crate::blob::is_raw_ref(v) => Value::String(blob_marker(v)),
        Value::Object(m) => {
            let mut out = serde_json::Map::new();
            let mime = m.get("media_type").and_then(|x| x.as_str());
            for (k, x) in m {
                if k == "data" && mime.is_some() && x.as_str().is_some_and(|d| d.len() > 256) {
                    out.insert(
                        k.clone(),
                        Value::String(base64_marker(x.as_str().unwrap(), mime)),
                    );
                } else {
                    out.insert(k.clone(), elide_binary(x));
                }
            }
            Value::Object(out)
        }
        Value::Array(a) => Value::Array(a.iter().map(elide_binary).collect()),
        _ => v.clone(),
    }
}

/// `<blob image/jpeg 563619 bytes sha256:…>` — the one line a raw ref
/// ever renders as (ADR-026 §7).
pub fn blob_marker(r: &Value) -> String {
    format!(
        "<blob {} {} bytes {}>",
        s(&r["mime"]),
        r["bytes"],
        clip(&s(&r["__blob"]), 23)
    )
}

fn base64_marker(b64: &str, mime: Option<&str>) -> String {
    let n = b64.len() / 4 * 3 - b64.bytes().rev().take(2).filter(|b| *b == b'=').count();
    format!(
        "<base64 {n} bytes{}>",
        mime.map(|m| format!(" {m}")).unwrap_or_default()
    )
}

/// One effect, rendered semantically — the wire body is noise unless
/// something went wrong (errors always render in full) or --full asks.
/// Under --full the body is pretty-printed as an indented block.
fn effect_line(r: &Value, limit: usize, pad: &str) -> String {
    let name = s(&r["effect"]);
    let class = s(&r["meta"]["class"]);
    let dur = r["meta"]["durMs"].as_i64().unwrap_or(0);
    // `*` = a mutation that executed; `≈` = served from a mock (ADR-028
    // §6 — a mocked mutation did NOT execute, so it is never `*`; `~`
    // is the facade-span marker)
    let mocked = r["meta"]["mocked"] == true;
    let mark = if mocked {
        "≈"
    } else if class == "mutate" {
        "*"
    } else {
        " "
    };
    let head = format!("{pad}{mark} #{}", r["seq"]);
    let full = limit == usize::MAX;
    // executed live inside a mock's mockable set: the traceDiff row
    let tail = if r["meta"]["mock"]["unmatched"] == true {
        " [unmocked]"
    } else {
        ""
    };

    if !r["error"].is_null() {
        return format!("{head} {name} [{class}, {dur}ms] !! {}{tail}", r["error"]);
    }
    if let Some(rest) = name.strip_prefix("http.") {
        let path = short_path(r["input"]["url"].as_str().unwrap_or("?"));
        let status = r["output"]["status"].as_i64().unwrap_or(0);
        let mut line = format!("{head} {} {path} → {status} ({dur}ms)", rest.to_uppercase());
        let body = if crate::blob::is_raw_ref(&r["output"]["body"]) {
            blob_marker(&r["output"]["body"])
        } else {
            s(&r["output"]["body"])
        };
        if full {
            // request first (the query/filter/body you sent), then response
            let label = format!("{pad}    ");
            let inner = format!("{pad}      ");
            let req = &r["input"]["json"];
            if !req.is_null() {
                line.push_str(&format!(
                    "\n{label}req:\n{}",
                    pretty_json(&elide_binary(req), &inner)
                ));
            }
            if !body.is_empty() {
                line.push_str(&format!("\n{label}resp:\n{}", pretty_body(&body, &inner)));
            }
        } else if status >= 400 {
            line.push_str(&format!(" {body}"));
        }
        return format!("{line}{tail}");
    }
    if name == "module.resolve" {
        return format!(
            "{head} use {} ({}){tail}",
            s(&r["input"]["spec"]),
            s(&r["output"]["cache"])
        );
    }
    if name == "kernel.boot" {
        return format!(
            "{head} kernel.boot (schema {}, kernel {}){tail}",
            r["output"]["trace_schema"],
            clip(&s(&r["output"]["kernel_sha256"]), 12)
        );
    }
    let output = elide_binary(&r["output"]);
    if full {
        return format!(
            "{head} {name} [{class}, {dur}ms]{tail} ->\n{}",
            pretty_json(&output, &format!("{pad}    "))
        );
    }
    format!(
        "{head} {name} [{class}, {dur}ms] -> {}{tail}",
        clip_loc(&output.to_string(), limit)
    )
}

// --- wire normalization (ADR-005 §1.5) ---------------------------------------
// The view renders ONE shape — content blocks (text / tool_use /
// tool_result / thinking), `stop_reason`, `usage.input_tokens…`. An
// OpenAI-compatible exchange (`…/chat/completions`) is mapped onto it at
// the three access points below, so every renderer, `trace ls` title
// and `--stats` read the same for every backend.

fn is_openai_wire(input: &Value) -> bool {
    input["url"]
        .as_str()
        .map(|u| u.ends_with("/chat/completions"))
        .unwrap_or(false)
}

/// OpenAI's other wire, `…/v1/responses` (ADR-005 §1.9).
fn is_responses_wire(input: &Value) -> bool {
    input["url"]
        .as_str()
        .map(|u| u.ends_with("/v1/responses"))
        .unwrap_or(false)
}

/// A provider request (an http effect's `input`) in the view's shape.
fn view_request_of(input: &Value) -> Value {
    if is_openai_wire(input) {
        openai_request_to_blocks(&input["json"])
    } else if is_responses_wire(input) {
        responses_request_to_blocks(&input["json"])
    } else {
        input["json"].clone()
    }
}

/// A provider response body in the view's shape.
fn view_response_of(input: &Value, body: Value) -> Value {
    if is_openai_wire(input) {
        openai_response_to_blocks(&body)
    } else if is_responses_wire(input) {
        responses_response_to_blocks(&body)
    } else {
        body
    }
}

fn openai_tool_use(tc: &Value) -> Value {
    let raw = tc["function"]["arguments"].as_str().unwrap_or("");
    let input = serde_json::from_str::<Value>(raw).unwrap_or_else(|_| json!({"raw": raw}));
    json!({"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"], "input": input})
}

fn openai_content_blocks(content: &Value) -> Vec<Value> {
    match content {
        Value::String(t) if !t.is_empty() => vec![json!({"type": "text", "text": t})],
        Value::Array(parts) => parts
            .iter()
            .map(|p| match p["type"].as_str() {
                Some("text") => json!({"type": "text", "text": p["text"]}),
                Some("image_url") => json!({"type": "image"}),
                Some(other) => json!({"type": other}),
                None => json!({"type": "text", "text": s(p)}),
            })
            .collect(),
        _ => Vec::new(),
    }
}

fn openai_request_to_blocks(req: &Value) -> Value {
    let mut out = json!({"model": req["model"]});
    let mut msgs: Vec<Value> = Vec::new();
    let empty = Vec::new();
    for m in req["messages"].as_array().unwrap_or(&empty) {
        match m["role"].as_str().unwrap_or("") {
            "system" => {
                let text = openai_content_blocks(&m["content"])
                    .iter()
                    .filter_map(|b| b["text"].as_str().map(str::to_string))
                    .collect::<Vec<_>>()
                    .join("\n");
                out["system"] = Value::String(text);
            }
            "tool" => {
                // consecutive tool messages are ONE neutral user message
                // holding N tool_result blocks — restore that count
                let block = json!({"type": "tool_result", "tool_use_id": m["tool_call_id"],
                                   "content": m["content"]});
                match msgs.last_mut() {
                    Some(last) if last["role"] == "user" && last["_tool"] == true => {
                        last["content"].as_array_mut().unwrap().push(block);
                    }
                    _ => msgs.push(json!({"role": "user", "content": [block], "_tool": true})),
                }
            }
            role => {
                let mut blocks = Vec::new();
                if let Some(t) = m["reasoning_content"].as_str() {
                    if !t.is_empty() {
                        blocks.push(json!({"type": "thinking", "thinking": t}));
                    }
                }
                blocks.extend(openai_content_blocks(&m["content"]));
                for tc in m["tool_calls"].as_array().unwrap_or(&empty) {
                    blocks.push(openai_tool_use(tc));
                }
                msgs.push(json!({"role": role, "content": blocks}));
            }
        }
    }
    for m in &mut msgs {
        if let Some(o) = m.as_object_mut() {
            o.remove("_tool");
        }
    }
    out["messages"] = Value::Array(msgs);
    if let Some(tools) = req["tools"].as_array() {
        out["tools"] = Value::Array(
            tools
                .iter()
                .map(|t| {
                    json!({"name": t["function"]["name"],
                           "description": t["function"]["description"],
                           "input_schema": t["function"]["parameters"]})
                })
                .collect(),
        );
    }
    out
}

fn openai_response_to_blocks(resp: &Value) -> Value {
    let choice = &resp["choices"][0];
    let msg = &choice["message"];
    let mut blocks = Vec::new();
    let think = msg["reasoning_content"]
        .as_str()
        .or_else(|| msg["reasoning"].as_str())
        .unwrap_or("");
    if !think.is_empty() {
        blocks.push(json!({"type": "thinking", "thinking": think}));
    }
    blocks.extend(openai_content_blocks(&msg["content"]));
    let empty = Vec::new();
    for tc in msg["tool_calls"].as_array().unwrap_or(&empty) {
        blocks.push(openai_tool_use(tc));
    }
    let stop = match choice["finish_reason"].as_str() {
        Some("tool_calls") => "tool_use",
        Some("length") => "max_tokens",
        Some(_) => "end_turn",
        None => "?",
    };
    let u = &resp["usage"];
    let cached = u["prompt_tokens_details"]["cached_tokens"]
        .as_i64()
        .or_else(|| u["prompt_cache_hit_tokens"].as_i64())
        .unwrap_or(0);
    json!({
        "model": resp["model"],
        "content": blocks,
        "stop_reason": stop,
        "usage": {
            // `prompt_tokens` INCLUDES the cached part; the view's `in` is
            // the uncached prompt, as on the Anthropic wire and in the
            // guest's Reply (ADR-005 §1) — never counted twice with cacheRead
            "input_tokens": (u["prompt_tokens"].as_i64().unwrap_or(0) - cached).max(0),
            "output_tokens": u["completion_tokens"].as_i64().unwrap_or(0),
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": 0,
        },
    })
}

/// One Responses item → (role, blocks).
fn responses_item_to_blocks(item: &Value) -> (String, Vec<Value>) {
    let texts = |list: &Value, key: &str| -> String {
        list.as_array()
            .map(|a| a.iter().filter_map(|t| t[key].as_str()).collect::<String>())
            .unwrap_or_default()
    };
    match item["type"].as_str().unwrap_or("") {
        "reasoning" => {
            let think = texts(&item["summary"], "text");
            let blocks = if think.is_empty() {
                Vec::new() // encrypted: nothing to read
            } else {
                vec![json!({"type": "thinking", "thinking": think})]
            };
            ("assistant".into(), blocks)
        }
        "function_call" => {
            let raw = item["arguments"].as_str().unwrap_or("");
            let input = serde_json::from_str::<Value>(raw).unwrap_or_else(|_| json!({"raw": raw}));
            let block = json!({"type": "tool_use", "id": item["call_id"],
                               "name": item["name"], "input": input});
            ("assistant".into(), vec![block])
        }
        "function_call_output" => {
            let block = json!({"type": "tool_result", "tool_use_id": item["call_id"],
                               "content": item["output"]});
            ("user".into(), vec![block])
        }
        _ => {
            let blocks = match &item["content"] {
                Value::String(t) if !t.is_empty() => vec![json!({"type": "text", "text": t})],
                Value::Array(parts) => parts
                    .iter()
                    .map(|p| match p["type"].as_str().unwrap_or("") {
                        "input_text" | "output_text" => json!({"type": "text", "text": p["text"]}),
                        "refusal" => json!({"type": "text", "text": p["refusal"]}),
                        "input_image" => json!({"type": "image"}),
                        other => json!({"type": other}),
                    })
                    .collect(),
                _ => Vec::new(),
            };
            (s(&item["role"]), blocks)
        }
    }
}

fn responses_request_to_blocks(req: &Value) -> Value {
    let mut out = json!({"model": req["model"]});
    let mut msgs: Vec<Value> = Vec::new();
    let mut prev = "";
    for item in req["input"].as_array().unwrap_or(&Vec::new()) {
        let (role, blocks) = responses_item_to_blocks(item);
        if role == "developer" {
            out["system"] = blocks.first().map_or(json!(""), |b| b["text"].clone());
            continue;
        }
        // one neutral message is several items: the assistant's in a row,
        // and tool results in a row
        let kind = match item["type"].as_str() {
            Some("function_call_output") => "result",
            _ if role == "assistant" => "assistant",
            _ => "message",
        };
        match msgs.last_mut() {
            Some(last) if kind == prev && kind != "message" => {
                last["content"].as_array_mut().unwrap().extend(blocks);
            }
            _ => msgs.push(json!({"role": role, "content": blocks})),
        }
        prev = kind;
    }
    out["messages"] = Value::Array(msgs);
    if let Some(tools) = req["tools"].as_array() {
        out["tools"] = tools
            .iter()
            .map(|t| {
                json!({"name": t["name"], "description": t["description"],
                       "input_schema": t["parameters"]})
            })
            .collect();
    }
    out
}

fn responses_response_to_blocks(resp: &Value) -> Value {
    let empty = Vec::new();
    let items = resp["output"].as_array().unwrap_or(&empty);
    let blocks: Vec<Value> = items
        .iter()
        .flat_map(|i| responses_item_to_blocks(i).1)
        .collect();
    let stop = match resp["status"].as_str() {
        Some("incomplete") => "max_tokens",
        Some("completed") if items.iter().any(|i| i["type"] == "function_call") => "tool_use",
        Some("completed") => "end_turn",
        _ => "?",
    };
    let u = &resp["usage"];
    let n = |v: &Value| v.as_i64().unwrap_or(0);
    let cached = n(&u["input_tokens_details"]["cached_tokens"]);
    let written = n(&u["input_tokens_details"]["cache_write_tokens"]);
    json!({
        "model": resp["model"],
        "content": blocks,
        "stop_reason": stop,
        "usage": {
            "input_tokens": (n(&u["input_tokens"]) - cached - written).max(0),
            "output_tokens": n(&u["output_tokens"]),
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": written,
        },
    })
}

/// The llm exchange inside an llm.chat span: (request messages,
/// response body) from its inner provider http call, in the view's
/// shape whatever the wire. The LAST http call is the one that
/// answered (earlier ones are retried failures, BOB-148). A streamed
/// call recorded SSE text, not the provider's JSON (BOB-149): then the
/// neutral Reply on the span's end record is the readable copy.
fn llm_exchange(inner: &[&Value], end: Option<&Value>) -> Option<(Value, Value)> {
    let post = inner
        .iter()
        .rfind(|r| r["kind"] == "effect" && s(&r["effect"]).starts_with("http."))?;
    let req = view_request_of(&post["input"]);
    if let Some(body) = post["output"]["body"].as_str() {
        if let Ok(parsed) = serde_json::from_str::<Value>(body) {
            return Some((req, view_response_of(&post["input"], parsed)));
        }
    }
    let reply = end.filter(|e| e["output"]["parts"].is_array())?;
    let mut resp = view_response_of_reply(&reply["output"]);
    resp["model"] = req["model"].clone(); // the Reply names no model; the request does
    Some((req, resp))
}

/// The neutral Reply (`{parts, stop, usage}`, ADR-005 §1) in the
/// view's shape — the same blocks the wire would have given.
fn view_response_of_reply(reply: &Value) -> Value {
    let empty = Vec::new();
    let blocks: Vec<Value> = reply["parts"]
        .as_array()
        .unwrap_or(&empty)
        .iter()
        .map(|p| match p["type"].as_str() {
            Some("text") => json!({"type": "text", "text": p["text"]}),
            Some("tool_call") => json!({"type": "tool_use", "id": p["id"],
                                        "name": p["name"], "input": p["args"]}),
            Some("thinking") => json!({"type": "thinking", "thinking": p["text"]}),
            _ => p.clone(),
        })
        .collect();
    let stop = match reply["stop"].as_str() {
        Some("tool") => "tool_use",
        Some("length") => "max_tokens",
        Some(_) => "end_turn",
        None => "?",
    };
    let u = &reply["usage"];
    json!({
        "content": blocks,
        "stop_reason": stop,
        "usage": {
            "input_tokens": u["in"].as_i64().unwrap_or(0),
            "output_tokens": u["out"].as_i64().unwrap_or(0),
            "cache_read_input_tokens": u["cacheRead"].as_i64().unwrap_or(0),
            "cache_creation_input_tokens": u["cacheWrite"].as_i64().unwrap_or(0),
        },
    })
}

/// The llm turn's request (the http.* effect's INPUT), independent of
/// whether the call succeeded — a failed turn still recorded its input,
/// so we can show what the user said even when there's no response.
fn llm_request(inner: &[&Value]) -> Option<Value> {
    inner
        .iter()
        .find(|r| r["kind"] == "effect" && s(&r["effect"]).starts_with("http."))
        .map(|post| view_request_of(&post["input"]))
}

/// Render the boot window — the messages the loop assembled BEFORE the
/// current user turn (history tail + injected context), normally skipped
/// on turn 1 as noise. Under --full it's the "what exactly did the loop
/// feed the model" view. `skip` = how many leading messages precede the
/// current user message. System prompt renders separately (--system/--full).
fn boot_window(out: &mut String, req: &Value, skip: usize, pad: &str) {
    if skip == 0 {
        return;
    }
    let msgs = req["messages"].as_array().cloned().unwrap_or_default();
    out.push_str(&format!("{pad}── initial context: {skip} message(s) ──\n"));
    for (i, m) in msgs.iter().take(skip).enumerate() {
        let role = s(&m["role"]);
        for block in m["content"].as_array().unwrap_or(&Vec::new()) {
            let body = match s(&block["type"]).as_str() {
                "text" => s(&block["text"]),
                "tool_use" => format!("[tool_use {} {}]", s(&block["name"]), block["input"]),
                "tool_result" => format!("[tool_result {}]", tool_result_text(block)),
                other => format!("[{other}]"),
            };
            out.push_str(&format!("{pad}[{i}] {role}: {body}\n"));
        }
    }
}

/// Split the harness ui-context suffix (`\n\n[now: …]`, appended by
/// toolcaller@v1) off a user message: `(human message, ui-context?)`.
/// The locator carries the space/object ids the model saw — the audit
/// line — so callers render it unclipped even in the skim view.
fn split_ui_context(text: &str) -> (&str, Option<&str>) {
    match text.rfind("\n\n[now:") {
        Some(pos) => (text[..pos].trim_end(), Some(text[pos..].trim())),
        None => (text.trim(), None),
    }
}

/// Index of the last plain-text user message — turn 1's real
/// userText; everything before it is the boot window.
fn last_text_user_index(req: &Value) -> usize {
    let msgs = req["messages"].as_array().cloned().unwrap_or_default();
    let mut idx = 0;
    for (i, m) in msgs.iter().enumerate() {
        let has_text = m["content"]
            .as_array()
            .map(|blocks| blocks.iter().any(|b| b["type"] == "text"))
            .unwrap_or(false);
        if m["role"] == "user" && has_text {
            idx = i;
        }
    }
    idx
}

fn user_delta(req: &Value, prev_len: usize) -> Vec<String> {
    let msgs = req["messages"].as_array().cloned().unwrap_or_default();
    let mut out = Vec::new();
    for m in msgs.iter().skip(prev_len) {
        if m["role"] != "user" {
            continue;
        }
        for block in m["content"].as_array().unwrap_or(&Vec::new()) {
            if block["type"] == "text" {
                out.push(s(&block["text"]));
            }
        }
    }
    out
}

/// Join a tool_result block's content (string or text-part array).
fn tool_result_text(block: &Value) -> String {
    match &block["content"] {
        Value::String(t) => t.clone(),
        Value::Array(parts) => parts
            .iter()
            .filter_map(|p| {
                if p["type"] == "text" {
                    p["text"].as_str().map(str::to_string)
                } else {
                    p.as_str().map(str::to_string)
                }
            })
            .collect::<Vec<_>>()
            .join("\n"),
        other => other.to_string(),
    }
}

/// tool_use_id -> (result text the model saw, is_error, source seq).
/// Mined from the tool_result blocks inside every provider request in
/// the trace — the cell span itself doesn't carry the digest; the seq
/// names the request it was mined from, so --seq finds the full text
/// even when the render clips it (dev C1).
fn tool_results(records: &[Value]) -> BTreeMap<String, (String, bool, i64)> {
    let mut map = BTreeMap::new();
    for r in records {
        if r["kind"] != "effect" || !s(&r["effect"]).starts_with("http.") {
            continue;
        }
        let seq = r["seq"].as_i64().unwrap_or(0);
        let empty = Vec::new();
        let req = view_request_of(&r["input"]);
        for m in req["messages"].as_array().unwrap_or(&empty) {
            for block in m["content"].as_array().unwrap_or(&empty) {
                if block["type"] == "tool_result" {
                    if let Some(id) = block["tool_use_id"].as_str() {
                        let is_error = block["is_error"] == true;
                        // first occurrence wins: the request right after
                        // the cell, the closest record to drill into
                        map.entry(id.to_string()).or_insert((
                            tool_result_text(block),
                            is_error,
                            seq,
                        ));
                    }
                }
            }
        }
    }
    map
}

/// The system prompt from a provider request: string or block array.
fn system_text(req: &Value) -> String {
    match &req["system"] {
        Value::String(t) => t.clone(),
        Value::Array(blocks) => blocks
            .iter()
            .filter_map(|b| b["text"].as_str())
            .collect::<Vec<_>>()
            .join("\n"),
        _ => String::new(),
    }
}

/// One llm response rendered: assistant text, tool_use code blocks,
/// and the scalar llm line (tokens/cache/stop_reason/duration).
fn llm_body(
    out: &mut String,
    resp: &Value,
    end: Option<&Value>,
    pad: &str,
    lim: &Limits,
    cells: &[(&Value, Option<&Value>)],
) {
    for block in resp["content"].as_array().unwrap_or(&Vec::new()) {
        match block["type"].as_str() {
            Some("text") => out.push_str(&format!(
                "{pad}assistant: {}\n",
                clip_loc(&s(&block["text"]), lim.assistant)
            )),
            Some("tool_use") => {
                let id = s(&block["id"]);
                let executed = cells
                    .iter()
                    .any(|(cb, _)| cb["input"]["cell"].as_str() == Some(id.as_str()));
                out.push_str(&format!(
                    "{pad}cell {id}{}:\n",
                    if executed { "" } else { " — never executed" }
                ));
                let code = block["input"]["code"].as_str().unwrap_or("");
                out.push_str(&indent_block(code, &format!("{pad}|   "), lim.code_lines));
                out.push('\n');
            }
            _ => {}
        }
    }
    let stop = resp["stop_reason"].as_str().unwrap_or("?");
    let u = &resp["usage"];
    let dur = end
        .map(|e| format!("{}ms", e["meta"]["durMs"]))
        .unwrap_or_else(|| "no span end — run ended mid-turn".into());
    out.push_str(&format!(
        "{pad}llm: in={} out={} cacheRead={} stop={stop} ({dur})\n",
        u["input_tokens"].as_i64().unwrap_or(0),
        u["output_tokens"].as_i64().unwrap_or(0),
        u["cache_read_input_tokens"].as_i64().unwrap_or(0),
    ));
}

/// Why an llm span has no exchange — the error in full, or a marker.
fn llm_error(out: &mut String, inner: &[&Value], end: Option<&Value>, pad: &str) {
    let failed = inner
        .iter()
        .find(|r| r["kind"] == "effect" && !r["error"].is_null());
    match (failed, end) {
        (Some(r), _) => out.push_str(&format!(
            "{pad}!! llm error: #{} {} {}\n",
            r["seq"],
            s(&r["effect"]),
            r["error"]
        )),
        (None, Some(e)) if !e["error"].is_null() => {
            out.push_str(&format!("{pad}!! llm error: {}\n", e["error"]))
        }
        _ => out.push_str(&format!(
            "{pad}(incomplete turn — no llm exchange recorded)\n"
        )),
    }
}

fn span_end_of<'a>(records: &'a [Value], begin: &Value) -> Option<&'a Value> {
    records
        .iter()
        .find(|e| e["kind"] == "span" && e["phase"] == "end" && e["span"] == begin["span"])
}

fn seq_range(begin: &Value, end: Option<&Value>) -> (i64, i64) {
    (
        begin["seq"].as_i64().unwrap_or(0),
        end.map(|e| e["seq"].as_i64().unwrap_or(i64::MAX))
            .unwrap_or(i64::MAX),
    )
}

/// A facade span (autorecall.plan, memory.save_with_dedup, …): one
/// header line, then its own effects and child llm calls in order —
/// this is where trigger runs do their real work (ADR-006 §1: facade
/// spans collapse composites, they must not hide them).
fn facade_block(
    out: &mut String,
    records: &[Value],
    begin: &Value,
    end: Option<&Value>,
    pad: &str,
    lim: &Limits,
    cells: &[(&Value, Option<&Value>)],
) {
    let name = s(&begin["name"]);
    // narrative kind rides the end record's meta (ADR-001 §4d) — show it on
    // the collapsed line so read/write/bind intent is legible at a glance.
    let name = match end.and_then(|e| e["meta"]["kind"].as_str()) {
        Some(k) => format!("{name} [{k}]"),
        None => name.to_string(),
    };
    let (verdict, dur, counts) = match end {
        Some(e) => (
            if e["ok"] == true { "ok" } else { "FAILED" },
            format!("{}ms", e["meta"]["durMs"]),
            {
                let m = e["meta"]["mutations"].as_i64().unwrap_or(0);
                let mut eff = format!("{} effects", e["meta"]["effects"]);
                if m > 0 {
                    eff.push_str(&format!(", {m} mutate"));
                }
                // inner effects served from a mock (ADR-028 §6)
                if let Some(k) = e["meta"]["mocked"].as_i64().filter(|k| *k > 0) {
                    eff.push_str(&format!(", {k} mocked"));
                }
                eff
            },
        ),
        None => ("NO END (trap?)", "?".into(), "?".into()),
    };
    out.push_str(&format!("{pad}~ {name} {verdict} ({dur}, {counts})\n"));
    if let Some(e) = end {
        if !e["error"].is_null() {
            out.push_str(&format!("{pad}  error: {}\n", e["error"]));
        }
    }
    let (b_seq, e_seq) = seq_range(begin, end);
    let inner_pad = format!("{pad}  ");
    for r in between(records, b_seq, e_seq) {
        if r["kind"] == "effect" && r["span"] == begin["span"] {
            out.push_str(&effect_line(r, lim.effect, &inner_pad));
            out.push('\n');
        }
        if r["kind"] == "span" && r["phase"] == "begin" && r["parent"] == begin["span"] {
            let cend = span_end_of(records, r);
            if r["name"] == "llm.chat" {
                let (cb, ce) = seq_range(r, cend);
                let cinner = between(records, cb, ce);
                out.push_str(&format!("{inner_pad}llm.chat:\n"));
                match llm_exchange(&cinner, cend) {
                    Some((_, resp)) => {
                        llm_body(out, &resp, cend, &format!("{inner_pad}  "), lim, cells)
                    }
                    None => llm_error(out, &cinner, cend, &format!("{inner_pad}  ")),
                }
            } else {
                facade_block(out, records, r, cend, &inner_pad, lim, cells);
            }
        }
    }
}

/// One `trace ls` row, derived from the records alone. Wall-clock
/// comes from file mtime — records are deliberately time-free.
struct LsRow {
    id: String,
    program: String,
    status: &'static str,
    dur: String,
    turns: usize,
    title: String,
}

/// Status/duration/turns mirror `render`; the title is turn 1's user
/// text (the "title from chat"), mined from the llm request INPUT like
/// `render` (a failed turn still recorded its input). Inputs over the
/// spill threshold live in the store's blobs — resolved lazily via
/// `store`, so only spilled traces pay the blob read.
fn ls_row(records: &[Value], store: Option<(&dyn TraceStore, &str)>) -> LsRow {
    let (status, dur) = match records.iter().rev().find(|r| r["kind"] == "cell") {
        Some(r) => (
            if r["interrupted"] == true {
                "interrupted"
            } else if r["ok"] == true {
                "ok"
            } else {
                "FAILED"
            },
            format!(
                "{:.1}s",
                r["metrics"]["duration_ms"].as_f64().unwrap_or(0.0) / 1000.0
            ),
        ),
        None => ("incomplete", "?".into()),
    };
    let turns: Vec<_> = spans_of(records, "llm.chat")
        .into_iter()
        .filter(|(b, _)| b["parent"].is_null())
        .collect();
    let title = turns
        .first()
        .and_then(|(begin, end)| {
            let (b, e) = seq_range(begin, *end);
            let inner = between(records, b, e);
            let post = inner
                .iter()
                .find(|r| r["kind"] == "effect" && s(&r["effect"]).starts_with("http."))?;
            let input = if let Some(h) = post["input"]["__blob"].as_str() {
                let (store, id) = store?;
                let mut blobs = BTreeMap::new();
                blobs.insert(h.to_string(), store.blob(id, h).ok()??);
                resolve_blobs(post["input"].clone(), &blobs)
            } else {
                post["input"].clone()
            };
            let req = view_request_of(&input);
            user_delta(&req, last_text_user_index(&req))
                .into_iter()
                .next()
        })
        .map(|t| clip(&t.split_whitespace().collect::<Vec<_>>().join(" "), 60))
        .unwrap_or_default();
    LsRow {
        id: s(&records[0]["run"]["id"]),
        program: s(&records[0]["run"]["program"]),
        status,
        dur,
        turns: turns.len(),
        title,
    }
}

impl LsRow {
    fn to_value(&self, modified: Option<std::time::SystemTime>) -> Value {
        let ts = modified.and_then(|m| m.duration_since(std::time::UNIX_EPOCH).ok());
        json!({
            "id": self.id, "program": self.program, "status": self.status,
            "duration": self.dur, "turns": self.turns, "title": self.title,
            "modifiedAt": ts.map(|d| d.as_secs_f64()),
        })
    }
}

/// One run's summary from its (blob-resolved) records — the `trace_runs`
/// / `agent_runs` row of ADR-023 §1: the `trace ls` row + the `--stats`
/// totals. `started_at`/`ended_at` are the store's wall-clock (records
/// are time-free, ADR-001 §2); `device` is the writer's peer id.
pub fn run_summary(
    records: &[Value],
    started_at: Option<f64>,
    ended_at: Option<f64>,
    device: Option<&str>,
) -> Value {
    let row = ls_row(records, None);
    let st = stats_of(records);
    let program = row.program.clone();
    json!({
        "id": row.id, "runId": row.id, "program": program,
        "device": device,
        "startedAt": started_at, "endedAt": ended_at,
        "durationMs": st["run"]["durationMs"],
        "status": row.status,
        "errorType": st["run"]["error"].get("type").cloned().unwrap_or(Value::Null),
        "turns": row.turns, "title": row.title,
        "cells": st["total"]["cells"], "effects": st["total"]["effects"],
        "mutations": records.iter()
            .filter(|r| r["kind"] == "effect" && r["meta"]["class"] == "mutate")
            .count(),
        "tokens": {"in": st["total"]["in"], "out": st["total"]["out"],
                   "cacheRead": st["total"]["cacheRead"], "cacheWrite": st["total"]["cacheWrite"]},
        "costUsd": st["total"]["costUsd"], "costSource": st["total"]["costSource"],
        "costUnknownCalls": st["total"]["costUnknownCalls"], "model": st["run"]["model"],
    })
}

/// The run-finder as data — `trace ls` rows for the guest's
/// `effects.runs()` (ADR-003 §4). Newest first; `program` is a
/// substring filter; `limit` 0 = all.
pub fn list_data(
    store: &dyn TraceStore,
    program: Option<&str>,
    limit: usize,
) -> anyhow::Result<Vec<Value>> {
    // a store with summaries (ADR-023) answers from them — no per-run loads
    if let Some(rows) = store.find_runs(&json!({}), &Value::Null, 1000)? {
        let rows: Vec<Value> = rows
            .into_iter()
            .filter(|r| program.is_none_or(|p| r["program"].as_str().unwrap_or("").contains(p)))
            .take(if limit == 0 { usize::MAX } else { limit })
            .collect();
        return Ok(rows);
    }
    let mut out = Vec::new();
    for meta in store.list()? {
        let Ok(records) = store.load(&meta.id) else {
            continue;
        };
        if records.is_empty() {
            continue;
        }
        let row = ls_row(&records, Some((store, &meta.id)));
        if let Some(f) = program {
            if !row.program.contains(f) {
                continue;
            }
        }
        out.push(row.to_value(meta.modified));
        if limit > 0 && out.len() >= limit {
            break;
        }
    }
    Ok(out)
}

/// `trace ls` — the run finder: one line per run in the store, newest
/// first (the store's modified time — the run's only wall-clock).
/// Unreadable runs render as a `?` row rather than sinking the listing.
pub fn list(store: &dyn TraceStore, program: Option<&str>, limit: usize) -> anyhow::Result<String> {
    let mut rows = Vec::new();
    if let Some(summaries) = store.find_runs(&json!({}), &Value::Null, 1000)? {
        // summaries carry the row (ADR-023 §1); `expired` bodies still list
        for r in summaries {
            let row = LsRow {
                id: s(&r["id"]),
                program: s(&r["program"]),
                status: match r["status"].as_str() {
                    Some("ok") => "ok",
                    Some("FAILED") => "FAILED",
                    Some("interrupted") => "interrupted",
                    Some("incomplete") => "incomplete",
                    _ => "?",
                },
                dur: r["durationMs"]
                    .as_f64()
                    .map(|d| format!("{:.1}s", d / 1000.0))
                    .unwrap_or_else(|| "?".into()),
                turns: r["turns"].as_u64().unwrap_or(0) as usize,
                title: s(&r["title"]),
            };
            if let Some(f) = program {
                if !row.program.contains(f) {
                    continue;
                }
            }
            let mtime = r["endedAt"]
                .as_f64()
                .or(r["startedAt"].as_f64())
                .map(|t| std::time::UNIX_EPOCH + std::time::Duration::from_secs_f64(t));
            rows.push((mtime, row));
        }
        // runs still in flight have no summary yet: row from the streamed
        // log (program, turns so far, title), status says so
        for meta in store.in_flight()? {
            let Ok(records) = store.load_in_flight(&meta.id) else {
                continue;
            };
            if records.is_empty() {
                continue;
            }
            let mut row = ls_row(&records, Some((store, &meta.id)));
            row.status = "in-flight";
            if let Some(f) = program {
                if !row.program.contains(f) {
                    continue;
                }
            }
            rows.push((meta.modified, row));
        }
        rows.sort_by_key(|r| std::cmp::Reverse(r.0));
        return Ok(render_ls(rows, limit));
    }
    for meta in store.list()? {
        let row = match store.load(&meta.id) {
            Ok(records) if !records.is_empty() => ls_row(&records, Some((store, &meta.id))),
            _ => LsRow {
                id: meta.id.clone(),
                program: "?".into(),
                status: "unreadable",
                dur: "?".into(),
                turns: 0,
                title: String::new(),
            },
        };
        if let Some(f) = program {
            if !row.program.contains(f) {
                continue;
            }
        }
        rows.push((meta.modified, row));
    }

    Ok(render_ls(rows, limit))
}

fn render_ls(rows: Vec<(Option<std::time::SystemTime>, LsRow)>, limit: usize) -> String {
    let total = rows.len();
    let shown = if limit == 0 { total } else { total.min(limit) };
    let mut out = String::new();
    for (mtime, row) in rows.into_iter().take(shown) {
        let when = mtime
            .map(|m| {
                chrono::DateTime::<chrono::Local>::from(m)
                    .format("%m-%d %H:%M")
                    .to_string()
            })
            .unwrap_or_else(|| "?".into());
        out.push_str(&format!(
            "{when}  {:<20}  {:<14}  {:<11}  {:>7}  {:>2}t  {}\n",
            row.id, row.program, row.status, row.dur, row.turns, row.title
        ));
    }
    if total > shown {
        out.push_str(&format!("… {} more (-n 0 shows all)\n", total - shown));
    }
    out
}

// --- trace follow — live view over a streaming run file (CLI output) --------

/// Newest run in the store whose header program contains `program`
/// (None = any) — `trace follow`'s no-argument target.
pub fn latest_run(store: &dyn TraceStore, program: Option<&str>) -> Option<String> {
    for meta in store.list().ok()? {
        let Some(want) = program else {
            return Some(meta.id);
        };
        let is_match = store
            .header(&meta.id)
            .map(|h| s(&h["run"]["program"]).contains(want))
            .unwrap_or(false);
        if is_match {
            return Some(meta.id);
        }
    }
    None
}

/// One record's live line — the `show` vocabulary, rendered as records
/// land: effect lines verbatim, ▶/◀ span markers (llm.chat ends carry
/// the reply text), the terminal cell as the run's status.
fn follow_line(r: &Value) -> Option<String> {
    match r["kind"].as_str().unwrap_or("") {
        "header" => Some(format!(
            "run {} — {}",
            s(&r["run"]["id"]),
            s(&r["run"]["program"])
        )),
        "effect" => Some(effect_line(r, 160, "  ")),
        "span" if r["phase"] == "begin" => Some(format!("▶ #{} {}", r["seq"], s(&r["name"]))),
        "span" => {
            let ok = r["ok"] == true;
            let dur = r["meta"]["durMs"].as_i64().unwrap_or(0);
            let mut line = format!(
                "◀ #{} {} {} ({dur}ms)",
                r["seq"],
                s(&r["name"]),
                if ok { "ok" } else { "FAIL" }
            );
            if r["name"] == "llm.chat" {
                let stop = s(&r["output"]["stop"]);
                if !stop.is_empty() {
                    line.push_str(&format!(" stop={stop}"));
                }
                if let Some(parts) = r["output"]["parts"].as_array() {
                    for part in parts {
                        if part["type"] == "text" {
                            let text = part["text"].as_str().unwrap_or("");
                            line.push_str(&format!("\n  reply: {}", clip(text, 400)));
                        }
                    }
                }
            }
            if !r["error"].is_null() {
                line.push_str(&format!(" !! {}", r["error"]));
            }
            Some(line)
        }
        "cell" => {
            let ok = r["ok"] == true;
            let mut line = format!("cell {} {}", s(&r["cell"]), if ok { "ok" } else { "FAIL" });
            if !r["error"].is_null() {
                line.push_str(&format!(" !! {}", r["error"]));
            }
            Some(line)
        }
        _ => None,
    }
}

/// Live-follow a streaming run: render each record as it lands,
/// return when the run's terminal `main` cell record arrives. Prints
/// directly — this IS the CLI output. Blob-spilled values render as
/// their stubs (drill in with `show --seq` after).
pub fn follow(store: &dyn TraceStore, run_id: &str) -> anyhow::Result<()> {
    println!("following {run_id}");
    let mut seen = 0usize;
    loop {
        let records = store.load_in_flight(run_id).unwrap_or_default();
        let mut finished = false;
        for r in records.iter().skip(seen) {
            if let Some(l) = follow_line(r) {
                println!("{l}");
            }
            if r["kind"] == "cell" && r["cell"] == "main" {
                finished = true;
            }
        }
        seen = records.len();
        if finished {
            return Ok(());
        }
        std::thread::sleep(std::time::Duration::from_millis(200));
    }
}

/// `--seq N` drill-down: one record, blob-resolved, pretty.
pub fn show_record(store: &dyn TraceStore, run_id: &str, seq: i64) -> anyhow::Result<String> {
    // one document + its blobs, never the run (ADR-023 §5)
    let rec = store.record(run_id, seq)?;
    Ok(serde_json::to_string_pretty(&rec)? + "\n")
}

/// The traceDiff view (ADR-028 §6): the effects a mocked run executed
/// live INSIDE its mockable set — `meta.mock.unmatched` — one show
/// line each. A run with no mock spec has no such rows by definition.
pub fn unmocked(store: &dyn TraceStore, run_id: &str) -> anyhow::Result<String> {
    let records = store.load_resolved(run_id)?;
    let header = &records[0]["run"];
    let mut out = format!("run {} — {}\n", s(&header["id"]), s(&header["program"]));
    let spec = &header["mock"];
    let rows: Vec<&Value> = records
        .iter()
        .filter(|r| r["kind"] == "effect" && r["meta"]["mock"]["unmatched"] == true)
        .collect();
    let mocked = records
        .iter()
        .filter(|r| r["kind"] == "effect" && r["meta"]["mocked"] == true)
        .count();
    if spec.is_null() && mocked == 0 && rows.is_empty() {
        out.push_str("no mock spec on this run (header) and no mocked cells: nothing to diff\n");
        return Ok(out);
    }
    if !spec.is_null() {
        out.push_str(&format!("mock: {spec}\n"));
    }
    out.push_str(&format!(
        "{mocked} effects served from mocks; {} executed live inside the mockable set:\n",
        rows.len()
    ));
    for r in rows {
        out.push_str(&effect_line(r, 160, "  "));
        out.push('\n');
    }
    Ok(out)
}

/// Effect-level diff of two runs (ADR-028 §6): by `(effect, key)` —
/// calls only one run made, and shared calls whose recorded outcome
/// differs. Order within a key is log order on both sides.
pub fn diff(store: &dyn TraceStore, a: &str, b: &str) -> anyhow::Result<String> {
    let ra = store.load_resolved(a)?;
    let rb = store.load_resolved(b)?;
    fn by_key(records: &[Value]) -> BTreeMap<(String, String), Vec<&Value>> {
        let mut m: BTreeMap<(String, String), Vec<&Value>> = BTreeMap::new();
        for r in records.iter().filter(|r| r["kind"] == "effect") {
            m.entry((s(&r["effect"]), s(&r["key"])))
                .or_default()
                .push(r);
        }
        m
    }
    fn outcome(r: &Value) -> String {
        if !r["error"].is_null() {
            format!("!! {}", r["error"])
        } else {
            crate::trace::canonical_json(&r["output"])
        }
    }
    let ka = by_key(&ra);
    let kb = by_key(&rb);
    let keys: std::collections::BTreeSet<&(String, String)> = ka.keys().chain(kb.keys()).collect();
    let (mut only_a, mut only_b, mut changed) = (Vec::new(), Vec::new(), Vec::new());
    let mut same = 0usize;
    for k in keys {
        let la = ka.get(k).map(|v| v.as_slice()).unwrap_or(&[]);
        let lb = kb.get(k).map(|v| v.as_slice()).unwrap_or(&[]);
        for (x, y) in la.iter().zip(lb.iter()) {
            if outcome(x) == outcome(y) {
                same += 1;
            } else {
                changed.push((*x, *y));
            }
        }
        only_a.extend(la.iter().skip(lb.len()).copied());
        only_b.extend(lb.iter().skip(la.len()).copied());
    }
    let seq = |r: &Value| r["seq"].as_i64().unwrap_or(0);
    only_a.sort_by_key(|r| seq(r));
    only_b.sort_by_key(|r| seq(r));
    changed.sort_by_key(|(x, _)| seq(x));
    let mut out = format!(
        "diff {a} → {b}: {same} same, {} changed, {} only in {a}, {} only in {b}\n",
        changed.len(),
        only_a.len(),
        only_b.len()
    );
    if !only_a.is_empty() {
        out.push_str(&format!("only in {a}:\n"));
        for r in only_a {
            out.push_str(&effect_line(r, 160, "  "));
            out.push('\n');
        }
    }
    if !only_b.is_empty() {
        out.push_str(&format!("only in {b}:\n"));
        for r in only_b {
            out.push_str(&effect_line(r, 160, "  "));
            out.push('\n');
        }
    }
    if !changed.is_empty() {
        out.push_str("changed outcome (same effect + input):\n");
        for (x, y) in changed {
            out.push_str(&effect_line(x, 160, "  "));
            out.push('\n');
            out.push_str(&effect_line(y, 160, "  "));
            out.push('\n');
        }
    }
    Ok(out)
}

pub fn render(store: &dyn TraceStore, run_id: &str, opts: &ShowOpts) -> anyhow::Result<String> {
    let records = store.load_resolved(run_id)?;
    let lim = Limits::new(opts.full);
    let header = &records[0];
    let mut out = format!(
        "run {} — {}\n",
        s(&header["run"]["id"]),
        s(&header["run"]["program"])
    );

    let all_llm = spans_of(&records, "llm.chat");
    // #turn_N = PARENTLESS llm.chat spans; a child llm call (e.g. the
    // dedup judge inside memory.save_with_dedup) renders under its facade
    let turn_count = all_llm
        .iter()
        .filter(|(b, _)| b["parent"].is_null())
        .count();
    let cells = cell_spans(&records);
    let effects: Vec<&Value> = records.iter().filter(|r| r["kind"] == "effect").collect();
    let mutations = effects
        .iter()
        .filter(|r| r["meta"]["class"] == "mutate")
        .count();
    let results = tool_results(&records);

    // every llm exchange (nested included — their tokens are real spend)
    let exchanges: Vec<Option<(Value, Value)>> = all_llm
        .iter()
        .map(|(begin, end)| {
            let (b, e) = seq_range(begin, *end);
            llm_exchange(&between(&records, b, e), *end)
        })
        .collect();

    // status — the done-record equivalent, from the terminal cell record
    match records.iter().rev().find(|r| r["kind"] == "cell") {
        Some(r) => {
            let ok = r["ok"] == true;
            let dur = r["metrics"]["duration_ms"].as_f64().unwrap_or(0.0);
            out.push_str(&format!(
                "status: {} — {:.1}s, fuel {}{}\n",
                if ok { "ok" } else { "FAILED" },
                dur / 1000.0,
                r["metrics"]["fuel_used"],
                if r["interrupted"] == true {
                    ", interrupted"
                } else {
                    ""
                }
            ));
            if !r["error"].is_null() {
                out.push_str(&format!("  error: {}\n", r["error"]));
            }
        }
        None => out
            .push_str("status: incomplete — no terminal cell record (crashed or still running)\n"),
    }

    let mut tokens_in = 0i64;
    let mut tokens_out = 0i64;
    let mut cache_read = 0i64;
    let mut cache_write = 0i64;
    let mut model = String::new();
    for ex in exchanges.iter().flatten() {
        let u = &ex.1["usage"];
        tokens_in += u["input_tokens"].as_i64().unwrap_or(0);
        tokens_out += u["output_tokens"].as_i64().unwrap_or(0);
        cache_read += u["cache_read_input_tokens"].as_i64().unwrap_or(0);
        cache_write += u["cache_creation_input_tokens"].as_i64().unwrap_or(0);
        if model.is_empty() {
            if let Some(m) = ex.1["model"].as_str() {
                model = m.to_string();
            }
        }
    }
    out.push_str(&format!(
        "totals: {} turns, {} cells, {} effects ({} mutate)\n",
        turn_count,
        cells.len(),
        effects.len(),
        mutations,
    ));
    if !all_llm.is_empty() {
        out.push_str(&format!(
            "llm: {} — tokens in={} out={} cacheRead={} cacheWrite={}\n",
            if model.is_empty() { "?" } else { &model },
            tokens_in,
            tokens_out,
            cache_read,
            cache_write
        ));
    }

    // Boot block (dev C2): everything turn 1 fed the model that the
    // skim view doesn't show — system prompt size, boot-window message
    // count, tool names — announced with the flag that expands each.
    // The full text expands only on request (--system / --boot; --full
    // also dumps the window inline at turn 1): large and stable = noise
    // unless you asked.
    if let Some((req, _)) = exchanges.iter().flatten().next() {
        let sys = system_text(req);
        let kb = sys.len() as f64 / 1024.0;
        let window = last_text_user_index(req);
        let empty = Vec::new();
        let tools: Vec<String> = req["tools"]
            .as_array()
            .unwrap_or(&empty)
            .iter()
            .map(|t| s(&t["name"]))
            .collect();
        out.push_str(&format!(
            "\nboot: system {kb:.1}KB (--system) · window {window} msgs (--boot) · tools: {}\n",
            if tools.is_empty() {
                "none".into()
            } else {
                tools.join(", ")
            }
        ));
        if opts.system {
            out.push_str(&format!("\nsystem prompt ({kb:.1}KB):\n"));
            out.push_str(&indent_block(&sys, "  ", usize::MAX));
            out.push('\n');
        }
        if opts.boot {
            out.push('\n');
            boot_window(&mut out, req, window, "  ");
        }
    }

    // chronological walk over top-level items: loose effects, turns
    // (parentless llm.chat), model cells, facade spans. Nothing in the
    // trace is invisible — everything renders exactly once.
    let mut turn_no = 0usize;
    let mut prev_msgs = 0usize;
    for rec in &records {
        if rec["kind"] == "effect" && rec["span"].is_null() {
            // loop plumbing is noise: the digest's trace.* reads and
            // empty mailbox polls (a NON-empty drain is a user injection)
            let name = s(&rec["effect"]);
            let empty_drain = name == "mailbox.drain"
                && rec["output"]["items"]
                    .as_array()
                    .map(|a| a.is_empty())
                    .unwrap_or(false);
            if !name.starts_with("trace.") && !empty_drain {
                out.push_str(&effect_line(rec, lim.effect, "  "));
                out.push('\n');
            }
            continue;
        }
        if rec["kind"] != "span" || rec["phase"] != "begin" || !rec["parent"].is_null() {
            continue;
        }
        let end = span_end_of(&records, rec);
        let (b_seq, e_seq) = seq_range(rec, end);
        let inner = between(&records, b_seq, e_seq);
        match rec["name"].as_str().unwrap_or("") {
            "llm.chat" => {
                turn_no += 1;
                out.push_str(&format!("\n#turn_{turn_no}\n"));
                // User input + ui-context render from the request, BEFORE
                // the exchange/error branch — so a turn that failed
                // mid-call (e.g. a broker error) still shows what the user
                // said and the ui-context locator that led there.
                if let Some(req) = llm_request(&inner) {
                    let skip = if turn_no == 1 {
                        last_text_user_index(&req)
                    } else {
                        prev_msgs
                    };
                    // --full on turn 1: show the boot window (system +
                    // history the loop fed) so "what went to the model" is
                    // visible, not just the current user delta.
                    if turn_no == 1 && lim.user == usize::MAX {
                        boot_window(&mut out, &req, skip, "  ");
                    }
                    for text in user_delta(&req, skip) {
                        let (msg, ui) = split_ui_context(&text);
                        out.push_str(&format!("  user: {}\n", clip_loc(msg, lim.user)));
                        if let Some(ui) = ui {
                            // the locator is an audit line — never clipped
                            out.push_str(&format!("  ui:   {ui}\n"));
                        }
                    }
                    prev_msgs = req["messages"].as_array().map(|m| m.len()).unwrap_or(0) + 1;
                }
                match llm_exchange(&inner, end) {
                    Some((_, resp)) => llm_body(&mut out, &resp, end, "  ", &lim, &cells),
                    None => llm_error(&mut out, &inner, end, "  "),
                }
            }
            "cell" => {
                let id = s(&rec["input"]["cell"]);
                let (verdict, dur, neff) = match end {
                    Some(e) => (
                        if e["ok"] == true { "ok" } else { "FAILED" },
                        format!("{}ms", e["meta"]["durMs"]),
                        format!("{} effects", e["meta"]["effects"]),
                    ),
                    None => ("NO END (trap?)", "?".into(), "?".into()),
                };
                out.push_str(&format!(
                    "  {} {id} {verdict} ({dur}, {neff})\n",
                    s(&rec["name"])
                ));
                if let Some(e) = end {
                    if !e["error"].is_null() {
                        out.push_str(&format!("    error: {}\n", e["error"]));
                    }
                }
                for r in &inner {
                    if r["kind"] == "effect" {
                        out.push_str(&effect_line(r, lim.effect, "  "));
                        out.push('\n');
                    }
                }
                if let Some((text, is_error, src)) = results.get(&id) {
                    // error results render in full — that's the payload
                    let limit = if *is_error { usize::MAX } else { lim.result };
                    let tag = if *is_error { "result !!" } else { "result" };
                    out.push_str(&format!("    {tag} (mined from #{src}):\n"));
                    out.push_str(&indent_block(&clip_loc(text, limit), "    | ", usize::MAX));
                    out.push('\n');
                }
            }
            _ => {
                out.push('\n');
                facade_block(&mut out, &records, rec, end, "  ", &lim, &cells);
            }
        }
    }
    Ok(out)
}

/// What a call, or a sum of calls, cost: added up from the `usage.cost`
/// each call recorded, never priced here (ADR-006 §8.3).
#[derive(Default, Clone, Copy)]
struct Cost {
    usd: Option<f64>,
    estimate: bool,
    /// answered calls with no recorded cost, left out of `usd`
    unknown_calls: usize,
}

impl Cost {
    fn of_reply(reply: &Value) -> Cost {
        // a reply whose blob is gone was still an answered call
        if !reply["usage"].is_object() && !reply["__blob"].is_string() {
            return Cost::default(); // no answer: nothing to count
        }
        let cost = &reply["usage"]["cost"];
        match cost["usd"].as_f64() {
            Some(usd) => Cost {
                usd: Some(usd),
                estimate: cost["source"] != "provider",
                unknown_calls: 0,
            },
            None => Cost {
                unknown_calls: 1,
                ..Cost::default()
            },
        }
    }

    fn add(&mut self, other: Cost) {
        if let Some(usd) = other.usd {
            self.usd = Some(self.usd.unwrap_or(0.0) + usd);
        }
        self.estimate |= other.estimate;
        self.unknown_calls += other.unknown_calls;
    }

    /// The weakest source in the sum; none when the sum is empty.
    fn source(&self) -> Option<&'static str> {
        self.usd.map(|_| match self.estimate {
            true => "estimate",
            false => "provider",
        })
    }
}

#[derive(Default)]
struct TurnStats {
    stop: String,
    input: i64,
    cache_read: i64,
    cache_write: i64,
    output: i64,
    cells: usize,
    effects: usize,
    llm_ms: i64,
    cost: Cost,
}

impl TurnStats {
    fn to_value(&self) -> Value {
        json!({
            "stop": self.stop, "in": self.input, "cacheRead": self.cache_read,
            "cacheWrite": self.cache_write, "out": self.output,
            "cells": self.cells, "effects": self.effects, "llmMs": self.llm_ms,
            "costUsd": self.cost.usd, "costSource": self.cost.source(),
            "costUnknownCalls": self.cost.unknown_calls,
        })
    }
}

/// The per-turn metrics as data — `{run: {id, program, model, status,
/// durationMs, fuel}, turns: [{stop, in, cacheRead, cacheWrite, out,
/// cells, effects, llmMs, costUsd, costSource, costUnknownCalls}],
/// total: {…}}`. Backs both the
/// `--stats` table and the guest's `effects.stats(run=…)` (ADR-003 §4).
/// A turn's cells and effects are everything from its llm.chat begin
/// up to the next turn's begin.
pub fn stats_data(store: &dyn TraceStore, run_id: &str) -> anyhow::Result<Value> {
    // the log WITHOUT its blobs: usage/stop/timing live on the span
    // records, the model on turn 1's request. A long reply spills with
    // its usage, and so can the request: those blobs are read alone
    let mut records = store.load(run_id)?;
    for r in records.iter_mut() {
        if r["name"] == "llm.chat" && r["output"]["__blob"].is_string() {
            *r = resolve_record(store, run_id, r.take())?;
        }
    }
    let model = first_turn_request(&records)
        .map(|post| -> anyhow::Result<Value> {
            match post["input"]["__blob"].as_str() {
                Some(h) => {
                    let mut blobs = BTreeMap::new();
                    if let Some(data) = store.blob(run_id, h)? {
                        blobs.insert(h.to_string(), data);
                    }
                    Ok(resolve_blobs(post["input"].clone(), &blobs))
                }
                None => Ok(post["input"].clone()),
            }
        })
        .transpose()?
        .map(|input| s(&view_request_of(&input)["model"]))
        .filter(|m| !m.is_empty());
    Ok(stats_with_model(&records, model))
}

/// Turn 1's provider request effect (its `input` may be a blob ref).
fn first_turn_request(records: &[Value]) -> Option<&Value> {
    let (begin, end) = spans_of(records, "llm.chat")
        .into_iter()
        .find(|(b, _)| b["parent"].is_null())?;
    let (bs, es) = seq_range(begin, end);
    between(records, bs, es)
        .into_iter()
        .find(|r| r["kind"] == "effect" && s(&r["effect"]).starts_with("http."))
}

/// `stats_data` over an in-memory (blob-resolved) log.
pub fn stats_of(records: &[Value]) -> Value {
    stats_with_model(records, None)
}

fn stats_with_model(records: &[Value], model: Option<String>) -> Value {
    let turns: Vec<_> = spans_of(records, "llm.chat")
        .into_iter()
        .filter(|(b, _)| b["parent"].is_null())
        .collect();
    let starts: Vec<i64> = turns
        .iter()
        .map(|(b, _)| b["seq"].as_i64().unwrap_or(0))
        .collect();
    let model = model
        .or_else(|| {
            turns.first().and_then(|(b, e)| {
                let (bs, es) = seq_range(b, *e);
                llm_request(&between(records, bs, es)).map(|req| s(&req["model"]))
            })
        })
        .unwrap_or_default();

    let mut rows = Vec::new();
    for (i, (_begin, end)) in turns.iter().enumerate() {
        let mut t = TurnStats::default();
        if let Some(e) = end {
            let u = &e["output"]["usage"];
            t.input = u["in"].as_i64().unwrap_or(0);
            t.cache_read = u["cacheRead"].as_i64().unwrap_or(0);
            t.cache_write = u["cacheWrite"].as_i64().unwrap_or(0);
            t.output = u["out"].as_i64().unwrap_or(0);
            t.cost = Cost::of_reply(&e["output"]);
            t.stop = s(&e["output"]["stop"]);
            t.llm_ms = e["meta"]["durMs"].as_i64().unwrap_or(0);
        } else {
            t.stop = "NO END".into();
        }
        let from = starts[i];
        let to = starts.get(i + 1).copied().unwrap_or(i64::MAX);
        for r in records {
            let seq = r["seq"].as_i64().unwrap_or(-1);
            if seq < from || seq >= to {
                continue;
            }
            if r["kind"] == "effect" {
                t.effects += 1;
            }
            if r["kind"] == "span" && r["phase"] == "begin" && is_cell_span(r) {
                t.cells += 1;
            }
        }
        rows.push(t);
    }
    let mut tot = TurnStats::default();
    for t in &rows {
        tot.input += t.input;
        tot.cache_read += t.cache_read;
        tot.cache_write += t.cache_write;
        tot.output += t.output;
        tot.cells += t.cells;
        tot.effects += t.effects;
        tot.llm_ms += t.llm_ms;
        tot.cost.add(t.cost);
    }
    let term = records
        .iter()
        .find(|r| r["kind"] == "cell" && r["cell"] == "main");
    json!({
        "run": {
            "id": s(&records[0]["run"]["id"]),
            "program": s(&records[0]["run"]["program"]),
            "model": model,
            "status": term.map(|t| if t["ok"] == true { "ok" } else { "FAILED" }),
            "durationMs": term.and_then(|t| t["metrics"]["duration_ms"].as_f64()),
            "fuel": term.map(|t| t["metrics"]["fuel_used"].clone()),
            "error": term.map(|t| t["error"].clone()),
        },
        "turns": rows.iter().map(|t| t.to_value()).collect::<Vec<_>>(),
        "total": tot.to_value(),
    })
}

/// `trace show --stats` — the per-turn metrics table (ADR-006 viewer
/// parity): stop / tokens / cache / cells / effects / llm time per
/// parentless llm.chat span, totals, and the recorded costUsd (ADR-006
/// §8.3): `~` marks an estimate, a trailing `+` a sum that leaves out
/// calls with no recorded cost.
pub fn stats(store: &dyn TraceStore, run_id: &str) -> anyhow::Result<String> {
    let d = stats_data(store, run_id)?;
    let model = s(&d["run"]["model"]);
    let mut out = format!(
        "run {} — {} ({})\n",
        s(&d["run"]["id"]),
        s(&d["run"]["program"]),
        if model.is_empty() {
            "no llm calls"
        } else {
            &model
        }
    );
    if let Some(status) = d["run"]["status"].as_str() {
        out.push_str(&format!(
            "status: {} — {:.1}s wall, fuel {}\n",
            status,
            d["run"]["durationMs"].as_f64().unwrap_or(0.0) / 1000.0,
            d["run"]["fuel"]
        ));
    }
    out.push('\n');
    let cost = |row: &Value| {
        row["costUsd"]
            .as_f64()
            .map(|c| {
                format!(
                    "{}{c:.4}{}",
                    if row["costSource"] == "estimate" {
                        "~"
                    } else {
                        ""
                    },
                    if row["costUnknownCalls"] == 0 {
                        ""
                    } else {
                        "+"
                    }
                )
            })
            .unwrap_or_else(|| "-".into())
    };
    let line = |label: &str, row: &Value| {
        // Value's Display ignores width — pad strings, not Values
        let n = |k: &str| row[k].to_string();
        format!(
            "{:>4}  {:<8} {:>9} {:>9} {:>9} {:>7} {:>5} {:>7} {:>8} {:>9}\n",
            label,
            s(&row["stop"]),
            n("in"),
            n("cacheRead"),
            n("cacheWrite"),
            n("out"),
            n("cells"),
            n("effects"),
            n("llmMs"),
            cost(row)
        )
    };
    out.push_str(&format!(
        "{:>4}  {:<8} {:>9} {:>9} {:>9} {:>7} {:>5} {:>7} {:>8} {:>9}\n",
        "turn", "stop", "in", "cacheRd", "cacheWr", "out", "cells", "effects", "llm_ms", "costUsd"
    ));
    for (i, t) in d["turns"].as_array().into_iter().flatten().enumerate() {
        out.push_str(&line(&(i + 1).to_string(), t));
    }
    let mut total = d["total"].clone();
    total["stop"] = json!("");
    out.push_str(&line("tot", &total));
    let unknown = total["costUnknownCalls"].as_u64().unwrap_or(0);
    if unknown > 0 {
        out.push_str(&format!(
            "\n({unknown} of {} turns recorded no cost: no price row for the model, \
             no price per token, or a trace from before costs were recorded)\n",
            d["turns"].as_array().map_or(0, Vec::len)
        ));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tracestore::MemTraceStore;

    #[test]
    fn follow_lines_render_the_show_vocabulary() {
        use serde_json::json;
        // header
        let h = json!({"kind": "header",
                       "run": {"id": "run_x", "program": "agent:toolcaller@v1"}});
        assert_eq!(follow_line(&h).unwrap(), "run run_x — agent:toolcaller@v1");
        // effect: same formatter as show
        let e = json!({"kind": "effect", "seq": 3, "effect": "module.resolve",
                       "error": null, "input": {"spec": "any@v1"},
                       "output": {"cache": "miss"}, "meta": {"class": "read"}});
        assert_eq!(follow_line(&e).unwrap(), "    #3 use any@v1 (miss)");
        // llm.chat span end carries the reply text + stop
        let end = json!({"kind": "span", "seq": 9, "phase": "end",
                        "name": "llm.chat", "ok": true, "error": null,
                        "meta": {"durMs": 1200},
                        "output": {"stop": "done",
                                   "parts": [{"type": "text", "text": "hi there"}]}});
        let line = follow_line(&end).unwrap();
        assert!(
            line.starts_with("◀ #9 llm.chat ok (1200ms) stop=done"),
            "{line}"
        );
        assert!(line.contains("reply: hi there"), "{line}");
        // terminal cell
        let c = json!({"kind": "cell", "cell": "main", "ok": true, "error": null});
        assert_eq!(follow_line(&c).unwrap(), "cell main ok");
        // span begin
        let b = json!({"kind": "span", "seq": 5, "phase": "begin", "name": "cell"});
        assert_eq!(follow_line(&b).unwrap(), "▶ #5 cell");
    }
    use serde_json::json;

    #[test]
    fn effect_line_marks_mocked_and_unmocked_rows() {
        let base = json!({"kind": "effect", "seq": 4, "effect": "kernel.boot",
                          "error": null, "input": {}, "output": {"trace_schema": 2,
                          "kernel_sha256": "abcdef0123456789xx"},
                          "meta": {"class": "mutate", "mocked": true,
                                   "mock": {"from": "run_a", "seq": 4}}});
        // a mocked mutation did not execute: `~`, never `*`
        assert_eq!(
            effect_line(&base, 160, "  "),
            "  ≈ #4 kernel.boot (schema 2, kernel abcdef012345…)"
        );
        let mut live = base.clone();
        live["meta"] = json!({"class": "mutate", "mocked": false, "mock": {"unmatched": true}});
        assert_eq!(
            effect_line(&live, 160, "  "),
            "  * #4 kernel.boot (schema 2, kernel abcdef012345…) [unmocked]"
        );
        let mut plain = base.clone();
        plain["meta"] = json!({"class": "read", "mocked": false});
        assert_eq!(
            effect_line(&plain, 160, "  "),
            "    #4 kernel.boot (schema 2, kernel abcdef012345…)"
        );
    }

    #[test]
    fn unmocked_and_diff_views() {
        use crate::trace::{input_key, TraceWriter};
        let store = MemTraceStore::new();
        let ka = input_key("http.get", &json!({"url": "https://a"}));
        let kb = input_key("http.get", &json!({"url": "https://b"}));
        // run 1: two live gets
        let mut w1 = TraceWriter::new(json!({"id": "run_1111111111111111", "program": "p@v1"}));
        w1.effect(
            "http.get",
            None,
            json!({"url": "https://a"}),
            &ka,
            Some(json!({"status": 200})),
            None,
            json!({"class": "read", "mocked": false}),
            None,
        );
        w1.effect(
            "http.get",
            None,
            json!({"url": "https://b"}),
            &kb,
            Some(json!({"status": 200})),
            None,
            json!({"class": "read", "mocked": false}),
            None,
        );
        w1.dump(&store).unwrap();
        // run 2: mocked run — a served from run 1, b unmatched-live with a
        // different status, plus a call run 1 never made
        let mut w2 = TraceWriter::new(json!({"id": "run_2222222222222222", "program": "p@v1",
                                             "mock": {"from": "run_1111111111111111",
                                                      "unmatched": "live"}}));
        w2.effect(
            "http.get",
            None,
            json!({"url": "https://a"}),
            &ka,
            Some(json!({"status": 200})),
            None,
            json!({"class": "read", "mocked": true,
                         "mock": {"from": "run_1111111111111111", "seq": 1}}),
            None,
        );
        w2.effect(
            "http.get",
            None,
            json!({"url": "https://b"}),
            &kb,
            Some(json!({"status": 500})),
            None,
            json!({"class": "read", "mocked": false, "mock": {"unmatched": true}}),
            None,
        );
        w2.effect(
            "kernel.boot",
            None,
            json!({"x": 1}),
            "k3",
            Some(json!({"x": 1})),
            None,
            json!({"class": "read", "mocked": false, "mock": {"unmatched": true}}),
            None,
        );
        w2.dump(&store).unwrap();

        let u = unmocked(&store, "run_2222222222222222").unwrap();
        assert!(
            u.contains("1 effects served from mocks; 2 executed live"),
            "{u}"
        );
        assert!(
            u.contains("GET https://b") && u.contains("500") && u.contains("[unmocked]"),
            "{u}"
        );
        assert!(
            !u.contains("≈ #1"),
            "served rows are not in the diff view: {u}"
        );
        let none = unmocked(&store, "run_1111111111111111").unwrap();
        assert!(none.contains("nothing to diff"), "{none}");

        let d = diff(&store, "run_1111111111111111", "run_2222222222222222").unwrap();
        assert!(d.starts_with(
            "diff run_1111111111111111 → run_2222222222222222: 1 same, 1 changed, 0 only in run_1111111111111111, 1 only in run_2222222222222222\n"
        ), "{d}");
        assert!(
            d.contains("only in run_2222222222222222:\n") && d.contains("kernel.boot"),
            "{d}"
        );
        assert!(d.contains("changed outcome"), "{d}");
    }

    #[test]
    fn split_ui_context_peels_the_now_locator() {
        let (msg, ui) = split_ui_context(
            "hey\n\n[now: Thu 2026-07-16 15:34 UTC | user's view — space: sp1, object: ob1]",
        );
        assert_eq!(msg, "hey");
        assert_eq!(
            ui,
            Some("[now: Thu 2026-07-16 15:34 UTC | user's view — space: sp1, object: ob1]")
        );
        // no suffix → whole text is the message, no locator
        assert_eq!(split_ui_context("just a message"), ("just a message", None));
    }

    /// A minimal complete run: header, one turn (llm.chat span with its
    /// provider http call), terminal cell record.
    fn one_turn_trace(ok: bool) -> Vec<Value> {
        vec![
            json!({"kind": "header", "schema": 2,
                   "run": {"id": "run_abc", "program": "toolcaller@v1", "host": "rust"}}),
            json!({"kind": "span", "seq": 1, "phase": "begin", "span": "sp1",
                   "parent": null, "name": "llm.chat", "cell": null,
                   "input": {}, "key": "k1"}),
            json!({"kind": "effect", "seq": 2, "effect": "http.post", "cell": null,
                   "span": "sp1", "key": "k2", "error": null,
                   "meta": {"class": "read", "durMs": 40},
                   "input": {"url": "https://api.anthropic.com/v1/messages",
                             "json": {"messages": [
                               {"role": "user", "content": [
                                 {"type": "text", "text": "what's the weather in Berlin?"}]}]}},
                   "output": {"status": 200,
                              "body": "{\"content\":[],\"usage\":{},\"stop_reason\":\"end_turn\"}"}}),
            json!({"kind": "span", "seq": 3, "phase": "end", "span": "sp1",
                   "name": "llm.chat", "cell": null, "ok": true,
                   "output": null, "error": null, "meta": {"durMs": 41}}),
            json!({"kind": "cell", "seq": 4, "cell": "main", "ok": ok,
                   "error": null, "interrupted": false,
                   "metrics": {"duration_ms": 5230, "fuel_used": 1}}),
        ]
    }

    /// Two turns with usage + a cell between them: the table attributes
    /// the cell and its effect to turn 1 and sums the recorded costs —
    /// turn 1 the provider's number, turn 2 an estimate.
    fn two_turn_trace() -> Vec<Value> {
        vec![
            json!({"kind": "header", "schema": 2,
                   "run": {"id": "run_st", "program": "toolcaller@v1", "host": "rust"}}),
            json!({"kind": "span", "seq": 1, "phase": "begin", "span": "t1",
                   "parent": null, "name": "llm.chat", "input": {}}),
            json!({"kind": "effect", "seq": 2, "effect": "http.post", "span": "t1",
                   "error": null, "meta": {"class": "read", "durMs": 40},
                   "input": {"url": "https://api.anthropic.com/v1/messages",
                             "json": {"model": "claude-sonnet-5", "messages": []}},
                   "output": {"status": 200, "body": "{}"}}),
            json!({"kind": "span", "seq": 3, "phase": "end", "span": "t1",
                   "name": "llm.chat", "ok": true, "error": null,
                   "meta": {"durMs": 1000},
                   "output": {"parts": [], "stop": "tool",
                              "usage": {"in": 2, "out": 300,
                                        "cacheRead": 0, "cacheWrite": 1_000_000,
                                        "cost": {"usd": 2.503, "source": "provider"}}}}),
            json!({"kind": "span", "seq": 4, "phase": "begin", "span": "c1",
                   "parent": null, "name": "cell", "input": {}}),
            json!({"kind": "effect", "seq": 5, "effect": "http.get", "span": "c1",
                   "error": null, "meta": {"class": "read", "durMs": 5},
                   "input": {}, "output": {}}),
            json!({"kind": "span", "seq": 6, "phase": "end", "span": "c1",
                   "name": "cell", "ok": true, "error": null, "meta": {"durMs": 7},
                   "output": {}}),
            json!({"kind": "span", "seq": 7, "phase": "begin", "span": "t2",
                   "parent": null, "name": "llm.chat", "input": {}}),
            json!({"kind": "span", "seq": 8, "phase": "end", "span": "t2",
                   "name": "llm.chat", "ok": true, "error": null,
                   "meta": {"durMs": 900},
                   "output": {"parts": [], "stop": "done",
                              "usage": {"in": 2, "out": 100,
                                        "cacheRead": 1_000_000, "cacheWrite": 0,
                                        "cost": {"usd": 0.201, "source": "estimate",
                                                 "prices": "2026-12-23"}}}}),
            json!({"kind": "cell", "seq": 9, "cell": "main", "ok": true,
                   "error": null, "interrupted": false,
                   "metrics": {"duration_ms": 2500, "fuel_used": 42}}),
        ]
    }

    #[test]
    fn clip_loc_tail_is_a_locator() {
        assert_eq!(clip_loc("short", 10), "short");
        let out = clip_loc(&"x".repeat(30), 10);
        assert_eq!(out, format!("{}… (+20 chars — --full)", "x".repeat(10)));
    }

    #[test]
    fn tool_results_keep_first_occurrence_seq() {
        let req = |seq: i64| {
            json!({"kind": "effect", "seq": seq, "effect": "http.post",
                   "error": null, "meta": {},
                   "input": {"json": {"messages": [
                       {"role": "user", "content": [
                           {"type": "tool_result", "tool_use_id": "t1",
                            "content": "42"}]}]}},
                   "output": {}})
        };
        let map = tool_results(&[req(7), req(20)]);
        assert_eq!(map["t1"], ("42".into(), false, 7));
    }

    #[test]
    fn stats_table_per_turn_attribution_and_recorded_cost() {
        let store = MemTraceStore::new();
        store.write_run("run_st", &two_turn_trace(), &[]).unwrap();
        let out = stats(&store, "run_st").unwrap();
        assert!(out.contains("claude-sonnet-5"), "{out}");
        // turn 1: the cell + its effect + the llm http effect belong to it
        let t1 = out
            .lines()
            .find(|l| l.trim_start().starts_with("1 "))
            .unwrap();
        assert!(t1.contains("tool"), "{t1}");
        assert!(t1.trim_end().ends_with(" 2.5030"), "{t1}");
        let t2 = out
            .lines()
            .find(|l| l.trim_start().starts_with("2 "))
            .unwrap();
        assert!(t2.trim_end().ends_with(" ~0.2010"), "{t2}");
        let tot = out
            .lines()
            .find(|l| l.trim_start().starts_with("tot"))
            .unwrap();
        // one estimate in the sum makes the sum an estimate
        assert!(tot.trim_end().ends_with(" ~2.7040"), "{tot}");
        assert!(!out.contains("recorded no cost"), "{out}");
        assert!(out.contains("2.5s wall"), "{out}");
    }

    #[test]
    fn stats_never_price_a_call_that_recorded_no_cost() {
        // a trace from before ADR-006 §8, of a model with a known price
        let mut records = two_turn_trace();
        for i in [3, 8] {
            records[i]["output"]["usage"]
                .as_object_mut()
                .unwrap()
                .remove("cost");
        }
        let d = stats_of(&records);
        assert_eq!(d["total"]["costUsd"], Value::Null);
        assert_eq!(d["total"]["costSource"], Value::Null);
        assert_eq!(d["total"]["costUnknownCalls"], 2);
        let store = MemTraceStore::new();
        store.write_run("run_x", &records, &[]).unwrap();
        let out = stats(&store, "run_x").unwrap();
        assert!(out.contains("2 of 2 turns recorded no cost"), "{out}");
        let tot = out.lines().find(|l| l.trim_start().starts_with("tot"));
        assert!(tot.unwrap().trim_end().ends_with(" -"), "{out}");
    }

    #[test]
    fn stats_mark_a_sum_that_leaves_calls_out() {
        let mut records = two_turn_trace();
        records[8]["output"]["usage"]["cost"] = json!({"usd": null, "source": "unknown"});
        let d = stats_of(&records);
        assert_eq!(d["total"]["costUsd"], 2.503);
        assert_eq!(d["total"]["costSource"], "provider");
        assert_eq!(d["total"]["costUnknownCalls"], 1);
        let sum = run_summary(&records, None, None, None);
        assert_eq!(sum["costUsd"], 2.503);
        assert_eq!(sum["costUnknownCalls"], 1);
        let store = MemTraceStore::new();
        store.write_run("run_p", &records, &[]).unwrap();
        let out = stats(&store, "run_p").unwrap();
        let tot = out.lines().find(|l| l.trim_start().starts_with("tot"));
        assert!(tot.unwrap().trim_end().ends_with(" 2.5030+"), "{out}");
        // a call that never answered is not a call with an unknown cost
        records[8]["output"] = Value::Null;
        assert_eq!(stats_of(&records)["total"]["costUnknownCalls"], 0);
    }

    #[test]
    fn stats_read_the_usage_of_a_reply_that_spilled() {
        let mut records = two_turn_trace();
        let text = records[3]["output"].to_string();
        records[3]["output"] = json!({"__blob": "sha256:r1", "bytes": text.len()});
        let store = MemTraceStore::new();
        store
            .write_run("run_b", &records, &[("sha256:r1".into(), text)])
            .unwrap();
        let d = stats_data(&store, "run_b").unwrap();
        assert_eq!(d["turns"][0]["costUsd"], 2.503);
        assert_eq!(d["turns"][0]["out"], 300);
        assert_eq!(d["total"]["costUnknownCalls"], 0);
        // the blob is gone: the call is left out, and the sum says so
        assert_eq!(stats_of(&records)["total"]["costUnknownCalls"], 1);
    }

    #[test]
    fn ls_row_titles_by_turn_1_user_text() {
        let row = ls_row(&one_turn_trace(true), None);
        assert_eq!(row.id, "run_abc");
        assert_eq!(row.program, "toolcaller@v1");
        assert_eq!(row.status, "ok");
        assert_eq!(row.dur, "5.2s");
        assert_eq!(row.turns, 1);
        assert_eq!(row.title, "what's the weather in Berlin?");
    }

    /// The same one-turn run over the OpenAI-compatible wire: a system
    /// message, a tool call with JSON arguments, reasoning text, and
    /// usage in the `prompt_tokens` family.
    fn one_turn_openai_trace() -> Vec<Value> {
        let body = json!({"model": "gemini-x", "choices": [{"message": {
            "role": "assistant", "content": null, "reasoning_content": "hmm",
            "tool_calls": [{"id": "call_1", "type": "function",
                            "function": {"name": "run_cell",
                                         "arguments": "{\"code\": \"1+1\"}"}}]},
            "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 20,
                      "prompt_tokens_details": {"cached_tokens": 80}}});
        let mut records = one_turn_trace(true);
        records[2]["input"] = json!({
            "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "json": {"model": "gemini-x", "messages": [
                {"role": "system", "content": "SYS"},
                {"role": "user", "content": "what's the weather in Berlin?"},
                {"role": "assistant", "content": null, "tool_calls": [
                    {"id": "call_0", "type": "function",
                     "function": {"name": "run_cell", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "call_0", "content": "42"},
                {"role": "user", "content": "and now?"}],
              "tools": [{"type": "function", "function": {
                  "name": "run_cell", "description": "d", "parameters": {}}}]}});
        records[2]["output"] = json!({"status": 200, "body": body.to_string()});
        records
    }

    #[test]
    fn openai_wire_normalizes_to_the_view_shape() {
        let input = &one_turn_openai_trace()[2]["input"];
        let req = view_request_of(input);
        assert_eq!(req["system"], "SYS");
        assert_eq!(req["tools"][0]["name"], "run_cell");
        let roles: Vec<_> = req["messages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| m["role"].as_str().unwrap().to_string())
            .collect();
        // the tool message became a user message holding a tool_result
        assert_eq!(roles, ["user", "assistant", "user", "user"]);
        assert_eq!(req["messages"][1]["content"][0]["type"], "tool_use");
        assert_eq!(req["messages"][2]["content"][0]["tool_use_id"], "call_0");
        // mined like an anthropic request
        let results = tool_results(&one_turn_openai_trace());
        assert_eq!(results["call_0"].0, "42");
        // title = turn 1's real user text, past the boot window
        assert_eq!(ls_row(&one_turn_openai_trace(), None).title, "and now?");
    }

    #[test]
    fn openai_response_renders_tokens_cell_and_stop() {
        let store = MemTraceStore::new();
        store
            .write_run("run_abc", &one_turn_openai_trace(), &[])
            .unwrap();
        let out = render(&store, "run_abc", &ShowOpts::default()).unwrap();
        assert!(
            // prompt_tokens 90 of which 80 cached: in = the uncached 10
            out.contains("llm: gemini-x — tokens in=10 out=20 cacheRead=80 cacheWrite=0"),
            "{out}"
        );
        assert!(out.contains("cell call_1"), "{out}");
        assert!(out.contains("1+1"), "{out}");
        assert!(out.contains("stop=tool_use"), "{out}");
    }

    /// The same run over the Responses wire (ADR-005 §1.9).
    fn one_turn_responses_trace() -> Vec<Value> {
        let body = json!({"model": "gpt-6-sol", "status": "completed", "output": [
            {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "x"},
            {"type": "function_call", "call_id": "call_1", "name": "run_cell",
             "arguments": "{\"code\": \"1+1\"}"}],
            "usage": {"input_tokens": 90, "output_tokens": 20, "input_tokens_details":
                      {"cached_tokens": 60, "cache_write_tokens": 20}}});
        let mut records = one_turn_trace(true);
        records[2]["input"] = json!({
            "url": "https://api.openai.com/v1/responses",
            "json": {"model": "gpt-6-sol", "input": [
                {"type": "message", "role": "developer", "content": "SYS"},
                {"type": "message", "role": "user", "content": [
                    {"type": "input_text", "text": "what's the weather in Berlin?"}]},
                {"type": "reasoning", "id": "rs_0", "summary": [], "encrypted_content": "x"},
                {"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "looking"}]},
                {"type": "function_call", "call_id": "call_0", "name": "run_cell",
                 "arguments": "{}"},
                {"type": "function_call_output", "call_id": "call_0", "output": "42"},
                {"type": "message", "role": "user", "content": [
                    {"type": "input_text", "text": "and now?"}]}],
              "tools": [{"type": "function", "name": "run_cell", "description": "d",
                         "parameters": {}, "strict": false}]}});
        records[2]["output"] = json!({"status": 200, "body": body.to_string()});
        records
    }

    #[test]
    fn responses_wire_normalizes_to_the_view_shape() {
        let records = one_turn_responses_trace();
        let req = view_request_of(&records[2]["input"]);
        assert_eq!(req["system"], "SYS");
        assert_eq!(req["tools"][0]["name"], "run_cell");
        let roles: Vec<_> = req["messages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| s(&m["role"]))
            .collect();
        // the three assistant items are one message again
        assert_eq!(roles, ["user", "assistant", "user", "user"]);
        assert_eq!(req["messages"][1]["content"][0]["text"], "looking");
        assert_eq!(req["messages"][1]["content"][1]["id"], "call_0");
        assert_eq!(tool_results(&records)["call_0"].0, "42");
        assert_eq!(ls_row(&records, None).title, "and now?");

        let store = MemTraceStore::new();
        store.write_run("run_abc", &records, &[]).unwrap();
        let out = render(&store, "run_abc", &ShowOpts::default()).unwrap();
        assert!(
            out.contains("llm: gpt-6-sol — tokens in=10 out=20 cacheRead=60 cacheWrite=20"),
            "{out}"
        );
        assert!(out.contains("cell call_1") && out.contains("1+1"), "{out}");
        assert!(out.contains("stop=tool_use"), "{out}");
    }

    #[test]
    fn ls_row_failed_run() {
        assert_eq!(ls_row(&one_turn_trace(false), None).status, "FAILED");
    }

    #[test]
    fn ls_row_incomplete_without_terminal_cell() {
        let mut records = one_turn_trace(true);
        records.pop();
        let row = ls_row(&records, None);
        assert_eq!(row.status, "incomplete");
        assert_eq!(row.dur, "?");
    }

    #[test]
    fn ls_row_titles_spilled_input_via_the_store() {
        // A >64KB llm request is spilled to the store's text blobs and
        // replaced with a {__blob, bytes} ref — the title must survive
        // by lazily resolving the blob (the 82-message boot windows
        // of 2026-08-06 hit exactly this).
        let mut records = one_turn_trace(true);
        let input = records[2]["input"].take();
        let text = input.to_string();
        records[2]["input"] = json!({"__blob": "sha256:t1", "bytes": text.len()});
        let store = MemTraceStore::new();
        store
            .write_run("run_abc", &records, &[("sha256:t1".into(), text)])
            .unwrap();
        let row = ls_row(&records, Some((&store, "run_abc")));
        assert_eq!(row.title, "what's the weather in Berlin?");
        // and without a store the row still renders, just untitled
        assert_eq!(ls_row(&records, None).title, "");
    }

    #[test]
    fn ls_row_turnless_run_has_no_title() {
        let records = vec![
            json!({"kind": "header", "schema": 2,
                   "run": {"id": "run_x", "program": "decay@v1", "host": "rust"}}),
            json!({"kind": "cell", "seq": 1, "cell": "main", "ok": true,
                   "error": null, "interrupted": false,
                   "metrics": {"duration_ms": 100, "fuel_used": 1}}),
        ];
        let row = ls_row(&records, None);
        assert_eq!(row.turns, 0);
        assert_eq!(row.title, "");
    }

    // --- streamed + retried turns (BOB-149 / BOB-148) ----------------------------

    fn llm_turn(posts: Vec<Value>) -> Vec<Value> {
        let mut v = vec![
            json!({"kind": "header", "schema": 2,
                   "run": {"id": "run_s", "program": "toolcaller@v1", "host": "rust"}}),
            json!({"kind": "span", "seq": 1, "phase": "begin", "span": "t1",
                   "parent": null, "name": "llm.chat", "input": {}}),
        ];
        let mut seq = 2;
        for mut p in posts {
            p["seq"] = json!(seq);
            seq += 1;
            v.push(p);
        }
        v.push(
            json!({"kind": "span", "seq": seq, "phase": "end", "span": "t1",
                   "name": "llm.chat", "ok": true, "error": null,
                   "meta": {"durMs": 1000},
                   "output": {"parts": [
                        {"type": "text", "text": "It is 42."},
                        {"type": "tool_call", "id": "toolu_9", "name": "run_cell",
                         "args": {"code": "print(42)"}}],
                       "stop": "tool",
                       "usage": {"in": 10, "out": 5, "cacheRead": 0, "cacheWrite": 0}}}),
        );
        v.push(
            json!({"kind": "cell", "seq": seq + 1, "cell": "main", "ok": true,
                   "error": null, "interrupted": false,
                   "metrics": {"duration_ms": 2500, "fuel_used": 42}}),
        );
        v
    }

    fn post(body: Value, error: Value) -> Value {
        json!({"kind": "effect", "effect": "http.post", "span": "t1",
               "error": error, "meta": {"class": "read", "durMs": 40},
               "input": {"url": "https://api.anthropic.com/v1/messages", "stream": true,
                         "json": {"model": "claude-sonnet-5", "stream": true, "messages": []}},
               "output": body})
    }

    #[test]
    fn render_reads_a_streamed_turn_from_the_span_reply() {
        // the recorded body is SSE text, not the provider's JSON: the
        // turn's text and cells come from the llm.chat end's Reply
        let sse = "event: message_start\ndata: {\"type\":\"message_start\"}\n\n";
        let recs = llm_turn(vec![post(json!({"status": 200, "body": sse}), Value::Null)]);
        let store = MemTraceStore::new();
        store.write_run("run_s", &recs, &[]).unwrap();
        let out = render(&store, "run_s", &ShowOpts::default()).unwrap();
        assert!(out.contains("assistant: It is 42."), "{out}");
        assert!(out.contains("cell toolu_9"), "{out}");
        assert!(out.contains("print(42)"), "{out}");
        // the summary names the model (from the request) and the
        // Reply's usage — never `llm: ?`
        assert!(
            out.contains("llm: claude-sonnet-5 — tokens in=10 out=5"),
            "{out}"
        );
        assert!(!out.contains("llm: ?"), "{out}");
    }

    #[test]
    fn render_reads_a_retried_turn_from_its_last_attempt() {
        // BOB-148: attempt 1 failed (no output), attempt 2 answered
        let ok = json!({"status": 200, "body": json!({
            "content": [{"type": "text", "text": "It is 42."}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 5}}).to_string()});
        let recs = llm_turn(vec![
            post(
                Value::Null,
                json!({"type": "URLError", "message": "timed out"}),
            ),
            post(ok, Value::Null),
        ]);
        let store = MemTraceStore::new();
        store.write_run("run_s", &recs, &[]).unwrap();
        let out = render(&store, "run_s", &ShowOpts::default()).unwrap();
        assert!(out.contains("assistant: It is 42."), "{out}");
    }
}
