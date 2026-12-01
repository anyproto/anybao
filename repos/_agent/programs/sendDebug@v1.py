"""Send the debug trace of a run, zipped, as a message into a chat.

`dbg = use("agent:sendDebug@v1")`; `dbg.send(spaceConfig, chat_id)`
zips the last finished conversation run (or `run="run_<id>"`, or a
list) and posts it into THAT chat as a file. The zip holds everything
the run read and wrote, private content included: the user names the
chat first, every time. Config `debug.send: false` blocks every send.
"""

# ADR-023 §7 (Off-box, one run). The package is built in the guest from
# the trace views only (`trace.query` pages + `trace.effect_get` for
# spilled bodies + `trace.stats`), so the trace fence (§9) is untouched.
# The UI's "send traces" action runs `main` with {space, chatId, run}.

import io
import json
import zipfile

__any_tool__ = True  # agent-callable (ADR-010 §4)

_KEY = "debug.send"
_PAGE = 200                        # records per trace.query page
_MAX_RUNS = 5                      # runs per package
_RESOLVE_CAP = 16 * 1024 * 1024    # spilled bodies re-hydrated per package
_AGENT = "bao"


class DebugSendOff(Exception):
    """`debug.send` is false in the agent config: nothing is sent."""


def _enabled():
    # absent = on; an unreadable store refuses (the switch must hold)
    try:
        value = effect("config.get", {"key": _KEY})["value"]  # noqa: F821 - guest global
    except EffectError as e:  # noqa: F821 - guest global
        if "no config value" in str(e):
            return True
        raise
    return value is not False


def _run_ids(run):
    if run is None:
        # the current run has no summary yet: the newest row is the
        # last FINISHED conversation
        rows = effects.runs("toolcaller", limit=1)  # noqa: F821 - guest global
        if not rows:
            raise ValueError("no finished conversation run to send; pass run=\"run_<id>\"")
        return [rows[0]["id"]]
    ids = [run] if isinstance(run, str) else list(run)
    if not ids or not all(isinstance(r, str) and r.startswith("run_") for r in ids):
        raise ValueError("run is a run id (\"run_<id>\") or a list of them")
    if len(ids) > _MAX_RUNS:
        raise ValueError(f"at most {_MAX_RUNS} runs per package")
    return ids


def _spilled(rec):
    # a text spill is a bare {__blob, bytes}; a raw blob carries `mime`
    # and stays a reference (ADR-026 §2)
    n = 0
    for key in ("input", "output"):
        v = rec.get(key)
        if isinstance(v, dict) and "__blob" in v and "mime" not in v:
            n += int(v.get("bytes") or 0)
    return n


def _records(run_id, budget):
    """The run's records in seq order, spilled bodies re-hydrated while
    `budget["left"]` lasts → (records, unresolved count)."""
    out, unresolved, after = [], 0, None
    while True:
        match = {"runId": run_id}
        if after is not None:
            match["id"] = {"$gt": after}
        page = effects.query(  # noqa: F821 - guest global
            [{"$match": match}, {"$sort": {"id": 1}}, {"$limit": _PAGE}])
        for doc in page:
            after = doc.get("id")
            rec = {k: v for k, v in doc.items() if k not in ("id", "runId")}
            size = _spilled(rec)
            if size and size <= budget["left"]:
                rec = effects.get(rec["seq"], run=run_id)  # noqa: F821 - guest global
                budget["left"] -= size
            elif size:
                unresolved += 1
            out.append(rec)
        if len(page) < _PAGE:
            return out, unresolved


def _clip(s, n=160):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _failed(err):
    if not err:
        return ""
    return f" — FAILED {_clip(err.get('message') if isinstance(err, dict) else err)}"


def _timeline(run_id, records, stats):
    run = (stats or {}).get("run") or {}
    lines = [f"# {run_id}", "",
             f"program: {run.get('program')} · status: {run.get('status')} · "
             f"model: {run.get('model')} · {run.get('durationMs')} ms", ""]
    if run.get("error"):
        lines += [f"error: {_clip(run['error'], 400)}", ""]
    for r in records:
        kind = r.get("kind")
        if kind == "effect":
            cls = (r.get("meta") or {}).get("class")
            err = r.get("error")
            if cls != "mutate" and not err:
                continue
            mark = "*" if cls == "mutate" else " "
            tail = _failed(err)
            lines.append(f"- {r.get('seq')} {mark}{r.get('effect')}{tail}")
        elif kind == "span" and r.get("phase") != "begin":
            tail = _failed(r.get("error"))
            lines.append(f"- {r.get('seq')} [{r.get('name')}]{tail}")
        elif kind == "cell":
            lines.append(f"- {r.get('seq')} cell {'ok' if r.get('ok') else 'FAILED'}")
    return "\n".join(lines) + "\n"


def _package(ids, note):
    budget = {"left": _RESOLVE_CAP}
    manifest = {"schema": "bao-debug/1", "createdAt": now(), "note": note,  # noqa: F821 - guest global
                "runs": []}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for run_id in ids:
            records, unresolved = _records(run_id, budget)
            if not records:
                raise ValueError(f"unknown or expired run {run_id}")
            stats = effects.stats(run_id)  # noqa: F821 - guest global
            z.writestr(f"{run_id}/records.jsonl",
                       "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
            z.writestr(f"{run_id}/summary.json",
                       json.dumps(stats, ensure_ascii=False, indent=1))
            z.writestr(f"{run_id}/TIMELINE.md", _timeline(run_id, records, stats))
            run = (stats or {}).get("run") or {}
            manifest["runs"].append({
                "id": run_id, "program": run.get("program"),
                "status": run.get("status"), "records": len(records),
                "unresolvedSpills": unresolved})
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return buf.getvalue(), manifest


def _send(space, chat_id, run, note):
    if not _enabled():
        raise DebugSendOff(
            f"sending debug traces is turned off (config `{_KEY}` is false): "
            "nothing was sent. Tell the user; do not work around it.")
    if not space or not chat_id:
        raise ValueError("name the chat: send(spaceConfig, chat_id) — ask the user "
                         "where the traces go")
    ids = _run_ids(run)
    data, manifest = _package(ids, note)
    c = use("any@v1")  # noqa: F821 - guest global
    name = (ids[0] if len(ids) == 1 else f"runs_{len(ids)}") + "_trace.zip"
    info = c.attach_file(space, chat_id, name,
                         blob.from_bytes(data, "application/zip"))  # noqa: F821 - guest global
    uri = info["uri"]
    parts = [f"{m['id']} ({m['program']}, {m['status']})" for m in manifest["runs"]]
    text = f"Debug traces: {', '.join(parts)} — [{name}]({uri})"
    if note:
        text += f"\n{note}"
    out = {"file": uri, "name": name, "bytes": len(data), "runs": manifest["runs"]}
    try:
        sent = c.chat_send(space, chat_id, {
            "text": text, "agent": {"name": _AGENT, "done": True},
            "attachments": {"a0": {"type": "link", "link": uri}}})
    except Exception as e:  # noqa: BLE001 - any@v1's guard is a ValueError
        # the chat this run answers in takes the reply only: the file is
        # on the chat, the reply carries its link
        if "chat you are answering in" not in str(e):
            raise
        return {**out, "sent": False,
                "next": "the file is attached to this chat; link it in your reply: "
                        f"[{name}]({uri})"}
    return {**out, "sent": True, "recordIds": (sent or {}).get("recordIds")}


@span("sendDebug.send", kind="mutator")  # noqa: F821 - guest global
def send(spaceConfig, chat_id, run=None, note=None):
    """Zip the trace of a run and post it into a chat → {sent, file, name, bytes, runs, recordIds}.

    `spaceConfig` + `chat_id` name the chat the USER chose (its
    `general_chat(spaceConfig)`); never pick one yourself. `run`: a run
    id, a list of up to 5, or None = the last finished conversation run
    (the reply before this message). `note`: one line on what went
    wrong, posted with the file. The zip holds, per run,
    `records.jsonl` (every trace record: prompts, replies, tool inputs
    and outputs), `summary.json` and `TIMELINE.md`. `sent: false` +
    `next` = the target is the chat you are answering in: link `file`
    in your reply. Raises `DebugSendOff` when config `debug.send` is
    false: say so and stop."""
    return _send(spaceConfig, chat_id, run, note)


def main(args):
    # the UI's "send traces" action (ADR-023 §7): {space, chatId, run?, note?}
    args = args or {}
    return _send(args.get("space"), args.get("chatId"), args.get("run"), args.get("note"))
