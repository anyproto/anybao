"""programs/gmailSync@v1 through the REAL guest kernel (ADR-012/016).

Pinned: the five clean_html passes on synthetic mail (fixtures with
real bodies are personal and stay out of git), the chunked full-sync
slice (idempotency skip, checkpoint-after-commit, profile historyId
captured BEFORE listing), the cooperative fuel governor, coalesced
incremental apply (adds/labels/deletes) over email_messages dataset
records (ADR-016: batch upsert, label diff, no stub creation), the
404-cursor fallback, the duplicate-sync_state dance (freshest wins,
stale deleted), and the object-era→dataset one-shot migration.
"""

import base64
import hashlib
import json
import re

import pytest
from connectorenv import connector_kernel

# --- fakes -------------------------------------------------------------------

class WireError(Exception):
    """Raise-able with wire attrs; kernelenv relays status/code so the
    guest's AnyError branches (progress@v1's 404 self-heal) see them.
    """

    def __init__(self, status, code, message=""):
        self.status = status
        self.code = code
        super().__init__(message or code)


class FakeAny:
    """The agent:any@v1 surface gmailSync touches, dict-backed.

    Mail lives as email_messages dataset records on a mailbox object
    (ADR-016): `mail` maps record id -> fields; upsert_records mimics
    the server's create/diff/skip (labelIds is the one mutable field).
    Progress rides the process registry (ADR-014 §2 swap): `processes`
    maps process id -> row, `process_frames` keeps every frame.
    """

    def __init__(self, mail=None, states=None, mailboxes=None, dataset_fields=None):
        self.mail = dict(mail or {})           # record id -> fields
        # dataset_fields: the email_messages def already exists with
        # these field keys (None: the first _create_dataset creates it)
        self.dataset_fields = dataset_fields
        self.fields_added = []
        self.states = list(states or [])       # sync_state object rows
        self.mailboxes = list(mailboxes or [])  # mailbox object rows
        self.types_created = []
        self.datasets_created = []
        self.dataset_drafts = []               # every _create_dataset draft
        self.deleted = []
        self.deleted_records = []
        self.upserts = []                      # every upsert_records call
        self.updates = []
        self.records = []
        self.trigger_patches = {}  # modify() $set ops on trigger records
        self.processes = {}      # process id -> registry row
        self.process_frames = []  # every register/progress/finish, in order
        self.chats = []          # chat_send calls (visible trigger nudges)
        self._n = 0

    # -- process registry (progress@v1 transport)
    def get_space(self, space):
        return {"id": space}     # identity: pids read "gmail-backfill.sp"

    def _process_register(self, body):
        self.process_frames.append(("register", dict(body)))
        self.processes[body["id"]] = {
            "identity": "acct1", "self": True, "id": body["id"],
            "kind": body["kind"], "title": body["title"],
            "scope": body["scope"], "target": body.get("target"),
            "state": "running", "done": 0, "total": None, "message": "",
            "error": None}
        return {"subscribers": 1}

    def _process_progress(self, pid, body):
        if pid not in self.processes:
            raise WireError(404, "process.not_found", "register first")
        self.process_frames.append(("progress", pid, dict(body)))
        row = self.processes[pid]
        if "done" in body:
            row["done"] = body["done"]
        if "total" in body:
            row["total"] = body["total"] or None
        if "message" in body:
            row["message"] = body["message"]
        row["state"], row["error"] = "running", None
        return {"subscribers": 1}

    def _process_finish(self, pid, body):
        if pid not in self.processes:
            raise WireError(404, "process.not_found", "register first")
        self.process_frames.append(("finish", pid, dict(body)))
        self.processes[pid]["state"] = body["status"]
        self.processes[pid]["error"] = body.get("error")
        return {"subscribers": 1}

    def list_processes(self):
        return [dict(r) for r in self.processes.values()]

    # -- catalog
    def list_types(self, space):
        return [{"id": "T_MAILBOX", "xKey": "mailbox"},
                {"id": "T_STATE", "xKey": "sync_state"}]

    def create_type(self, space, body):
        self.types_created.append(body["xKey"])
        return {"typeId": "T_" + body["xKey"], "xKey": body["xKey"],
                "created": False, "addedProps": {}}

    def _create_dataset(self, space, type_key, draft):
        self.datasets_created.append((type_key, draft["key"]))
        self.dataset_drafts.append(draft)
        created = self.dataset_fields is None
        if created:
            self.dataset_fields = [f["key"] for f in draft["fields"]]
        return {"datasetDefId": "ds1", "collection": "T_MAILBOX_email_messages",
                "created": created}

    def _list_datasets(self, space, type_key):
        return [{"id": "ds1", "key": "email_messages",
                 "fields": [{"id": "f_" + k, "key": k} for k in self.dataset_fields]}]

    def _add_dataset_field(self, space, type_key, def_id, field):
        assert def_id == "ds1"
        self.fields_added.append(field["key"])
        self.dataset_fields.append(field["key"])
        return {"fieldDefId": "f_" + field["key"]}

    # -- objects
    def query_objects(self, space, filter=None, limit=None, **kw):
        f = filter or {}
        if f.get("any.type") == "sync_state":
            return list(self.states)
        if f.get("any.type") == "mailbox":
            return list(self.mailboxes)
        if "mailbox.address" in f:
            return [r for r in self.mailboxes
                    if r["mailbox"]["address"] == f["mailbox.address"]]
        return []

    def bundle_child(self, space, bundle_id, seed, type_key=None, collections=None):
        assert (bundle_id, seed) == ("bao/v1", "bao/triggers/v1")
        return {"objectId": "anchor1"}

    def upsert_record(self, space, object_id, dataset, record_id, value):
        self.records.append((space, object_id, dataset, record_id, value))
        return {}

    def modify(self, space, body):
        assert body["dataset"] == "agent_triggers"
        for rec in body["records"]:
            for op in rec["ops"]:
                assert op["type"] == "$set" and op["path"]
                self.trigger_patches.setdefault(rec["id"], {})[op["path"]] = op["value"]
        return {}

    def trigger(self, tid):
        """The trigger record as the scheduler would read it."""
        rows = self.query("agentsp", "anchor1", "agent_triggers")
        return next(r for r in rows if r["id"] == tid)

    # -- dataset records (ADR-016)
    def query(self, space, object_id, dataset, filter=None, limit=None, **kw):
        if dataset == "agent_triggers":
            # the anchor's trigger records: every upsert_record that
            # landed there, latest value per id, plus modify() ops
            out = {}
            for (sp, oid, ds, rid, val) in self.records:
                if (sp, oid, ds) == (space, object_id, dataset):
                    out[rid] = {"id": rid, **val}
            for rid, patch in self.trigger_patches.items():
                if rid in out:
                    out[rid].update(patch)
            return list(out.values())
        assert dataset == "email_messages"
        f = filter or {}
        rid = f.get("id")
        if isinstance(rid, dict):
            wanted = set(rid.get("$in") or [])
            return [{"id": r, **v} for r, v in self.mail.items()
                    if r in wanted]
        return [{"id": r, **v} for r, v in self.mail.items()]

    def upsert_records(self, space, object_id, dataset, records,
                       page_size=None):
        self.upserts.append((space, object_id, dataset, list(records)))
        created = updated = skipped = 0
        for rec in records:
            rid, fields = rec["id"], dict(rec.get("fields") or {})
            if rid not in self.mail:
                created += 1
                self.mail[rid] = fields
            elif fields.get("labelIds") != self.mail[rid].get("labelIds") \
                    and "labelIds" in fields:
                updated += 1
                self.mail[rid]["labelIds"] = fields["labelIds"]
            else:
                skipped += 1
        return {"created": created, "updated": updated, "skipped": skipped,
                "rejections": []}

    def delete_records(self, space, object_id, dataset, record_ids):
        self.deleted_records.append((object_id, dataset, list(record_ids)))
        for rid in record_ids:
            self.mail.pop(rid, None)
        return {}

    def aggregate(self, space, pipeline, object_id=None, dataset=None):
        assert dataset == "email_messages"
        return {"records": [{"n": len(self.mail)}]}

    def create_object(self, space, body):
        self._n += 1
        oid = f"obj{self._n}"
        props = (body.get("initialProperties") or {})
        if "mailbox" in props:
            self.mailboxes.append({"id": oid, "createdAt": {"$date": self._n * 1000},
                                   "mailbox": dict(props["mailbox"])})
        if "sync_state" in props:
            self.states.append({"id": oid,
                                "sync_state": dict(props["sync_state"]),
                                "modifiedAt": {"$date": 100000}})
        return {"objectId": oid}

    def update_object(self, space, oid, body):
        self.updates.append((oid, body))
        for row in self.states:
            if row["id"] == oid and "sync_state" in body:
                row["sync_state"].update(body["sync_state"])
        return {"objectId": oid}

    def delete_object(self, space, oid):
        self.deleted.append(oid)
        self.states = [r for r in self.states if r["id"] != oid]
        self.mailboxes = [r for r in self.mailboxes if r["id"] != oid]
        return None

    def general_chat(self, space):
        return "chat1"

    def chat_send(self, space, chat_id, body):
        self.chats.append((space, chat_id, body))
        return {"id": f"msg{len(self.chats)}"}

    # convenience for asserts
    def state(self):
        return self.states[0]["sync_state"] if self.states else None


def seeded_state(**kw):
    """A current-era sync_state row (store marker + resolved mailbox) —
    omit `store` to model an object-era (pre-ADR-016) checkpoint.
    """
    st = {"cursor": "", "page_token": "", "synced_count": 0,
          "store": "email_messages", "mailbox_id": "mb1"}
    st.update(kw)
    return {"id": "st1", "modifiedAt": {"$date": 5000}, "sync_state": st}


def b64url(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def raw_msg(mid, subject="s", html="<p>hello</p>", labels=("INBOX",), headers=()):
    return {"id": mid, "threadId": "t" + mid, "labelIds": list(labels),
            "internalDate": "1786000000000", "snippet": "snip " + mid,
            "payload": {"mimeType": "multipart/alternative", "headers": [
                {"name": "From", "value": f"{mid}@example.com"},
                {"name": "To", "value": "me@example.com"},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": "Tue, 12 Aug 2026 10:00:00 +0200"},
                *({"name": k, "value": v} for k, v in headers),
            ], "parts": [{"mimeType": "text/html",
                          "body": {"data": b64url(html)}}]}}


PART_ERRORS = {
    403: {"error": {"code": 403, "message": "Quota exceeded for quota metric "
                    "'Total Query Cost' and limit 'Units per minute per user'",
                    "errors": [{"domain": "usageLimits", "reason": "rateLimitExceeded"}],
                    "status": "PERMISSION_DENIED"}},
    429: {"error": {"code": 429, "message": "Too many concurrent requests for user",
                    "errors": [{"reason": "rateLimitExceeded"}]}},
    404: {"error": {"code": 404, "message": "Requested entity was not found.",
                    "errors": [{"reason": "notFound"}]}},
}


def batch_response(raws, requested_body, part_status=None):
    """Gmail's multipart batch reply: one part per requested id, with
    Content-ID <response-itemN>. part_status: {id: [status, ...]} — one
    status per batch that asks for the id, the last one repeats; 200
    serves raws[id]. An id with no raw and no status gets no part.
    """
    ids = re.findall(r"messages/(\w+)\?format=", requested_body)
    parts = []
    for i, mid in enumerate(ids):
        script = (part_status or {}).get(mid)
        status = (script.pop(0) if len(script) > 1 else script[0]) if script else 200
        if status == 200 and mid not in raws:
            continue
        body = raws[mid] if status == 200 else PART_ERRORS[status]
        parts.append(f"--BB\r\nContent-Type: application/http\r\n"
                     f"Content-ID: <response-item{i}>\r\n\r\n"
                     f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n\r\n"
                     + json.dumps(body) + "\r\n")
    return {"status": 200, "url": "",
            "headers": {"content-type": "multipart/mixed; boundary=BB"},
            "body": "".join(parts) + "--BB--\r\n"}


ME = "me@example.com"
WORK = "work@example.com"


def frag(address):
    """The 8 hex characters that name an account in a trigger id and a
    progress job key (ADR-012 §2).
    """
    return hashlib.sha256(address.encode()).hexdigest()[:8]


JOB_ME = f"gmail-backfill-{frag(ME)}.sp"


def google_status(default=ME, others=(), old_runtime=False, connected=True):
    """What `oauth.status` answers (ADR-011 §11.4): the default account
    and the list. old_runtime: a host from before several accounts.
    """
    def answer(payload):
        asked = payload.get("account") or default
        known = [default, *others] if default else list(others)
        out = {"connected": connected and asked in known, "pending": False,
               "account": asked, "scopes": [], "grants": [], "expiresAt": None}
        if not old_runtime:
            out["accounts"] = [{"account": a, "default": a == default,
                                "scopes": [], "grants": []} for a in known]
        return out
    return answer


def gmail_fx(raws, pages=None, history=None, history_status=200, fuel=None,
             google=None, profile="Me@Example.com", part_status=None):
    """http/fuel/sleep effects for one scenario. pages: list of
    {"messages":[ids], "nextPageToken"?}; history: reply dict. google:
    the `oauth.status` answer (default: one connected account, ME).
    """
    calls = []
    google = google or google_status()

    def fx(name, payload):
        calls.append((name, payload))
        if name == "oauth.status":
            return google(payload)
        if name == "fuel.state":
            return {"remaining": (fuel.pop(0) if fuel else 50_000_000_000),
                    "budget": 50_000_000_000}
        if name == "time.now":
            return {"epoch": 1786600000.0}
        if name == "sleep":
            return {}
        url = payload.get("url", "")
        if name == "http.get":
            if "/profile" in url:
                return {"status": 200, "url": "", "headers": {},
                        "body": json.dumps({
                            "historyId": "H100",
                            "emailAddress": (profile(payload) if callable(profile)
                                             else profile)})}
            if "/history" in url:
                if history_status != 200:
                    return {"status": history_status, "url": "", "headers": {},
                            "body": json.dumps({"error": {"message": "expired"}})}
                return {"status": 200, "url": "", "headers": {},
                        "body": json.dumps(history)}
            if "/messages" in url:
                page = pages.pop(0)
                return {"status": 200, "url": "", "headers": {},
                        "body": json.dumps({
                            "messages": [{"id": i, "threadId": "t" + i}
                                         for i in page["messages"]],
                            "nextPageToken": page.get("nextPageToken"),
                            "resultSizeEstimate": 201})}
        if name == "http.post" and "batch/gmail" in url:
            return batch_response(raws, payload.get("body") or "", part_status)
        raise AssertionError(f"unhandled {name} {url}")

    fx.calls = calls
    return fx


def load(fx, fake):
    app = connector_kernel(effect=fx, any_client=fake)
    return app.use("gmailSync@v1")


# --- clean_html --------------------------------------------------------------

_TRACKER_LINK = ('<a href="https://click.example-tracker.com/r?u='
                 'https%3A%2F%2Fshop.example.com%2Forder%2F9%3Futm_source%3Dmail"'
                 ">your order</a>")
MAIL_HTML = """
<html><head><style>.x{}</style></head><body>
<div style="display:none;max-height:0">preheader teaser junk</div>
<table><tr><td><h1>Invoice ready</h1></td><td>Total: <b>€42</b></td></tr></table>
<img src="pixel.gif" width="1" height="1">
""" + _TRACKER_LINK + """
<a href="https://real.example.com/page?utm_source=nl&x=1">docs</a>
<div class="gmail_quote">On Tue, someone wrote: old quoted reply</div>
<p>Thanks!</p>
<p>--</p>
<p>Jane Doe, CEO</p>
</body></html>
"""


def test_clean_html_five_passes():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    out = mod.clean_html(MAIL_HTML)
    md, sig = out["markdown"], out["signature"]
    assert "preheader" not in md            # hidden block dropped
    assert "old quoted reply" not in md     # quote chain dropped
    assert "pixel.gif" not in md            # tracking pixel dropped
    assert "Invoice ready" in md and "€42" in md
    assert "| ---" not in md                # layout table flattened, no md table
    assert "(https://shop.example.com/order/9)" in md   # tracker unwrapped
    assert "utm_source=nl" not in md        # utm stripped from clean link
    assert "https://real.example.com/page" in md
    assert "Jane Doe" in sig and "Jane Doe" not in md   # signature split


def test_clean_html_strips_tracking_params_and_collapses_monsters():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    long_tail = "&otpToken=" + "Z" * 400
    html = ('<p><a href="https://www.linkedin.com/feed/update/urn:li:activity:74917'
            '?origin=NET&lipi=urn%3Ali%3Apage&midToken=AQH&midSig=161&trk=eml-card'
            '&trkEmail=eml-null&eid=ub3wz">post</a>'
            '<a href="https://ex.com/doc?utm_source=x&gclid=1&keep=1">doc</a>'
            f'<a href="https://ex.com/monster?body={"Q" * 400}{long_tail}">huge</a></p>')
    md = mod.clean_html(html)["markdown"]
    assert "midToken" not in md and "otpToken" not in md and "lipi" not in md
    assert "(https://www.linkedin.com/feed/update/urn:li:activity:74917)" in md
    assert "(https://ex.com/doc?keep=1)" in md      # non-tracking param kept
    assert "monster" not in md and "huge" in md     # collapsed to its text


def test_clean_html_unwraps_image_only_anchors():
    # an anchor whose whole content is a (stripped) image used to render
    # as [[ / [](…) artifacts
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    md = mod.clean_html('<a href="https://x.com/p"><img src="a.png" alt="pic"></a>'
                        '<p>body</p>')["markdown"]
    assert "[" not in md and "body" in md


def test_clean_html_footer_trim_cuts_notification_tail():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = "<p>PR #7 merged</p><p>You are receiving this because you commented.</p>"
    out = mod.clean_html(html)
    assert "PR #7 merged" in out["markdown"]
    assert "receiving this" not in out["markdown"]


def test_clean_html_weak_footer_marker_only_cuts_in_the_tail():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    body = "".join(f"<p>paragraph {i} of the newsletter body text</p>" for i in range(8))
    md = mod.clean_html(body + "<p>Unsubscribe from these emails</p>"
                        "<p>footer junk</p>")["markdown"]
    assert "paragraph 7" in md and "Unsubscribe" not in md and "footer junk" not in md
    # the same marker early in the body is content, not a footer
    md = mod.clean_html("<p>Unsubscribe requests go to the desk.</p>" + body)["markdown"]
    assert "Unsubscribe requests" in md and "paragraph 7" in md
    # German + case-insensitive
    md = mod.clean_html(body + "<p>ABBESTELLEN</p>")["markdown"]
    assert "ABBESTELLEN" not in md


def test_clean_html_mailto_links_are_left_alone():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    md = mod.clean_html('<p><a href="mailto:ann@ex.com?subject=hi&utm_source=x">Ann</a>'
                        "</p>")["markdown"]
    assert "(mailto:ann@ex.com?subject=hi&utm_source=x)" in md   # no hygiene on mailto


def test_clean_html_drops_every_quote_marker_and_cited_blockquotes():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = ("<p>new</p>"
            '<div class="yahoo_quoted">yahoo old</div>'
            '<div class="moz-cite-prefix">moz old</div>'
            '<div class="OutlookMessageHeader">outlook old</div>'
            '<blockquote type="cite">apple old</blockquote>'
            "<blockquote>plain quote stays</blockquote>")
    md = mod.clean_html(html)["markdown"]
    assert "new" in md and "plain quote stays" in md
    for gone in ("yahoo old", "moz old", "outlook old", "apple old"):
        assert gone not in md


def test_clean_html_hidden_blocks_and_pixels():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = ('<div style="max-height: 0px; overflow: hidden">preheader</div>'
            '<div style="DISPLAY: none">also hidden</div>'
            '<p>body <a href="https://x.com/t">'
            '<img src="px.gif" alt="tracker" width="1" height="1"></a></p>'
            '<p><a href="https://x.com/b"><img src="banner.png"></a></p>')   # alt-less
    md = mod.clean_html(html)["markdown"]
    assert "preheader" not in md and "also hidden" not in md
    assert md == "body"                            # both image anchors vanished cleanly


def test_clean_html_reanchors_query_and_keeps_fragment():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    md = mod.clean_html('<a href="https://ex.com/p?utm_source=a&keep=1#sec">l</a>')["markdown"]
    assert "(https://ex.com/p?keep=1#sec)" in md
    md = mod.clean_html('<a href="https://ex.com/p?utm_source=a&utm_medium=b">l</a>')["markdown"]
    assert "(https://ex.com/p)" in md              # nothing left → no dangling ? or &


def test_clean_html_byte_cap_cuts_pathological_bodies_without_failing():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = "<p>" + "a" * 299_990 + "</p><p>tail after the cap</p>"
    md = mod.clean_html(html)["markdown"]
    assert md.startswith("aaaa") and "tail after" not in md
    assert mod.clean_html("") == {"markdown": "", "signature": ""}
    assert mod.clean_html(None) == {"markdown": "", "signature": ""}


@pytest.fixture
def kernel_recursion_limit():
    # the wasm kernel runs CPython's default limit of 1000; pin the host to
    # it so a raised host limit can't hide a depth regression
    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    yield
    sys.setrecursionlimit(old)


def test_clean_html_survives_unclosed_tag_chains(kernel_recursion_limit):
    # BOB-98: html.parser has no implied end tags — 494 unclosed <div>s
    # (~2.5 KB, a Word/Outlook export shape) nest 494 deep and markdownify's
    # 2-frames-per-level recursion died under the kernel's 1000-frame limit.
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = "<div>" * 1500 + "deep text" + "</div>" * 1500
    md = mod.clean_html(html)["markdown"]
    assert md == "deep text"                       # chain collapsed losslessly
    html = "".join(f"<p>para {i}" for i in range(700))   # every p unclosed, own text
    md = mod.clean_html(html)["markdown"]
    for i in (0, 199, 200, 450, 699):
        assert f"para {i}" in md
    assert "para 698\n\npara 699" in md        # capped p's stay paragraphs, in order
    html = "".join("<font face=Arial>" * 5 for _ in range(200)) + "inline"
    assert mod.clean_html(html)["markdown"] == "inline"


def test_clean_html_survives_unmarked_reply_chain(kernel_recursion_limit):
    # a client without a recognised quote marker: each reply = div>blockquote
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = "<p>latest</p>" + "".join(
        f"<div><blockquote><p>reply {i}</p>" for i in range(400)) + "</blockquote></div>" * 400
    md = mod.clean_html(html)["markdown"]
    assert md.startswith("latest")
    assert "reply 0" in md and "reply 399" in md
    assert "> reply 0" in md                       # shallow quoting kept
    # quote depth capped: linear output, never more than 5 "> " per line
    # (uncapped, 400 replies made 403 KB of markdown in the kernel)
    assert len(md) < 30_000
    assert re.search(r"^(> ){6}", md, re.M) is None
    assert re.search(r"^(> ){5}reply 399", md, re.M)   # deep text still quoted, at the cap


def test_clean_html_quote_cap_leaves_shallow_quotes_alone():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    html = ("<blockquote><p>a</p><blockquote><p>b</p><blockquote><p>c</p>"
            "</blockquote></blockquote></blockquote>")
    md = mod.clean_html(html)["markdown"]
    assert "> a" in md and "> > b" in md and "> > > c" in md


def test_clean_html_depth_bound_keeps_shallow_structure():
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    md = mod.clean_html("<div><b>Hi</b></div><div><b>Bye</b></div>")["markdown"]
    assert md == "**Hi**\n\n**Bye**"              # div>inline is NOT collapsed
    md = mod.clean_html("<div><blockquote><p>quoted</p></blockquote></div>"
                        "<p>after</p>")["markdown"]
    assert md == "> quoted\n\nafter"              # blockquote itself never unwraps
    md = mod.clean_html("<div><div><p>one</p><p>two</p></div></div>")["markdown"]
    assert md == "one\n\ntwo"


def test_clean_html_falls_back_to_text_on_recursion_error(monkeypatch):
    # belt and braces: a shape neither pass anticipated still yields a record
    fake = FakeAny()
    mod = load(gmail_fx({}), fake)
    import markdownify
    def boom(*a, **k):
        raise RecursionError("maximum recursion depth exceeded")
    monkeypatch.setattr(markdownify, "markdownify", boom)
    out = mod.clean_html("<p>still <b>here</b></p><p>--</p><p>Sig</p>")
    assert "still" in out["markdown"] and "here" in out["markdown"]
    assert "**" not in out["markdown"]             # plain text, not markdown
    assert out["signature"] == "Sig"


# --- full-sync slice ---------------------------------------------------------

def test_full_slice_creates_skips_and_checkpoints():
    raws = {m: raw_msg(m) for m in ("m1", "m2", "m3")}
    fake = FakeAny(mail={"m2": {"labelIds": ["INBOX"]}})   # already synced
    fx = gmail_fx(raws, pages=[
        {"messages": ["m1", "m2"], "nextPageToken": "P2"},
        {"messages": ["m3"]}])
    out = load(fx, fake).sync_now("sp")
    assert out["mode"] == "full" and out["done"] is True
    assert out["made"] == 2 and out["skipped"] == 1 and out["failed"] == 0
    st = fake.state()
    assert st["cursor"] == "H100"           # profile historyId, pre-listing
    assert st["page_token"] == "" and st["synced_count"] == 2
    # records landed on the mailbox with cleaned bodies + derived keys
    assert set(fake.mail) == {"m1", "m2", "m3"}
    assert fake.mail["m1"]["body"] == "hello"
    assert fake.mail["m1"]["participants"] == ["m1@example.com",
                                               "me@example.com"]
    assert fake.mail["m1"]["internalDate"] == 1786000000000
    # ensure-resolve ran (ADR-016 §1 provisioning contract), mailbox
    # created from the normalized profile address and remembered
    assert fake.types_created == ["mailbox", "sync_state"]
    assert fake.datasets_created == [("mailbox", "email_messages")]
    assert fake.mailboxes[0]["mailbox"]["address"] == "me@example.com"
    assert st["mailbox_id"] == fake.mailboxes[0]["id"]
    assert st["store"] == "email_messages"
    # ADR-016 §1 amendment (SYN-179): notes index beside the body,
    # summary stays unmapped; both annotation fields are author-mutable
    # and NEVER in a sync upsert (edits must survive re-sync)
    draft = fake.dataset_drafts[0]
    assert draft["search"]["text"] == ["from", "body", "notes"]
    annot = {f["key"]: f for f in draft["fields"]
             if f["key"] in ("summary", "notes")}
    assert set(annot) == {"summary", "notes"}
    assert all(f["mutableBy"] == "author" for f in annot.values())
    assert not any("summary" in r or "notes" in r
                   for r in fake.mail.values())


def test_records_keep_the_bulk_mail_headers():
    raws = {"m1": raw_msg("m1", headers=[
                ("List-Unsubscribe", "<https://news.example.com/u?x=1>"),
                ("Precedence", "bulk")]),
            "m2": raw_msg("m2")}
    fake = FakeAny()
    load(gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}]), fake).sync_now("sp")
    assert fake.mail["m1"]["list_unsubscribe"] == "<https://news.example.com/u?x=1>"
    assert fake.mail["m1"]["precedence"] == "bulk"
    assert fake.mail["m2"]["list_unsubscribe"] == "" and fake.mail["m2"]["precedence"] == ""
    keys = [f["key"] for f in fake.dataset_drafts[0]["fields"]]
    assert "list_unsubscribe" in keys and "precedence" in keys
    assert fake.fields_added == []          # a fresh dataset declares them


def test_an_older_dataset_gets_the_new_fields_added():
    old = ["threadId", "from", "to", "cc", "subject", "date", "internalDate",
           "snippet", "labelIds", "body", "signature", "participants",
           "summary", "notes", "creator", "createdAt", "modifiedAt"]
    fake = FakeAny(dataset_fields=list(old))
    load(gmail_fx({"m1": raw_msg("m1")}, pages=[{"messages": ["m1"]}]), fake).sync_now("sp")
    assert fake.fields_added == ["list_unsubscribe", "precedence"]
    load(gmail_fx({}, history={"historyId": "H100"}), fake).sync_now("sp")
    assert fake.fields_added == ["list_unsubscribe", "precedence"]   # once


def test_tick_refuses_cleanly_when_run_budget_already_spent():
    # a conversation run can arrive nearly dry (seen live: two runs
    # died at the 50B wall) — entry check refuses before any write
    fake = FakeAny()
    out = load(gmail_fx({}, fuel=[1_000_000_000] * 3), fake).sync_now("sp")
    assert out == {"mode": "none", "fuelStop": True, "made": 0,
                   "done": False, "note": out["note"], "account": ME}
    assert "cron" in out["note"]
    assert fake.states == []                # nothing touched


def test_full_slice_fuel_governor_checkpoints_mid_chunk():
    ids = [f"m{i}" for i in range(30)]
    raws = {m: raw_msg(m) for m in ids}
    fake = FakeAny()
    # checks: entry, list page, pre-chunk, then one per message — fuel
    # dries up after 10 messages, the chunk breaks mid-way
    big, low = 50_000_000_000, 1_000_000_000
    fx = gmail_fx(raws, pages=[{"messages": ids}],
                  fuel=[big] * 13 + [low] * 10)
    out = load(fx, fake).sync_now("sp")
    assert out.get("fuelStop") is True and out["done"] is False
    assert out["made"] == 10                # stopped between messages
    assert len(fake.mail) == 10             # the partial chunk still landed
    assert fake.state()["synced_count"] == 10   # checkpointed before exit


def test_full_slice_fuel_stop_keeps_the_page_it_started_from():
    ids = [f"m{i}" for i in range(30)]
    raws = {m: raw_msg(m) for m in ids}
    fake = FakeAny(states=[seeded_state(page_token="P1")])
    big, low = 50_000_000_000, 1_000_000_000
    fx = gmail_fx(raws, pages=[{"messages": ids, "nextPageToken": "P2"},
                               {"messages": []}],
                  fuel=[big] * 14 + [low] * 10)
    out = load(fx, fake).sync_now("sp")
    assert out.get("fuelStop") is True and out["done"] is False
    assert 0 < out["made"] < 30
    st = fake.state()
    assert st["page_token"] == "P1"     # not P2: the rest of the page lists again
    assert st["synced_count"] == out["made"]
    # the next tick re-lists P1: what landed is skipped, the rest lands
    fx2 = gmail_fx(raws, pages=[{"messages": ids}])
    out2 = load(fx2, fake).sync_now("sp")
    assert out2["done"] is True
    assert out2["skipped"] == out["made"] and out2["made"] == 30 - out["made"]
    assert set(fake.mail) == set(ids)


def sleeps(fx):
    return [p["seconds"] for n, p in fx.calls if n == "sleep"]


def test_full_slice_throttled_part_retries_then_lands():
    raws = {m: raw_msg(m) for m in ("m1", "m2")}
    fake = FakeAny()
    fx = gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}],
                  part_status={"m2": [403, 200]})
    out = load(fx, fake).sync_now("sp")
    assert out["done"] is True and out["made"] == 2 and out["failed"] == 0
    assert "rateLimited" not in out
    assert sleeps(fx) == [5]                # the 403 throttle backoff


def test_full_slice_still_throttled_keeps_the_page_and_counts_no_failure():
    raws = {m: raw_msg(m) for m in ("m1", "m2", "m3")}
    fake = FakeAny(states=[seeded_state(page_token="P1")])
    fx = gmail_fx(raws, pages=[{"messages": ["m1", "m2", "m3"], "nextPageToken": "P2"},
                               {"messages": []}],
                  part_status={"m2": [403]})
    out = load(fx, fake).sync_now("sp")
    assert out["rateLimited"] is True and out["done"] is False
    assert out["made"] == 2 and out["failed"] == 0
    assert set(fake.mail) == {"m1", "m3"}   # the rest of the chunk landed
    assert sleeps(fx) == [5, 10, 20]
    st = fake.state()
    assert st["page_token"] == "P1"         # not P2: the page lists again
    assert st["synced_count"] == 2


def test_first_slice_stop_stays_a_full_sync():
    # a fresh sync's first slice stops: no page token to keep, so the
    # cursor must stay empty too, or the next tick turns incremental
    raws = {m: raw_msg(m) for m in ("m1", "m2")}
    fake = FakeAny()
    fx = gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}], part_status={"m2": [403]})
    out = load(fx, fake).sync_now("sp")
    assert out["rateLimited"] is True
    st = fake.state()
    assert st["cursor"] == "" and st["page_token"] == ""
    out2 = load(gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}]), fake).sync_now("sp")
    assert out2["mode"] == "full" and out2["done"] is True
    assert set(fake.mail) == {"m1", "m2"} and fake.state()["cursor"] == "H100"


def test_full_slice_gone_part_fails_without_retry():
    raws = {"m1": raw_msg("m1")}
    fake = FakeAny()
    fx = gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}],
                  part_status={"m2": [404]})
    out = load(fx, fake).sync_now("sp")
    assert out["made"] == 1 and out["failed"] == 1 and out["done"] is True
    assert sleeps(fx) == []


# --- incremental tick --------------------------------------------------------

def test_incremental_coalesces_and_applies():
    raws = {"m9": raw_msg("m9"), "m1": raw_msg("m1", labels=("INBOX", "STARRED"))}
    fake = FakeAny(mail={"m1": {"labelIds": ["INBOX"]},
                         "m2": {"labelIds": ["INBOX"]}},
                   states=[seeded_state(cursor="H100", synced_count=2)])
    history = {"historyId": "H200", "history": [
        {"messagesAdded": [{"message": {"id": "m9"}}]},
        {"labelsAdded": [{"message": {"id": "m1"}}]},
        {"messagesDeleted": [{"message": {"id": "m2"}}]},
        {"messagesAdded": [{"message": {"id": "mX"}}]},   # add+delete = noop
        {"messagesDeleted": [{"message": {"id": "mX"}}]},
    ]}
    # the scope oracle: m9 is in the q's scope
    out = load(gmail_fx(raws, pages=[{"messages": ["m9", "m1"]}],
                        history=history), fake).sync_now("sp")
    assert out["mode"] == "incremental" and out["done"] is True
    assert out["made"] == 1 and out["deleted"] == 1 and out["labels"] == 1
    assert fake.deleted_records == [("mb1", "email_messages", ["m2"])]
    assert "m9" in fake.mail                # add hydrated format=full
    assert fake.mail["m1"]["labelIds"] == ["INBOX", "STARRED"]  # label diff
    st = fake.state()
    assert st["cursor"] == "H200" and st["synced_count"] == 2  # +1 -1


def test_incremental_throttled_add_keeps_the_cursor():
    raws = {"m9": raw_msg("m9")}
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=2)])
    history = {"historyId": "H200", "history": [
        {"messagesAdded": [{"message": {"id": "m9"}}]}]}
    fx = gmail_fx(raws, pages=[{"messages": ["m9"]}], history=history,
                  part_status={"m9": [403]})
    out = load(fx, fake).sync_now("sp")
    assert out["rateLimited"] is True and out["done"] is False
    assert out["failed"] == 0 and "m9" not in fake.mail
    assert fake.state()["cursor"] == "H100"     # the window replays next tick


def test_incremental_throttled_label_change_keeps_the_cursor():
    raws = {"m1": raw_msg("m1", labels=("INBOX", "STARRED"))}
    fake = FakeAny(mail={"m1": {"labelIds": ["INBOX"]}},
                   states=[seeded_state(cursor="H100")])
    history = {"historyId": "H200", "history": [
        {"labelsAdded": [{"message": {"id": "m1"}}]}]}
    fx = gmail_fx(raws, history=history, part_status={"m1": [429]})
    out = load(fx, fake).sync_now("sp")
    assert out["rateLimited"] is True
    assert sleeps(fx) == [2, 4, 8]              # a 429 keeps the short backoff
    assert fake.state()["cursor"] == "H100"


def test_incremental_label_change_never_creates_stub_records():
    # a label flip on a message outside the synced scope must NOT
    # upsert — an absent id would CREATE a labels-only stub (ADR-016 §3)
    raws = {"mOut": raw_msg("mOut", labels=("TRASH",))}
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=1)])
    history = {"historyId": "H200", "history": [
        {"labelsAdded": [{"message": {"id": "mOut"}}]}]}
    out = load(gmail_fx(raws, history=history), fake).sync_now("sp")
    assert out["labels"] == 0
    assert "mOut" not in fake.mail
    assert fake.state()["cursor"] == "H200"


def test_incremental_add_outside_scope_is_skipped():
    # history.list is scope-blind: an excluded sender's arrival shows up
    # as messagesAdded — the scoped-list oracle keeps it out (the live
    # LinkedIn leak, 2026-08-13)
    raws = {"mLI": raw_msg("mLI")}
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=3)])
    history = {"historyId": "H200", "history": [
        {"messagesAdded": [{"message": {"id": "mLI"}}]}]}
    out = load(gmail_fx(raws, pages=[{"messages": ["other1", "other2"]}],
                        history=history), fake).sync_now("sp")
    assert out["made"] == 0 and out["outOfScope"] == 1
    assert "mLI" not in fake.mail
    assert fake.state()["cursor"] == "H200"   # cursor still advances


def test_incremental_cursor_404_resets_to_full_relist():
    fake = FakeAny(states=[seeded_state(cursor="H1", synced_count=7)])
    out = load(gmail_fx({}, history_status=404), fake).sync_now("sp")
    assert "fallback" in out and out["done"] is False
    st = fake.state()
    assert st["cursor"] == "" and st["synced_count"] == 7   # count kept


# --- sync_state dance --------------------------------------------------------

def test_duplicate_sync_states_freshest_wins_stale_deleted():
    stale = seeded_state(cursor="H1", synced_count=1)
    stale["id"] = "stOld"
    fresh = seeded_state(cursor="H100", synced_count=4)
    fresh["id"], fresh["modifiedAt"] = "stNew", {"$date": "1970-01-01T00:00:09Z"}
    fake = FakeAny(states=[stale, fresh])
    history = {"historyId": "H101", "history": []}
    out = load(gmail_fx({}, history=history), fake).sync_now("sp")
    assert "stOld" in fake.deleted
    assert out["cursor"] == "H101"
    assert fake.states[0]["id"] == "stNew"  # survivor carried the tick


def test_object_era_state_migrates_to_dataset_relist_once():
    # ADR-016 §5: a pre-dataset sync_state (no store marker) carries a
    # cursor minted for the OBJECT corpus — resuming it would tick
    # incrementally forever and never backfill the dataset. The marker
    # check wipes the checkpoint exactly once; the tick re-lists.
    fake = FakeAny(states=[{"id": "st1", "modifiedAt": {"$date": 5000},
                            "sync_state": {"cursor": "H50", "page_token": "",
                                           "synced_count": 83}}])
    out = load(gmail_fx({}, pages=[{"messages": []}]), fake).sync_now("sp")
    assert out["mode"] == "full"            # NOT incremental
    st = fake.state()
    assert st["store"] == "email_messages"  # marker set — a one-shot
    assert st["cursor"] == "H100"           # fresh capture, old H50 gone
    assert st["synced_count"] == 83         # count survives the wipe


# --- status ------------------------------------------------------------------

def test_status_reports_state_and_counts():
    fake = FakeAny(
        mail={"m1": {"labelIds": ["INBOX"]}},
        states=[seeded_state(cursor="H9", page_token="PT", synced_count=1,
                             last_q="newer_than:7d -from:x")])
    mod = load(gmail_fx({}), fake)
    out = mod.status("sp")
    # q = the arm's last_q verbatim — the coverage field; empty when
    # the state predates the arm (never-armed / legacy checkpoint)
    box = {"q": "newer_than:7d -from:x", "cursor": "H9", "pageToken": "PT",
           "syncedCount": 1, "skippedCount": 0, "skipped": [],
           "mailboxId": "mb1", "emailCount": 1}
    # a state from before accounts has no `account`: it answers for the
    # default one, and a read stamps nothing
    assert out == {"configured": True, **box, "account": ME,
                   "mailboxes": [{**box, "account": ""}]}
    assert fake.updates == []


# --- per-message isolation + the skipped worklist (BOB-98) -------------------

@pytest.fixture
def cleaner_boom(monkeypatch):
    """The real conversion path, failing only on bodies that carry BOOM —
    the stand-in for a message shape the cleaner cannot handle.
    """
    import markdownify
    real = markdownify.markdownify

    def boom(html, **kw):
        if "BOOM" in html:
            raise ValueError("cleaner choked")
        return real(html, **kw)
    monkeypatch.setattr(markdownify, "markdownify", boom)


def test_full_slice_skips_an_unprocessable_message_and_goes_on(cleaner_boom):
    raws = {"m1": raw_msg("m1"), "m2": raw_msg("m2", html="<p>BOOM</p>"),
            "m3": raw_msg("m3")}
    fake = FakeAny()
    out = load(gmail_fx(raws, pages=[{"messages": ["m1", "m2", "m3"]}]),
               fake).sync_now("sp")
    assert "error" not in out and out["done"] is True      # the tick succeeded
    assert out["made"] == 2 and out["failed"] == 1
    assert out["skippedMessages"] == ["m2"]
    assert set(fake.mail) == {"m1", "m3"}                  # m2 never landed
    st = fake.state()
    assert st["synced_count"] == 2 and st["skipped_count"] == 1
    assert json.loads(st["skipped"]) == [
        {"id": "m2", "error": "ValueError: cleaner choked"}]
    out = load(gmail_fx({}), fake).status("sp")
    assert out["syncedCount"] == 2 and out["skippedCount"] == 1
    assert out["skipped"][0]["id"] == "m2" and "choked" in out["skipped"][0]["error"]


def test_chain_hop_with_a_skipped_message_does_not_count_as_failure(cleaner_boom):
    raws = {"m1": raw_msg("m1"), "m2": raw_msg("m2", html="<p>BOOM</p>")}
    fake = FakeAny(states=[seeded_state(chain_gen=1, chain_failures=3)])
    out = load(gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}]),
               fake).main(chain_args(hop=4, gen=1))
    assert out["made"] == 1 and out["failed"] == 1 and "error" not in out
    assert fake.state()["chain_failures"] == 0             # breaker reset, not tripped


def test_incremental_skips_an_unprocessable_add_and_advances(cleaner_boom):
    raws = {"m9": raw_msg("m9", html="<p>BOOM</p>"), "m8": raw_msg("m8")}
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=5,
                                        skipped=json.dumps([{"id": "m9", "error": "old"}]),
                                        skipped_count=1)])
    history = {"historyId": "H200", "history": [
        {"messagesAdded": [{"message": {"id": "m9"}}]},
        {"messagesAdded": [{"message": {"id": "m8"}}]}]}
    out = load(gmail_fx(raws, pages=[{"messages": ["m9", "m8"]}], history=history),
               fake).sync_now("sp")
    assert out["done"] is True and out["made"] == 1 and out["skippedMessages"] == ["m9"]
    st = fake.state()
    assert st["cursor"] == "H200"                          # the window advanced
    assert st["skipped_count"] == 1                        # re-skip dedupes by id
    assert json.loads(st["skipped"]) == [
        {"id": "m9", "error": "ValueError: cleaner choked"}]   # reason refreshed


def test_retry_skipped_lands_fixed_keeps_failing_drops_gone(cleaner_boom):
    # m2 converts now, m3 still chokes, m4 is gone from Gmail
    raws = {"m2": raw_msg("m2"), "m3": raw_msg("m3", html="<p>BOOM</p>")}
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=7, skipped=json.dumps([
        {"id": "m2", "error": "old"}, {"id": "m3", "error": "old"},
        {"id": "m4", "error": "old"}]), skipped_count=3)])
    mod = load(gmail_fx(raws), fake)
    out = mod.retry_skipped("sp")
    assert out["retried"] == 2 and out["made"] == 1 and out["gone"] == 1
    assert out["stillSkipped"] == 1 and out["skippedCount"] == 1
    assert "m2" in fake.mail and "m3" not in fake.mail
    st = fake.state()
    assert st["synced_count"] == 8 and st["skipped_count"] == 1
    assert json.loads(st["skipped"]) == [{"id": "m3", "error": "ValueError: cleaner choked"}]
    assert st["cursor"] == "H100"                          # no re-list, cursor untouched
    assert mod.retry_skipped("sp")["stillSkipped"] == 1    # idempotent
    fake2 = FakeAny(states=[seeded_state(cursor="H100")])
    assert load(gmail_fx({}), fake2).retry_skipped("sp")["retried"] == 0


def test_retry_skipped_keeps_a_throttled_message_not_gone():
    raws = {"m2": raw_msg("m2")}
    fake = FakeAny(states=[seeded_state(cursor="H100", skipped=json.dumps([
        {"id": "m2", "error": "old"}, {"id": "m4", "error": "old"}]), skipped_count=2)])
    fx = gmail_fx(raws, part_status={"m2": [403], "m4": [404]})
    out = load(fx, fake).retry_skipped("sp")
    assert out["rateLimited"] is True and out["gone"] == 1
    assert out["stillSkipped"] == 1 and "m2" not in fake.mail
    assert json.loads(fake.state()["skipped"]) == [{"id": "m2", "error": "throttled"}]


# --- backfill chain ----------------------------------------------------------

def chain_args(hop=1, gen=1):
    return {"space": "sp", "q": "newer_than:1y", "chain": True,
            "triggerSpace": "agentsp", "gen": gen, "hop": hop}


def test_start_backfill_arms_hop_and_creates_progress():
    fake = FakeAny()
    mod = load(gmail_fx({}, pages=[{"messages": ["a", "b", "c"]}]), fake)
    out = mod.start_backfill("sp", "agentsp", q="newer_than:1y")
    assert out["armed"] is True and out["estimatedTotal"] == 3
    (space, obj, ds, rid, val) = fake.records[-1]
    assert (space, obj, ds) == ("agentsp", "anchor1", "agent_triggers")
    assert rid.startswith("gmailSyncBackfill-") and rid.endswith("-g1-h1")
    assert val["kind"] == "once" and val["args"]["chain"] is True
    assert val["args"]["triggerSpace"] == "agentsp"
    assert val["args"]["gen"] == 1
    # the chain, its hops and its bar belong to one account
    assert out["account"] == ME and val["args"]["account"] == ME
    assert rid == f"gmailSyncBackfill-sp-{frag(ME)}-g1-h1"
    prog = fake.processes[JOB_ME]
    assert prog["state"] == "running" and prog["kind"] == "agent"
    assert prog["title"] == f"Gmail backfill {ME}"


def test_start_backfill_accepts_spaceconfig_dicts():
    # THE 08-13 second prod bug: the docstring tells the agent to pass
    # baoSpaceConfig (and rows are valid spaceConfigs everywhere else),
    # but the chain sliced space[8:16] on the dict — KeyError
    # slice(8, 16, None). Rows and baoSpaceConfig must normalize to
    # plain id strings for trigger args and ids.
    fake = FakeAny()
    mod = load(gmail_fx({}, pages=[{"messages": ["a"]}]), fake)
    row = {"id": "bafyreidra6kbuntXYZ", "name": "Emails", "status": "active"}
    bao_cfg = {"spaceId": "agentsp", "chatId": "chat1"}
    out = mod.start_backfill(row, bao_cfg, q="newer_than:7d")
    assert out["armed"] is True
    (space, obj, ds, rid, val) = fake.records[-1]
    assert space == "agentsp"                    # normalized, not the dict
    assert rid == f"gmailSyncBackfill-ra6kbunt-{frag(ME)}-g1-h1"
    assert val["args"]["space"] == "bafyreidra6kbuntXYZ"
    assert val["args"]["triggerSpace"] == "agentsp"


def test_rearm_after_fired_chain_mints_fresh_trigger_ids():
    # THE 08-13 prod bug: a re-arm reused a hop id whose once-trigger
    # had already fired — the runner's lastRunAt survives upserts, so
    # the "armed" chain was dead. A new generation must never repeat
    # an old generation's ids, even with chain_hop stalled at the
    # breaker value.
    fake = FakeAny(states=[seeded_state(page_token="p1", chain_gen=1,
                                        chain_hop=5, chain_failures=5,
                                        last_q="newer_than:1y")])
    mod = load(gmail_fx({}, pages=[{"messages": ["a"]}]), fake)
    out = mod.start_backfill("sp", "agentsp", q="newer_than:1y")
    assert out["armed"] is True
    rid = fake.records[-1][3]
    assert rid.endswith("-g2-h6")              # new gen, no id reuse
    st = fake.state()
    assert st["chain_gen"] == 2 and st["chain_failures"] == 0
    assert st["page_token"] == "p1"            # same q: checkpoint resumes


def test_start_backfill_with_new_q_forces_full_relist():
    # THE 08-13 third prod bug: widening 7d→14d on a drained sync
    # no-oped — the cursor turned the chain into one incremental tick
    # that never listed the wider window, and the nudge said FINISHED
    # at the old count. A q change must drop cursor+page_token so the
    # chain re-lists the new scope (idempotency skips synced mail).
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=113,
                                        chain_gen=4, chain_hop=7,
                                        chain_failures=0,
                                        last_q="newer_than:7d")])
    mod = load(gmail_fx({}, pages=[{"messages": ["a", "b"]}]), fake)
    out = mod.start_backfill("sp", "agentsp", q="newer_than:14d")
    assert out["armed"] is True and out["estimatedTotal"] == 2
    st = fake.state()
    assert st["cursor"] == "" and st["page_token"] == ""   # scope reset
    assert st["last_q"] == "newer_than:14d"
    # and an unchanged-q re-arm right after does NOT reset again
    fake.state()["cursor"] = "H200"
    mod2 = load(gmail_fx({}, pages=[{"messages": ["a", "b"]}]), fake)
    mod2.start_backfill("sp", "agentsp", q="newer_than:14d")
    assert fake.state()["cursor"] == "H200"


def test_chain_hop_arms_next_before_work_and_updates_progress():
    ids = ["m1", "m2"]
    raws = {m: raw_msg(m) for m in ids}
    fake = FakeAny()   # fresh space: no cursor -> backlog -> arm next
    mod = load(gmail_fx(raws, pages=[{"messages": ids}]), fake)
    out = mod.main(chain_args(hop=1))
    assert out["chainArmed"] is True and out["made"] == 2
    armed = [r for r in fake.records
             if r[3].startswith("gmailSyncBackfill-") and r[3].endswith("-g1-h2")]
    assert len(armed) == 1                     # next hop armed exactly once
    assert out["notified"] is None             # mid-chain: no agent nudge
    prog = fake.processes["gmail-backfill.sp"]
    assert prog["state"] == "running" and prog["done"] == 2
    assert fake.state()["chain_failures"] == 0  # completed hop resets breaker


def test_chain_bar_counts_a_relisted_slice_once():
    # hop 1: m2 stays throttled, the slice keeps its page and counts
    # nothing; hop 2 lists the page again (m1 skipped, m2 made): the
    # bar reads 2, not 3
    raws = {m: raw_msg(m) for m in ("m1", "m2")}
    fake = FakeAny(states=[seeded_state(chain_gen=1, chain_failures=0)])
    status = {"m2": [403, 403, 403, 403, 200]}
    out1 = load(gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}], part_status=status),
                fake).main(chain_args(hop=1))
    assert out1["rateLimited"] is True and out1["relist"] is True
    assert fake.state()["chain_processed"] == 0
    out2 = load(gmail_fx(raws, pages=[{"messages": ["m1", "m2"]}], part_status=status),
                fake).main(chain_args(hop=2))
    assert out2["skipped"] == 1 and out2["made"] == 1
    assert fake.state()["chain_processed"] == 2
    assert fake.processes["gmail-backfill.sp"]["done"] == 2


def test_chain_ends_in_steady_state_arming_agent_nudge_only():
    fake = FakeAny(states=[seeded_state(cursor="H100", synced_count=2,
                                        chain_gen=1, chain_failures=0)])
    history = {"historyId": "H101", "history": []}
    mod = load(gmail_fx({}, history=history), fake)
    out = mod.main(chain_args(hop=7))
    assert out["chainDone"] is True and out["chainArmed"] is False
    assert not any(r[3].startswith("gmailSyncBackfill") for r in fake.records)
    # ADR-014 §4 (as amended): the drained chain ticked its final count,
    # then done() emitted the terminal frame — the row lingers as
    # state "done" and expires server-side, nothing to clean up.
    # done is PER-CHAIN (chain_processed): this steady-state hop
    # listed nothing new, so 0 — NOT the cumulative synced_count (2),
    # whose cross-generation drift overflowed the bar (1,161/980 live)
    prog = fake.processes["gmail-backfill.sp"]
    assert prog["state"] == "done" and prog["done"] == 0
    assert fake.state()["chain_processed"] == 0
    # the finished chain posts a VISIBLE message with agent.react the watcher
    # answers (the reaction rule, ADR-009 §8) — no trigger record
    (space, chat, body) = fake.chats[-1]
    assert (space, chat) == ("agentsp", "chat1")
    assert body["agent"] == {"name": "trigger:gmail-backfill", "done": True, "react": True}
    assert "FINISHED" in body["text"] and out["notified"] == "msg1"
    assert not any(r[3].startswith("gmailSyncNotify") for r in fake.records)


def test_chain_circuit_breaker_stops_after_failed_hops_and_notifies():
    fake = FakeAny(states=[seeded_state(chain_gen=1, chain_failures=5)])
    mod = load(gmail_fx({}), fake)
    out = mod.main(chain_args(hop=9))
    assert "circuit breaker" in out["error"]
    assert not any(r[3].startswith("gmailSyncBackfill") for r in fake.records)
    prog = fake.processes["gmail-backfill.sp"]
    assert prog["state"] == "failed"
    assert "circuit-breaker" in prog["error"]["message"]
    assert fake.state()["chain_hop"] == 9      # bookkeeping stays truthful
    (space, chat, body) = fake.chats[-1]
    assert (space, chat) == ("agentsp", "chat1")
    assert body["agent"] == {"name": "trigger:gmail-backfill", "done": True, "react": True}
    assert "STOPPED" in body["text"] and out["notified"] == "msg1"


def test_stop_backfill_disarms_pending_hop_keeps_checkpoint():
    # a chain mid-drain: hop 3 fired and armed hop 4 (pending)
    fake = FakeAny(states=[seeded_state(cursor="H1", page_token="p3",
                                        synced_count=600, chain_gen=2,
                                        chain_hop=3, chain_failures=0)])
    mod = load(gmail_fx({}), fake)
    prefix = "gmailSyncBackfill-sp-g2-"   # short names pass through _tid_frag whole
    for hop, fired in ((3, True), (4, False)):
        fake.upsert_record("agentsp", "anchor1", "agent_triggers",
                           f"{prefix}h{hop}", {
            "kind": "once", "program": "connectors:gmailSync@v1",
            "args": chain_args(hop=hop, gen=2), "enabled": not fired})
    fake.upsert_record("agentsp", "anchor1", "agent_triggers",
                       "gmailSyncBackfill-other-g2-h4", {
        "kind": "once", "enabled": True})   # another space's chain
    out = mod.stop_backfill("sp", "agentsp")
    assert out["stopped"] is True and out["disarmed"] == [f"{prefix}h4"]
    assert fake.trigger(f"{prefix}h4")["enabled"] is False
    assert fake.trigger("gmailSyncBackfill-other-g2-h4")["enabled"] is True
    st = fake.state()
    assert st["chain_gen"] == 3 and st["chain_failures"] == 0
    assert (st["cursor"], st["page_token"], st["synced_count"]) == ("H1", "p3", 600)
    assert out["syncedCount"] == 600 and out["pageToken"] == "p3"
    prog = fake.processes["gmail-backfill.sp"]
    assert prog["state"] == "failed" and "stopped" in prog["error"]["message"]
    # no agent nudge: stop is a conversation action, the agent replies itself
    assert fake.chats == []


def test_stop_backfill_without_chain_is_a_noop():
    fake = FakeAny(states=[seeded_state()])
    mod = load(gmail_fx({}), fake)
    out = mod.stop_backfill("sp", "agentsp")
    assert out["stopped"] is False and out["disarmed"] == []
    assert fake.state().get("chain_gen") is None
    assert "gmail-backfill.sp" not in fake.processes


def test_stale_generation_hop_exits_without_tick_or_arm():
    # the hop a stop (or a re-arm) superseded fires late: it must
    # neither list mail nor arm a successor — the live gen owns the chain
    fake = FakeAny(states=[seeded_state(page_token="p1", chain_gen=3,
                                        chain_hop=2)])
    calls = []
    def fx(name, payload):
        calls.append(name)
        return gmail_fx({}, pages=[{"messages": []}])(name, payload)
    mod = load(fx, fake)
    out = mod.main(chain_args(hop=3, gen=2))
    assert out["stale"] is True and out["chainArmed"] is False
    assert out["chainGen"] == 3
    assert not any(r[3].startswith("gmailSyncBackfill") for r in fake.records)
    assert not any(n.startswith("http") for n in calls)
    assert fake.state()["chain_hop"] == 2     # bookkeeping untouched
    # the live generation still runs
    out = mod.main(chain_args(hop=3, gen=3))
    assert "stale" not in out


# --- several mailboxes in one space (ADR-012 §2, ADR-011 §11) -----------------

def two_accounts(**kw):
    """Effects for a host with two connected accounts, ME the default.
    Gmail's profile answers for the account the credential names.
    """
    return gmail_fx(
        kw.pop("raws", {}), google=google_status(default=ME, others=[WORK]),
        profile=lambda payload: payload["credential"].get("account", ME), **kw)


def accounts_named(fx):
    """The account each Google request of the scenario named."""
    return [payload["credential"].get("account") for name, payload in fx.calls
            if name.startswith("http.")]


def state_of(fake, address):
    return next(r["sync_state"] for r in fake.states
                if r["sync_state"].get("account") == address)


def test_two_accounts_sync_into_two_mailboxes_with_their_own_state():
    raws = {m: raw_msg(m) for m in ("m1", "w1", "w2")}
    fake = FakeAny()
    fx = two_accounts(raws=raws, pages=[{"messages": ["m1"]},
                                        {"messages": ["w1", "w2"]}])
    mod = load(fx, fake)
    out = mod.sync_now("sp")
    assert out["done"] is True and out["made"] == 1 and out["account"] == ME
    n = len(fx.calls)
    out = mod.sync_now("sp", account="Work@Example.com")
    assert out["done"] is True and out["made"] == 2 and out["account"] == WORK
    # one address through the whole tick: every request names it, also
    # for the default account, which the caller did not name
    assert set(accounts_named(fx)[:3]) == {ME}
    work_calls = [p["credential"].get("account") for name, p in fx.calls[n:]
                  if name.startswith("http.")]
    assert work_calls and set(work_calls) == {WORK}
    # one mailbox object and one state per address
    boxes = {b["mailbox"]["address"]: b["id"] for b in fake.mailboxes}
    assert set(boxes) == {ME, WORK}
    assert state_of(fake, ME)["mailbox_id"] == boxes[ME]
    assert state_of(fake, WORK)["mailbox_id"] == boxes[WORK]
    assert state_of(fake, ME)["synced_count"] == 1
    assert state_of(fake, WORK)["synced_count"] == 2
    assert fake.deleted == []          # "newest wins" never crosses accounts
    # each account's mail went to its own mailbox object
    landed = {obj: [r["id"] for r in recs] for _, obj, _, recs in fake.upserts}
    assert landed == {boxes[ME]: ["m1"], boxes[WORK]: ["w1", "w2"]}

    st = mod.status("sp")
    assert st["account"] == ME and st["syncedCount"] == 1
    assert sorted(b["account"] for b in st["mailboxes"]) == [ME, WORK]
    st = mod.status("sp", account=WORK)
    assert st["configured"] is True and st["syncedCount"] == 2
    assert st["mailboxId"] == boxes[WORK]
    assert mod.status("sp", account="nobody@example.com")["configured"] is False


def test_a_state_from_before_accounts_is_stamped_from_its_mailbox():
    # the old state synced another address than today's default: it keeps
    # that mailbox, and the default account gets a state of its own
    fake = FakeAny(
        states=[seeded_state(cursor="H9", synced_count=7)],
        mailboxes=[{"id": "mb1", "createdAt": {"$date": 1},
                    "mailbox": {"address": "old@example.com"}}])
    mod = load(two_accounts(pages=[{"messages": []}]), fake)
    out = mod.sync_now("sp")
    assert out["mode"] == "full" and out["account"] == ME
    old = next(r["sync_state"] for r in fake.states if r["id"] == "st1")
    assert old["account"] == "old@example.com"
    assert (old["cursor"], old["synced_count"]) == ("H9", 7)   # untouched
    assert state_of(fake, ME)["mailbox_id"] != "mb1"
    assert fake.deleted == []

    # no mailbox to read the address from: the default account's
    fake = FakeAny(states=[seeded_state(mailbox_id="")])
    mod = load(two_accounts(pages=[{"messages": []}]), fake)
    mod.sync_now("sp", account=WORK)
    assert next(r["sync_state"] for r in fake.states
                if r["id"] == "st1")["account"] == ME
    assert state_of(fake, WORK)["account"] == WORK


def test_several_accounts_and_no_default_ask_for_one():
    fake = FakeAny()
    fx = gmail_fx({}, google=google_status(default=None, others=[ME, WORK]))
    out = load(fx, fake).sync_now("sp")
    assert out["mode"] == "none" and out["done"] is False
    assert "account=" in out["error"] and "set_default" in out["error"]
    assert fake.states == [] and accounts_named(fx) == []


def test_a_named_account_that_is_not_connected_syncs_nothing():
    fake = FakeAny()
    fx = two_accounts()
    out = load(fx, fake).sync_now("sp", account="nobody@example.com")
    assert out["error"] and out["done"] is False
    assert fake.states == [] and accounts_named(fx) == []


def test_a_profile_of_another_address_never_gets_this_accounts_mailbox():
    # a runtime from before several accounts cannot pin a request to an
    # address: the profile is the check that the mail is the state's
    fake = FakeAny()
    fx = gmail_fx({}, google=google_status(old_runtime=True),
                  profile="someone.else@example.com")
    out = load(fx, fake).sync_now("sp")
    assert out["error"] and out["made"] == 0
    assert fake.mailboxes == [] and fake.upserts == []


def test_an_old_runtime_syncs_its_one_account_and_refuses_a_named_one():
    raws = {"m1": raw_msg("m1")}
    fake = FakeAny()
    fx = gmail_fx(raws, pages=[{"messages": ["m1"]}],
                  google=google_status(old_runtime=True))
    mod = load(fx, fake)
    out = mod.sync_now("sp")
    assert out["done"] is True and out["account"] == ME
    # it ignores `account`, so none is sent
    assert set(accounts_named(fx)) == {None}
    out = mod.sync_now("sp", account=WORK)
    assert "older" in out["error"]
    assert len(fake.states) == 1


def test_a_cron_with_an_account_and_one_without():
    raws = {m: raw_msg(m) for m in ("m1", "w1")}
    fake = FakeAny()
    fx = two_accounts(raws=raws, pages=[{"messages": ["w1"]}, {"messages": ["m1"]}])
    mod = load(fx, fake)
    assert mod.main({"space": "sp", "account": WORK})["account"] == WORK
    # no account in the args (a trigger from before accounts, the brain's
    # cron): the default account, resolved at this tick
    assert mod.main({"space": "sp"})["account"] == ME
    assert state_of(fake, WORK)["synced_count"] == 1
    assert state_of(fake, ME)["synced_count"] == 1


def test_each_account_has_its_own_chain_and_stop_touches_only_it():
    fake = FakeAny()
    fx = two_accounts(pages=[{"messages": ["a"]}, {"messages": ["b", "c"]}])
    mod = load(fx, fake)
    mine = mod.start_backfill("sp", "agentsp")
    work = mod.start_backfill("sp", "agentsp", account=WORK)
    assert mine["trigger"] == f"gmailSyncBackfill-sp-{frag(ME)}-g1-h1"
    assert work["trigger"] == f"gmailSyncBackfill-sp-{frag(WORK)}-g1-h1"
    assert fake.trigger(work["trigger"])["args"]["account"] == WORK
    assert fake.processes[f"gmail-backfill-{frag(WORK)}.sp"]["title"] == (
        f"Gmail backfill {WORK}")
    # a hop that was armed before accounts: no account in its id or args.
    # It follows the default account, so it is ME's, never WORK's.
    legacy = "gmailSyncBackfill-sp-g1-h9"
    fake.upsert_record("agentsp", "anchor1", "agent_triggers", legacy, {
        "kind": "once", "program": "connectors:gmailSync@v1",
        "args": chain_args(hop=9), "enabled": True})

    out = mod.stop_backfill("sp", "agentsp", account=WORK)
    assert out["stopped"] is True and out["disarmed"] == [work["trigger"]]
    assert out["account"] == WORK
    assert fake.trigger(mine["trigger"])["enabled"] is True
    assert fake.trigger(legacy)["enabled"] is True
    assert state_of(fake, WORK)["chain_gen"] == 2
    assert state_of(fake, ME)["chain_gen"] == 1

    out = mod.stop_backfill("sp", "agentsp")
    assert sorted(out["disarmed"]) == sorted([mine["trigger"], legacy])
    assert state_of(fake, ME)["chain_gen"] == 2


def test_a_chain_hop_runs_for_the_account_it_was_armed_for():
    raws = {"w1": raw_msg("w1")}
    fake = FakeAny()
    fx = two_accounts(raws=raws, pages=[{"messages": ["w1"]}, {"messages": ["w1"]}])
    mod = load(fx, fake)
    mod.start_backfill("sp", "agentsp", account=WORK)
    n = len(fx.calls)
    out = mod.main({**chain_args(), "account": WORK})
    assert out["account"] == WORK and out["made"] == 1
    hop_calls = [p["credential"].get("account") for name, p in fx.calls[n:]
                 if name.startswith("http.")]
    assert hop_calls and set(hop_calls) == {WORK}
    # the next hop is armed for the same account, under its own id
    nxt = f"gmailSyncBackfill-sp-{frag(WORK)}-g1-h2"
    assert fake.trigger(nxt)["args"]["account"] == WORK
    assert fake.processes[f"gmail-backfill-{frag(WORK)}.sp"]["done"] == 1
