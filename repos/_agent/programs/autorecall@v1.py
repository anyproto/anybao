"""Auto-recall injection — loop plumbing, not an agent tool.

ADR-007 §5: the recall-side
STRUCTURAL mechanism (memory behavior must not depend on model
initiative).

`plan` runs recall@v1 search over the user message — index-backed, no
LLM call — and frames the top hits as a synthetic `run_cell` tool call
(the loop's ONLY declared tool) whose code is the literal recall idiom,
plus its digest-shaped result: evidence the model weighs and can
discount as stale, never prompt truth. Memory hits render as distilled facts (provenance date +
confidence); history hits as *related past discussion* pointers (chunk
drill-down handles, bodies on demand). Guards: deep-history only (hits
inside the boot window's raw tail are skipped — auto-recall is the
TOPICAL channel, the window owns RECENCY), relevance gate (generic
messages inject nothing; only a hybrid reply injects), token budget. accessCount bumps on every
injected memory item (§4.3, ON from day one); `log_roi` writes the
per-injection ROI records the §1b metrics read.
"""

import re

INJECT_SCOPES = ("agent", "history")
_HISTORY_DATASETS = ("agent_turns", "agent_chunks")
ROI_DATASET = "agent_roi_injections"
_WORD = re.compile(r"[a-zA-Z0-9]{5,}")

# The relevance gate (ADR-007 §5): a hit injects only when its score
# clears the floor of the scale the reply is on — below it, inject
# nothing. `min_score` is the floor on the unit scale (`scoreScale:
# "unit"`, 0–1, 1 = first on every fused leg; swept on Qwen3 at 768
# dimensions and on EmbeddingGemma 2). `min_score_raw` is the floor on
# a raw RRF sum at k 60 (a hybrid reply with no `scoreScale`: rank 1 in
# one leg ≈ 0.0164, in both ≈ 0.033). The caps are upper bounds.
POLICY = {"min_score": 0.90, "min_score_raw": 0.015, "max_memory": 5,
          "max_history": 3, "token_budget": 1500}


def score_floor(reply, policy):
    """The floor a hit's score must clear, read off the search reply;
    None = this reply injects nothing. Only a hybrid reply has a fixed
    scale: BM25 and cosine (the embedder is absent, loading or failing)
    have no floor that holds across queries.
    """
    if reply.get("mode") != "hybrid":
        return None
    scale = reply.get("scoreScale")
    if scale == "unit":
        return policy["min_score"]
    if scale is None:
        return policy["min_score_raw"]
    return None   # a scale this gate was not calibrated on


def approx_tokens(text):
    """Cheap proxy tokenizer — ~4 chars/token."""
    return (len(text) + 3) // 4


_OFFSET = []   # the host's zone, read once per run (ADR-019 §8)


def _date(ts):
    """Calendar date of an instant (or seconds) in the host's zone;
    zero/missing/unreadable → "undated".
    """
    if not ts or ts_s(ts) is None:  # noqa: F821 - guest global
        return "undated"
    if not _OFFSET:
        _OFFSET.append(tz_offset())  # noqa: F821 - guest global
    return fmt_ts(ts, "%Y-%m-%d", offset_s=_OFFSET[0]).split(" ")[0]  # noqa: F821


def memory_line(item):
    prov = _date(item.get("validFrom") or item.get("createdAt"))
    conf = item.get("confidence")
    suffix = f"(saved {prov}" + (f", confidence {conf}" if conf is not None else "") + ")"
    return f"- [{item.get('category', '?')}] {item.get('context', '')} {suffix}"


def history_line(rec, dataset):
    if dataset == "agent_chunks":
        # a level-1 range is turn seqs, a higher one child CHUNK seqs
        # (ADR-006 §2): the label names the unit the numbers are in
        unit = "turns" if rec.get("level", 1) <= 1 else "chunks"
        return (f"- related past discussion, {_date(rec.get('periodStart'))}: "
                f"{rec.get('summary', '')} [chunk #{rec.get('seq')} "
                f"(L{rec.get('level', 1)}), {unit} {rec.get('fromSeq')}–{rec.get('toSeq')}]")
    first = (rec.get("userText") or "").splitlines() or [""]
    return (f"- related past discussion, {_date(rec.get('createdAt'))}: "
            f"“{first[0][:100]}” [turn #{rec.get('seq')}]")


def first_turn(client, space, hit, rec):
    """The oldest TURN seq a chunk covers. A level-1 chunk says it in
    `fromSeq`; a higher level's `fromSeq` is a child chunk seq (ADR-006
    §2), so the walk follows the first child down to level 1. None when
    a child is missing: the span is unknown.
    """
    seq, level = rec.get("fromSeq"), rec.get("level", 1)
    while level > 1 and seq is not None:
        level -= 1
        rows = client.query(space, hit["objectId"], "agent_chunks",
                            filter={"level": level, "seq": seq}, limit=1)
        seq = rows[0].get("fromSeq") if rows else None
    return seq


def covered_by_boot(rec, dataset, boot_min_seq, first_turn_seq=None):
    """Deep-history guard: a turn in the boot window's raw tail, or a
    chunk fully inside it, is already visible at full resolution.
    `first_turn_seq` is the chunk's oldest turn (`first_turn`); without
    it a level-1 chunk falls back to its own `fromSeq`, and a higher
    level, whose span is then unknown, counts as not covered.
    """
    if boot_min_seq is None:
        return False
    if dataset == "agent_turns":
        return rec.get("seq", -1) >= boot_min_seq
    if dataset == "agent_chunks":
        if first_turn_seq is None and rec.get("level", 1) <= 1:
            first_turn_seq = rec.get("fromSeq")
        return first_turn_seq is not None and first_turn_seq >= boot_min_seq
    return False


def frame_messages(query, memory_lines, history_lines):
    """Tool-result framing (§5): a synthetic `run_cell` — the loop's
    only declared tool — whose code is the real recall idiom, so the
    example teaches the exact surface an explicit recall uses. An
    invented tool name here reads as a failed/hallucinated call and
    the model apologizes for it (seen live, 2026-08-11). The result
    inlines the digest; no values.get stub — nothing is stored under
    this cell id, and a fabricated handle would be its own faulty
    signal.
    """
    sections = []
    if memory_lines:
        sections.append("Memories:\n" + "\n".join(memory_lines))
    if history_lines:
        sections.append("Related history:\n" + "\n".join(history_lines))
    if not sections:
        return []
    call_id = "autorecall_0"
    code = (
        "# auto-recall: passive memory pass over the new user message\n"
        'rec = use("agent:recall@v1").recall(use("agent:any@v1"), baoSpaceConfig)\n'
        f"rec.hydrate(rec.search({query!r}, scopes={list(INJECT_SCOPES)!r}))"
    )
    n = len(memory_lines) + len(history_lines)
    content = (f"Last value: [{n} (hit, record) pairs — digest:\n\n"
               + "\n\n".join(sections) + "]")
    return [
        {"role": "assistant",
         "parts": [{"type": "tool_call", "id": call_id, "name": "run_cell",
                    "args": {"code": code}}]},
        {"role": "user",
         "parts": [{"type": "tool_result", "call_id": call_id,
                    "content": content, "is_error": False}]},
    ]


@span()  # noqa: F821 - guest global
def plan(client, space, user_text, boot_min_seq=None, policy=None):
    """The injection plan for one turn: `{"messages": [...], "injected":
    [(hit, record), ...]}` — messages ready to splice before the user
    message, injected pairs feeding `log_roi`. Bumps accessCount on
    every injected memory item. Fail-open: recall must never break the
    turn.
    """
    try:
        return _plan(client, space, user_text, boot_min_seq, policy)
    except Exception:
        return {"messages": [], "injected": []}


def _plan(client, space, user_text, boot_min_seq, policy):
    p = dict(POLICY)
    p.update(policy or {})
    rec = use("recall@v1").recall(client, space)  # noqa: F821 - guest global
    reply = rec.search_reply(user_text, scopes=list(INJECT_SCOPES),
                             limit=(p["max_memory"] + p["max_history"]) * 2)
    floor = score_floor(reply, p)
    if floor is None:
        return {"messages": [], "injected": []}
    # a title hit (`match` set) scores BM25 in every mode — never gated in
    relevant = [h for h in reply["hits"]
                if not h.get("match") and h.get("score", 0) >= floor]
    mem_hits = [h for h in relevant if h.get("key") == "agent_memory_items"]
    hist_hits = [h for h in relevant if h.get("key") in _HISTORY_DATASETS]
    if not mem_hits and not hist_hits:
        return {"messages": [], "injected": []}

    pairs = rec.hydrate(mem_hits + hist_hits)
    budget = p["token_budget"]

    injected, mem_lines, bumped = [], [], []
    for h, r in pairs:
        if h["key"] != "agent_memory_items" or len(mem_lines) >= p["max_memory"]:
            continue
        line = memory_line(r)
        cost = approx_tokens(line)
        if cost > budget:
            break
        mem_lines.append(line)
        budget -= cost
        bumped.append(r)
        injected.append((h, r))

    hist_lines = []
    for h, r in pairs:
        if h["key"] not in _HISTORY_DATASETS or len(hist_lines) >= p["max_history"]:
            continue
        oldest = None
        if boot_min_seq is not None and h["key"] == "agent_chunks":
            oldest = first_turn(client, space, h, r)
        if covered_by_boot(r, h["key"], boot_min_seq, oldest):
            continue
        line = history_line(r, h["key"])
        cost = approx_tokens(line)
        if cost > budget:
            break
        hist_lines.append(line)
        budget -= cost

    msgs = frame_messages(user_text, mem_lines, hist_lines)
    if msgs:
        mem = use("memory@v1").memory(client)  # noqa: F821 - guest global
        for r in bumped:  # injected = recalled (§4.3)
            try:  # noqa: SIM105 - no contextlib in the guest; best-effort bump
                mem.bump_access(r["id"], r.get("accessCount", 0))
            except Exception:
                pass
    return {"messages": msgs, "injected": injected}


# --- ROI logging (ADR-007 §1b/§5: features earn their keep by measurement) ---

def referenced(context, replies):
    """Did any significant context word surface in the replies? A cheap
    drift signal, not a verdict.
    """
    text = " ".join(replies).lower()
    return any(w.lower() in text for w in _WORD.findall(context or ""))


def log_roi(client, space, injected, replies, ts):
    """One agent_roi_injections record per injected (hit, item) pair;
    the brain object comes from the hit pointer. Returns the number of
    records written. Best-effort per record: ROI is metrics
    bookkeeping — a hit whose object refuses the write (e.g. a stale
    index doc pointing at a retired store) is skipped, never fails
    the conversation.
    """
    n = 0
    for hit, item in injected:
        try:
            client.upsert_record(space, hit["objectId"], ROI_DATASET,
                                 f"{item['id']}:{ts}",
                                 {"itemId": item["id"], "ts": ts,
                                  "referenced": referenced(item.get("context", ""),
                                                           replies)})
            n += 1
        except client.AnyError:
            continue
    return n
