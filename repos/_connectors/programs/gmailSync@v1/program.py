# ADR-012 §2, ADR-016, ADR-012 §4
"""Gmail → space sync: chunked full sync, history ticks, clean_html.

How to sync and how to read the synced mail: any's `get_skill("gmailSync")`.
One tick per invocation: a bounded full-sync slice while the backlog
drains, then coalesced `history.list` increments, fuel as the governor.
Mail lands as `email_messages` records on a per-address `mailbox`
object, record id = Gmail message id, body = clean_html markdown. One
mailbox per connected Google account: every entry point takes
account="a@b.c"; none = the default account. Cron: an agent_triggers
record, kind "cron", program "connectors:gmailSync@v1", args {"space",
"q"?, "account"?}. `start_backfill` arms a self-chaining once-trigger,
`stop_backfill` disarms it, `retry_skipped` re-runs skipped mail.
"""

# ADR-012 (algorithm, clean_html, chain) + ADR-016 (dataset storage)
# are the contract; §-refs inline. gmail@v1 stays the thin API wrapper
# (listing/labels + credential); hydration is our own 25-part
# multipart batch (>~25 concurrent parts trips Gmail's per-user limit).

__any_tool__ = True  # agent-callable (ADR-010 §4)
__any_collections__ = {"connector": {}}  # in the app's Connectors list (ADR-010 §4a)

import hashlib
import re
from email.utils import getaddresses  # tier-1 stdlib (ADR-012 §6)

_gm = use("gmail@v1")  # noqa: F821 - `use` is the guest global; same repo
_auth = use("googleAuth@v1")  # noqa: F821 - which account a tick works for
_any = use("agent:any@v1")  # noqa: F821 - cross-repo dep, alias-qualified (ADR-009)
_prog = use("agent:progress@v1")  # noqa: F821 - progress interface (ADR-014)
_tomd = use("agent:toMarkdown@v1")  # noqa: F821 - the html converter (ADR-031 §2)

_DEFAULT_Q = "newer_than:1y"  # §2: whole-history is opt-in
_SLICE = 200                  # §2: soft cap per tick (trace containment)
_HYDRATE_CHUNK = 25           # §2: >~25 concurrent parts → inner 429s
_FUEL_FLOOR = 4_000_000_000   # checkpoint when remaining drops below;
# checked at tick entry, between list pages, and per MESSAGE in the
# write loops — one message (fetch+clean+write) stays well under this,
# so a check failure can never strand a half-converted chunk. The
# budget is per RUN: a conversation calling sync_now shares its 250B
# across every turn (seen live: two runs died at the wall before the
# entry/per-message checks existed).
_HTML_CAP = 300_000           # pathological bodies; clean_html input cap
_BOUNDARY = "anybao_gmail_sync"

# ADR-016 §1 / ADR-027 §2: the mailbox type declares the email_messages
# dataset (one part, key `email_messages`); one mailbox object per
# synced address hosts the records, in the collection the declaration
# reports — every read and write names the key. The type is LISTED
# (not hidden): a mailbox is user data the client reaches through
# Collections and opens as its inbox layout (ADR-016 §1).
MAILBOX_TYPE = {
    "name": "Mailbox", "xKey": "mailbox",
    "icon": {"glyph": "mail"},
    "properties": [{"name": "address"}],
}
_DATASET = "email_messages"
EMAIL_DATASET = {
    "key": _DATASET, "displayName": "Email messages",
    "idRule": "user",          # record id = Gmail message id (ADR-016 §1)
    "deleteBy": "author", "skipHistory": True,
    # scope "email": recall queries it explicitly (recall@v1 default
    # scopes include it); keeps raw mail out of basic content search.
    # text is multi-field (SYN-179), joined in mapping order: the
    # sender leads (head of the doc survives the embedder's input
    # clamp), then body, then user notes; summary stays unindexed
    # (derived from body, regenerates). ADR-016 §1 as amended 2026-08-25.
    "search": {"title": "subject", "text": ["from", "body", "notes"], "scope": "email"},
    "fields": [
        # C1: Gmail's own names; write-once unless declared otherwise
        {"key": "threadId", "kind": "string"},
        {"key": "from", "kind": "string"},
        {"key": "to", "kind": "string"},
        {"key": "cc", "kind": "string"},
        {"key": "subject", "kind": "string"},
        {"key": "date", "kind": "string"},
        {"key": "internalDate", "kind": "number"},
        {"key": "snippet", "kind": "string"},
        {"key": "labelIds", "kind": "array", "mutableBy": "author"},
        {"key": "body", "kind": "string"},
        {"key": "signature", "kind": "string"},
        {"key": "participants", "kind": "array"},
        # the bulk-mail signals, raw header values ("" when absent):
        # a filter that drops newsletters reads these, not Gmail
        {"key": "list_unsubscribe", "kind": "string"},
        {"key": "precedence", "kind": "string"},
        # annotation fields (ADR-016 §1 amendment): written by the UI /
        # agent AFTER ingest, never by sync — sync upserts omit them,
        # so a re-hydrate or label flip can't clobber an edit
        {"key": "summary", "kind": "string", "mutableBy": "author"},
        {"key": "notes", "kind": "string", "mutableBy": "author"},
        {"key": "creator", "stamp": "creator"},
        {"key": "createdAt", "stamp": "createTime"},
        {"key": "modifiedAt", "stamp": "modifyTime"},
    ],
}
STATE_TYPE = {
    "name": "Sync state", "xKey": "sync_state", "hidden": True,
    "properties": [
        {"name": "cursor"}, {"name": "page_token"},
        {"name": "synced_count", "kind": "number"},
        {"name": "chain_hop", "kind": "number"},
        {"name": "chain_failures", "kind": "number"},
        {"name": "chain_gen", "kind": "number"},
        {"name": "chain_processed", "kind": "number"},
        {"name": "last_q"},
        {"name": "skipped"},      # JSON [{id, error}] — retry_skipped's worklist
        {"name": "skipped_count", "kind": "number"},
        {"name": "mailbox_id"},   # resolved mailbox object (ADR-016 §1)
        {"name": "account"},      # the address this state syncs (ADR-012 §2)
        {"name": "store"},        # migration marker (ADR-016 §5)
    ],
}
_MAX_CHAIN_FAILURES = 5
_SKIPPED_KEEP = 1000      # newest skipped entries kept for retry_skipped
_JOB = "gmail-backfill"   # progress@v1 job key (ADR-014), see _job


# --- clean_html (§4) — email passes around toMarkdown.html (ADR-031 §2) -----

_QUOTE_MARKERS = ["gmail_quote", "yahoo_quoted", "moz-cite-prefix",
                  "OutlookMessageHeader"]
_TRACKER_HOSTS = re.compile(
    r"(click|track|link|email|mailtrack|list-manage|sendgrid|mailchi|braze|"
    r"customeriomail|exacttarget|mandrillapp|awstrack|mailings?)\.", re.I)
# per-link tracking params (LinkedIn/Google/Mailchimp vocab) — stripped
# from EVERY href; a link that stays huge after stripping collapses to
# its text (nobody follows a 500-char url from a note)
_TRACKING_PARAMS = re.compile(
    r"[?&](utm_[a-z]+|lipi|midToken|midSig|trk|trkEmail|eid|otpToken|"
    r"gclid|fbclid|mc_[ce]id|refId|trackingId|origin|si)=[^&#]*", re.I)
_MAX_HREF = 300
_HEX2 = re.compile(r"[0-9a-fA-F]{2}")


def _unquote(s):
    # percent-decode without urllib (outside the allowlist) — utf-8,
    # broken bytes replaced
    parts = s.split("%")
    if len(parts) == 1:
        return s
    buf = bytearray(parts[0].encode())
    for p in parts[1:]:
        if len(p) >= 2 and _HEX2.match(p[:2]):
            buf.append(int(p[:2], 16))
            buf += p[2:].encode()
        else:
            buf += ("%" + p).encode()
    return buf.decode("utf-8", "replace")


def _netloc(url):
    m = re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://([^/?#]*)", url or "")
    return (m.group(1) if m else "").lower()


def _query_values(url):
    q = url.partition("?")[2].partition("#")[0]
    return [_unquote(kv.partition("=")[2].replace("+", " "))
            for kv in q.split("&") if "=" in kv]


def _unwrap_tracking(href):
    """Redirect-wrapper URL → its real destination when recoverable."""
    for v in _query_values(href):
        if v.startswith("http") and "." in v[:40]:
            return v.split("?")[0] if not _TRACKER_HOSTS.search(_netloc(v)) else v
    return href


@span("gmailSync.clean_html", kind="getter")  # noqa: F821 - guest global
def clean_html(html):
    # ADR-012 §4 (the named filter); the generic conversion is
    # toMarkdown.html (ADR-031 §2)
    """Email HTML → {markdown, signature}.

    Email passes around the shared converter (toMarkdown.html: layout
    tables, hidden blocks, pixels, depth bound, markdown): quoted-chain
    removal, link hygiene (tracker unwrap, utm strip) before it;
    notification-footer trim and signature split (signatures are
    persona raw material, returned separately) after it.
    Pure compute — fuel-priced at ~15M/KB of input.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup((html or "")[:_HTML_CAP], "html.parser")

    for marker in _QUOTE_MARKERS:
        for tag in soup.find_all(class_=re.compile(marker)):
            tag.decompose()
    for bq in soup.find_all("blockquote", attrs={"type": "cite"}):
        bq.decompose()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith("mailto:"):
            continue
        if _TRACKER_HOSTS.search(_netloc(href)):
            real = _unwrap_tracking(href)
            if real != href and not _TRACKER_HOSTS.search(_netloc(real)):
                href = real
            else:
                a.replace_with(a.get_text(" ", strip=True))  # untraceable → text
                continue
        href = _TRACKING_PARAMS.sub("", href).rstrip("?&")
        base, hash_, frag = href.partition("#")
        if "?" not in base and "&" in base:
            base = base.replace("&", "?", 1)   # first surviving param re-anchors
            href = base + hash_ + frag
        if len(href) > _MAX_HREF:
            a.replace_with(a.get_text(" ", strip=True))   # still huge → text
            continue
        a["href"] = href

    text = _tomd.html(str(soup))["markdown"]
    # strong footer markers cut anywhere; weak ones only in the tail fifth
    m = re.search(r"^\s*(—\s*\n\s*)?(Reply to this email directly\b|"
                  r"You are receiving this (email )?because\b)", text, re.M)
    if m:
        text = text[:m.start()]
    tail = min(len(text) // 2, max(150, len(text) // 5))
    m = re.search(r"^\s*(Unsubscribe( from these emails)?\b|Abbestellen\b)",
                  text[tail:], re.M | re.I)
    if m:
        text = text[:tail + m.start()]
    sig = ""
    m = re.search(r"\n--\s*\n", text)
    if m:
        text, sig = text[:m.start()], text[m.end():]
    return {"markdown": text.strip(), "signature": sig.strip()}


# --- hydration — own 25-part batch with per-part retry (§2) ----------------

_PART_ITEM = re.compile(r"response-item(\d+)")
_PART_STATUS = re.compile(r"HTTP/[\d.]+\s+(\d{3})")


def _part_error(body):
    """(reasons, message) of one part's Google error body."""
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return (), ""
    reasons = [e.get("reason") for e in err.get("errors") or [] if isinstance(e, dict)]
    reasons += [d.get("reason") for d in err.get("details") or [] if isinstance(d, dict)]
    return tuple(r for r in reasons if r), str(err.get("message") or "")


def _batch_parts(text, boundary):
    """A multipart batch reply → (by_item {index: (status, body)},
    by_id {message id: body}). The index is the request's Content-ID
    (Gmail answers <response-itemN>); by_id is the fallback for a part
    without one.
    """
    import json as _json

    by_item, by_id = {}, {}
    for chunk in text.split("--" + boundary):
        chunk = chunk.strip()
        if not chunk or chunk == "--":
            continue
        segs = chunk.split("\r\n\r\n", 2)
        if len(segs) < 3:
            segs = chunk.split("\n\n", 2)
        if len(segs) < 3:
            continue
        m = _PART_STATUS.search(segs[1])
        status = int(m.group(1)) if m else 200
        try:
            body = _json.loads(segs[2])
        except ValueError:
            body = {}
        item = _PART_ITEM.search(segs[0])
        if item:
            by_item[int(item.group(1))] = (status, body)
        if status == 200 and isinstance(body, dict) and body.get("id"):
            by_id[body["id"]] = body
    return by_item, by_id


def _batch_get(ids, fmt):
    """messages.get over multipart batch → (raws {id: raw}, miss {id:
    why}). why: "gone" (404), "throttled" (429, or a 403 whose reason
    is a rate limit, after the retries), "missing" (no part came
    back), or "HTTP <n>: <message>". Throttled, missing and 5xx parts
    are retried: 2/4/8s, or 5/10/20s after a 403 throttle (Gmail's
    per-user unit quota counts per minute).
    """
    raws, miss, todo, wait = {}, {}, list(ids), 0
    for attempt in range(4):
        if not todo:
            break
        if attempt:
            effect("sleep", {"seconds": wait})  # noqa: F821 - guest global
        parts = []
        for i, mid in enumerate(todo):
            parts.append(
                f"--{_BOUNDARY}\r\n"
                f"Content-Type: application/http\r\n"
                f"Content-ID: <item{i}>\r\n\r\n"
                f"GET /gmail/v1/users/me/messages/{mid}?format={fmt}\r\n\r\n")
        body = "".join(parts) + f"--{_BOUNDARY}--\r\n"
        resp = http.post(  # noqa: F821 - guest global
            "https://gmail.googleapis.com/batch/gmail/v1",
            headers={"Content-Type": f"multipart/mixed; boundary={_BOUNDARY}"},
            body=body, timeout=120, credential=_auth.cred())
        # a multipart/mixed reply classifies as bytes (ADR-026 §3): the
        # text is on the Blob, `.text` on the response would raise
        b = getattr(resp, "blob", None)
        text = b.text() if b is not None else resp.text
        if resp.status == 429 or (resp.status == 403 and any(
                r in text for r in _auth._RATE_REASONS)):
            # the whole batch was throttled
            miss.update({mid: "throttled" for mid in todo})
            wait = 2 ** attempt * 5 if resp.status == 403 else 2 ** (attempt + 1)
            continue
        if resp.status >= 300:
            raise RuntimeError(f"batch HTTP {resp.status}: {text[:200]}")
        rb = (resp.headers.get("content-type") or "").split("boundary=")[1].split(";")[0].strip()
        by_item, by_id = _batch_parts(text, rb)
        retry, rate_403 = [], False
        for i, mid in enumerate(todo):
            status, raw = by_item.get(i) or ((200, by_id[mid]) if mid in by_id
                                             else (None, None))
            if status == 200 and isinstance(raw, dict) and raw.get("id"):
                raws[mid] = raw
                miss.pop(mid, None)
                continue
            if status is None:
                miss[mid] = "missing"
                retry.append(mid)
                continue
            reasons, msg = _part_error(raw)
            if status == 404:
                miss[mid] = "gone"
            elif status == 429 or (status == 403 and any(
                    r in _auth._RATE_REASONS for r in reasons)):
                miss[mid] = "throttled"
                rate_403 = rate_403 or status == 403
                retry.append(mid)
            else:
                miss[mid] = f"HTTP {status}: {msg or 'error'}"
                if status >= 500:
                    retry.append(mid)
        todo = retry
        wait = 2 ** attempt * 5 if rate_403 else 2 ** (attempt + 1)
    return raws, miss


def _trim_full(raw):
    """Raw messages.get(full) → header scalars + preferred HTML body."""
    h = _gm._headers_of(raw.get("payload"))
    html = _gm._find_part(raw.get("payload"), "text/html")
    text = _gm._find_part(raw.get("payload"), "text/plain")
    return {"id": raw.get("id"), "threadId": raw.get("threadId") or "",
            "labelIds": raw.get("labelIds") or [],
            "internalDate": int(raw.get("internalDate") or 0),
            "from": h["from"], "to": h["to"], "cc": h["cc"],
            "subject": h["subject"],
            "date": h["date"], "snippet": raw.get("snippet") or "",
            "list_unsubscribe": h["list-unsubscribe"],
            "precedence": h["precedence"],
            "html": html or "", "text": text or ""}


# --- the account of a call (§2, "Several mailboxes in one space") ----------

_NOT_CONNECTED = ("gmail profile unavailable — dead credential? "
                  "(googleAuth.status / connect)")


def _resolve(account):
    """The one address a call works for → (address, pin, error).

    Asked once, from the host's state (no network): with no `account`
    it is the default account. `pin` says the runtime keeps several
    accounts: then every request of the call names the address in its
    credential, so the default changing mid-way cannot move a tick to
    another mailbox. An older runtime has one account and takes none.
    """
    st = _auth.status(account=account)
    if st.get("ok") is False:
        return None, False, st.get("error")
    if not st.get("connected"):
        if st.get("accounts") and not account:
            return None, False, (
                "several Google accounts are connected and none is the default — "
                'pass account="<address>" (googleAuth.accounts() lists them) or '
                "choose one with googleAuth.set_default")
        return None, False, _NOT_CONNECTED
    address = (st.get("account") or "").strip().lower()
    if address:
        return address, "accounts" in st, None
    # connected, and the host has no address for it: Gmail knows
    prof = _gm._get("/profile")
    if not prof.get("ok"):
        return None, False, _NOT_CONNECTED
    return (prof["body"].get("emailAddress") or "").lower(), False, None


@_auth._for_account
def _pinned(fn, address, *args, account=None):
    # `account` is read by the decorator: while fn runs, every request —
    # gmail@v1's and the batch below — names this account
    return fn(address, *args)


def _for(account, fn, *args, miss=None):
    """Run fn(address, *args) for one account; the result names it."""
    address, pin, err = _resolve(account)
    if err:
        return {**(miss or {}), "error": err}
    out = _pinned(fn, address, *args, account=address) if pin else fn(address, *args)
    if isinstance(out, dict):
        out.setdefault("account", address)
    return out


def _acct_frag(address):
    # ids and job keys take [A-Za-z0-9._-]: an address does not fit
    return hashlib.sha256(address.encode()).hexdigest()[:8]


def _job(address):
    """The progress job of one account's backfill. None: a chain armed
    before accounts, which keeps the key it started under.
    """
    return f"{_JOB}-{_acct_frag(address)}" if address else _JOB


# --- state object (§2) — the ui-context dance until derived ----------------

def _state_rows(space):
    rows = _any.query_objects(space, filter={"any.type": "sync_state"},
                              limit=50)
    rows.sort(key=lambda r: ts_s(r.get("modifiedAt")) or 0, reverse=True)  # noqa: F821
    return rows


def _account_of(row):
    return ((row.get("sync_state") or {}).get("account") or "").strip().lower()


def _stamp_legacy(space, rows, address):
    """A state from before accounts has no `account`: it belongs to the
    mailbox its `mailbox_id` names, else to the default account (§2).
    Stamp each one, once.
    """
    legacy = [r for r in rows if not _account_of(r)]
    if not legacy:
        return
    boxes = {b.get("id"): ((b.get("mailbox") or {}).get("address") or "").lower()
             for b in _any.query_objects(space, filter={"any.type": "mailbox"},
                                         limit=50)}
    default = None
    for row in legacy:
        owner = boxes.get((row.get("sync_state") or {}).get("mailbox_id") or "")
        if not owner:
            if default is None:
                default = (_auth.status().get("account") or address).lower()
            owner = default
        row.setdefault("sync_state", {})["account"] = owner
        _any.update_object(space, row["id"], {"sync_state": {"account": owner}})


def _ensure_state(space, address):
    """The sync_state object of one account: last-modified wins, stale
    ones of the SAME account deleted (query-then-create races mint
    duplicates — a tick must never follow a stale cursor). Another
    account's state is never touched. Returns (objectId, state-dict).
    """
    rows = _state_rows(space)
    _stamp_legacy(space, rows, address)
    rows = [r for r in rows if _account_of(r) == address]
    if rows:
        for r in rows[1:]:
            try:  # noqa: SIM105 - best-effort, no contextlib in guest
                _any.delete_object(space, r["id"])
            except _any.AnyError:
                pass
        keep = rows[0]
        state = dict(keep.get("sync_state") or {})
        if state.get("store") != _DATASET:
            # ADR-016 §5: object-era checkpoint — its cursor would make
            # every tick an incremental no-op that never backfills the
            # dataset (the §2 scope-change hazard). Clear once; the
            # marker makes it a one-shot.
            state.update({"cursor": "", "page_token": "", "store": _DATASET})
            _any.update_object(space, keep["id"], {"sync_state": {
                "cursor": "", "page_token": "", "store": _DATASET}})
        return keep["id"], state
    fresh = {"cursor": "", "page_token": "", "synced_count": 0,
             "store": _DATASET, "account": address}
    made = _any.create_object(space, {
        "type": "sync_state", "name": f"gmail sync state {address}",
        "initialProperties": {"sync_state": dict(fresh)}})
    return made["objectId"], fresh


def _ensure_mailbox(space, state_id, state, address):
    """The per-address mailbox object hosting the records (ADR-016 §1).

    Resolution: sync_state.mailbox_id → query by address (oldest wins;
    duplicates are NEVER auto-deleted — deleting a mailbox deletes its
    records) → create as the mailbox type. Returns the object id, or
    None when the profile call fails (dead credential) or answers for
    another address than the state's: the mail of one account never
    lands in the mailbox of another.
    """
    mid = state.get("mailbox_id")
    if mid:
        return mid
    prof = _gm._get("/profile")
    if not prof.get("ok"):
        return None
    addr = (prof["body"].get("emailAddress") or "").lower()
    if addr != address:
        return None
    rows = _any.query_objects(space, filter={"mailbox.address": addr},
                              limit=10)
    rows.sort(key=lambda r: (ts_s(r.get("createdAt")) or 0, r.get("id") or ""))  # noqa: F821
    if rows:
        mid = rows[0]["id"]
    else:
        made = _any.create_object(space, {
            "type": "mailbox", "name": addr,
            "initialProperties": {"mailbox": {"address": addr}}})
        mid = made["objectId"]
    state["mailbox_id"] = mid
    _any.update_object(space, state_id, {"sync_state": {"mailbox_id": mid}})
    return mid


def _ensure_dataset(space):
    """The email_messages dataset on the Mailbox type. A dataset declared
    before a field joined EMAIL_DATASET gets that field added (additive,
    ADR-017 §1): records stored before keep lacking the key.
    """
    made = _any._create_dataset(space, "mailbox", EMAIL_DATASET)
    if made.get("created"):
        return
    for d in _any._list_datasets(space, "mailbox"):
        if d.get("key") != _DATASET:
            continue
        have = {f.get("key") for f in d.get("fields") or []}
        for f in EMAIL_DATASET["fields"]:
            if f["key"] not in have:
                _any._add_dataset_field(space, "mailbox", d["id"], f)


def _checkpoint(space, state_id, cursor, page_token, synced_count):
    # §2: written only after the batch it covers has landed
    _any.update_object(space, state_id, {"sync_state": {
        "cursor": cursor or "", "page_token": page_token or "",
        "synced_count": synced_count}})


def _fuel_low():
    return effect("fuel.state", {})["remaining"] < _FUEL_FLOOR  # noqa: F821


def _existing_ids(space, mailbox_id, gmail_ids):
    """Which gmail ids already have records — gates hydration and
    clean_html COST only (ADR-016 §3); upsert is the correctness
    layer either way.
    """
    if not gmail_ids:
        return set()
    rows = _any.query(space, mailbox_id, _DATASET,
                      filter={"id": {"$in": list(gmail_ids)}},
                      limit=len(gmail_ids))
    return {r.get("id") for r in rows}


def _participants(msg):
    """Normalized from+to+cc addresses (ADR-016 §2) — the people-join
    key. Lowercased, deduped, order-preserving; bcc never appears in
    delivered headers.
    """
    out = []
    for _, addr in getaddresses([msg.get("from") or "",
                                 msg.get("to") or "", msg.get("cc") or ""]):
        a = addr.strip().lower()
        if a and "@" in a and a not in out:
            out.append(a)
    return out


def _record_of(msg):
    """Trimmed message → one upsert record (ADR-016 §1); body/signature
    from clean_html (ADR-012 §4).
    """
    cleaned = clean_html(msg["html"]) if msg["html"] else {
        "markdown": (msg["text"] or "").strip(), "signature": ""}
    return {"id": msg["id"], "fields": {
        "threadId": msg["threadId"], "from": msg["from"], "to": msg["to"],
        "cc": msg["cc"], "subject": msg["subject"], "date": msg["date"],
        "internalDate": msg["internalDate"], "snippet": msg["snippet"],
        "labelIds": msg["labelIds"], "body": cleaned["markdown"],
        "signature": cleaned["signature"],
        "participants": _participants(msg),
        "list_unsubscribe": msg.get("list_unsubscribe") or "",
        "precedence": msg.get("precedence") or ""}}


def _upsert(out, space, mailbox_id, records):
    """One /upsert page per hydrated chunk; counters read the server's
    reply — created+updated → made, skipped → skipped, rejections →
    failed (ADR-016 §3).
    """
    rep = _any.upsert_records(space, mailbox_id, _DATASET, records)
    out["made"] += int(rep.get("created") or 0) + int(rep.get("updated") or 0)
    out["skipped"] += int(rep.get("skipped") or 0)
    out["failed"] += len(rep.get("rejections") or [])
    return rep


def _record_or_skip(out, skipped, raw):
    """`_record_of`, isolated per message (§2): a message the cleaner
    cannot process is counted as failed, noted in `skipped` with the
    reason, and the batch goes on — one weird email must never stop a
    slice or trip the chain breaker. The work inside is pure compute
    (trim + clean_html), so no server fault can hide here.
    """
    try:
        return _record_of(_trim_full(raw))
    except Exception as e:  # noqa: BLE001 - isolate the one message
        out["failed"] += 1
        skipped.append({"id": raw.get("id"),
                        "error": f"{type(e).__name__}: {e}"[:160]})
        return None


def _note_skipped(space, state_id, state, skipped, out):
    """Land a slice's skipped messages in `sync_state`: `skipped` is the
    JSON worklist (newest last, deduped by id, capped at _SKIPPED_KEEP)
    and `skipped_count` the outstanding total — what `status` reports
    beside syncedCount so "synced" stays honest. Written BEFORE the
    checkpoint: a re-listed id re-skips and dedupes, nothing is lost.
    """
    import json as _json

    if not skipped:
        return
    have = _json.loads(state.get("skipped") or "[]")
    known = {e.get("id") for e in have}
    fresh = {e["id"] for e in skipped}
    have = ([e for e in have if e.get("id") not in fresh] + skipped)[-_SKIPPED_KEEP:]
    count = (int(state.get("skipped_count") or 0)
             + sum(1 for e in skipped if e["id"] not in known))
    state["skipped"], state["skipped_count"] = _json.dumps(have), count
    _any.update_object(space, state_id, {"sync_state": {
        "skipped": state["skipped"], "skipped_count": count}})
    out["skippedMessages"] = [e["id"] for e in skipped]


# --- the tick (§2) ---------------------------------------------------------

def _full_slice(space, state_id, state, mailbox_id, q, cap):
    """One bounded slice of the full sync; checkpoints page_token."""
    out = {"mode": "full", "made": 0, "skipped": 0, "failed": 0, "done": False}
    cursor = state.get("cursor") or ""
    if not cursor:
        prof = _gm._get("/profile")
        if not prof.get("ok"):
            return {**out, "error": prof.get("error")}
        cursor = str(prof["body"].get("historyId") or "")  # BEFORE listing: no gap
    token = state.get("page_token") or None
    start_token = token or ""
    synced = int(state.get("synced_count") or 0)
    ids, skipped = [], []
    while len(ids) < cap and not _fuel_low():
        page = _gm.list_messages(q=q, max_results=min(100, cap - len(ids)),
                                 page_token=token)
        if not page.get("ok"):
            return {**out, "error": page.get("error")}
        ids += [m["id"] for m in page.get("messages") or []]
        token = page.get("nextPageToken")
        if not token:
            break
    for i in range(0, len(ids), _HYDRATE_CHUNK):
        if _fuel_low():
            # cooperative governor (§2): sync as much as fits, then
            # checkpoint — unprocessed ids re-list next tick and the
            # record-id check absorbs the overlap.
            out["fuelStop"] = True
            break
        chunk = ids[i:i + _HYDRATE_CHUNK]
        have = _existing_ids(space, mailbox_id, chunk)
        fresh = [m for m in chunk if m not in have]
        out["skipped"] += len(chunk) - len(fresh)
        if fresh:
            raws, miss = _batch_get(fresh, "full")
            records = []
            for mid in fresh:
                if mid not in raws:
                    if miss.get(mid) == "throttled":
                        # not failed: the slice re-lists (see below)
                        out["rateLimited"] = True
                    else:
                        out["failed"] += 1
                    continue
                if _fuel_low():
                    out["fuelStop"] = True
                    break
                rec = _record_or_skip(out, skipped, raws[mid])
                if rec:
                    records.append(rec)
            if records:
                # a fuel-stopped chunk still lands what it built — the
                # checkpoint stays honest (upsert precedes it)
                _upsert(out, space, mailbox_id, records)
        if out.get("fuelStop") or out.get("rateLimited"):
            break
    out["done"] = (token is None and not out.get("fuelStop")
                   and not out.get("rateLimited"))
    synced += out["made"]
    _note_skipped(space, state_id, state, skipped, out)
    if out.get("rateLimited") or out.get("fuelStop"):
        # the slice stopped before its end (Gmail throttled a part, or
        # the run's fuel ran low): keep the page token it started from,
        # so the next tick lists the same page; the record-id check
        # skips what already landed. The cursor stays as it was too:
        # a first slice saving its fresh cursor with no page token
        # would turn the next tick incremental and end the listing
        token = start_token or None
        cursor = state.get("cursor") or ""
        out["relist"] = True
    _checkpoint(space, state_id, cursor, "" if out["done"] else (token or ""),
                synced)
    out["syncedCount"] = synced
    out["cursor"] = cursor
    return out


def _scope_ids(q, cap=500):
    """Newest-first ids matching q — the membership oracle for
    incremental adds. history.list is scope-blind (it reports EVERY
    mailbox change, exclusions or not — seen live: a -from:linkedin.com
    scope synced a LinkedIn mail), and q is Gmail search syntax only
    Gmail can evaluate. New arrivals sit at the top of a scoped list,
    so one or two pages resolve them. None = oracle unavailable.
    """
    ids, token = set(), None
    while len(ids) < cap:
        page = _gm.list_messages(q=q, max_results=100, page_token=token)
        if not page.get("ok"):
            return None
        ids |= {m["id"] for m in page.get("messages") or []}
        token = page.get("nextPageToken")
        if not token:
            break
    return ids


def _coalesce(history):
    """History records → (added, labelChanged, deleted) id sets — always
    per message id across ALL records, never record-by-record (§2).
    """
    added, labels, deleted = set(), set(), set()
    for rec in history or []:
        for m in rec.get("messagesAdded") or []:
            added.add(m["message"]["id"])
        for m in rec.get("messagesDeleted") or []:
            deleted.add(m["message"]["id"])
        for m in (rec.get("labelsAdded") or []) + (rec.get("labelsRemoved") or []):
            labels.add(m["message"]["id"])
    added -= deleted
    labels -= added | deleted
    return added, labels, deleted


def _incremental(space, state_id, state, mailbox_id, q):
    """history.list from the cursor; coalesced apply; cursor advances."""
    out = {"mode": "incremental", "made": 0, "labels": 0, "deleted": 0,
           "skipped": 0, "failed": 0}
    cursor = state.get("cursor")
    history, new_cursor, token = [], cursor, None
    while True:
        qs = {"startHistoryId": cursor, "maxResults": 500}
        if token:
            qs["pageToken"] = token
        r = _gm._get("/history" + _gm._qs(qs))
        if not r.get("ok"):
            if r.get("status") == 404:
                # Gmail retains history ~a week — fall back to a scoped
                # re-list from scratch; idempotency absorbs the overlap.
                _checkpoint(space, state_id, "", "", int(state.get("synced_count") or 0))
                return {**out, "fallback": "cursor expired — reset to full re-list",
                        "done": False}
            return {**out, "error": r.get("error")}
        body = r["body"]
        history += body.get("history") or []
        new_cursor = str(body.get("historyId") or new_cursor)
        token = body.get("nextPageToken")
        if not token:
            break
    added, labels, deleted = _coalesce(history)

    if deleted:
        have = _existing_ids(space, mailbox_id, deleted)
        if have:
            _any.delete_records(space, mailbox_id, _DATASET, sorted(have))
            out["deleted"] += len(have)
    if added:
        scope = _scope_ids(q)
        if scope is None:
            # cursor NOT advanced — better to replay this window next
            # tick than to advance past adds we couldn't scope-check
            return {**out, "error": "scope check failed (list_messages)",
                    "done": False}
        out["outOfScope"] = len(added - scope)
        added &= scope
    if added:
        have = _existing_ids(space, mailbox_id, added)
        fresh = [m for m in added if m not in have]
        out["skipped"] += len(added) - len(fresh)
        raws, miss = _batch_get(fresh, "full")
        records, skipped = [], []
        for mid in fresh:
            if mid not in raws:
                if miss.get(mid) == "throttled":
                    out["rateLimited"] = True   # replayed next tick
                else:
                    out["failed"] += 1
                continue
            if _fuel_low():
                out["fuelStop"] = True
                break
            rec = _record_or_skip(out, skipped, raws[mid])
            if rec:
                records.append(rec)
        if records:
            _upsert(out, space, mailbox_id, records)
        _note_skipped(space, state_id, state, skipped, out)
        if out.get("fuelStop") or out.get("rateLimited"):
            # cursor NOT advanced: this tick checkpoints nothing new,
            # the next one replays the history window and the
            # record-id check skips what already landed
            _checkpoint(space, state_id, cursor, "",
                        int(state.get("synced_count") or 0) + out["made"])
            out["done"] = False
            return out
    if labels:
        # existing records only: upserting an absent id would CREATE a
        # labels-only stub for a message outside the synced scope
        # (ADR-016 §3)
        have = _existing_ids(space, mailbox_id, labels)
        if have:
            raws, miss = _batch_get(sorted(have), "minimal")
            recs = [{"id": mid, "fields": {"labelIds": raw.get("labelIds") or []}}
                    for mid, raw in raws.items()]
            if recs:
                rep = _any.upsert_records(space, mailbox_id, _DATASET, recs)
                out["labels"] += int(rep.get("updated") or 0)
            if "throttled" in miss.values():
                # cursor NOT advanced: the next tick replays the window
                out["rateLimited"] = True
                _checkpoint(space, state_id, cursor, "",
                            int(state.get("synced_count") or 0) + out["made"])
                out["done"] = False
                return out

    synced = int(state.get("synced_count") or 0) + out["made"] - out["deleted"]
    _checkpoint(space, state_id, new_cursor, "", synced)
    out["cursor"] = new_cursor
    out["syncedCount"] = synced
    out["done"] = True
    return out


def _tick(address, space, q=None, cap=None):
    if _fuel_low():
        # a conversation run may arrive with its budget nearly spent —
        # refuse cleanly instead of trapping mid-write
        return {"mode": "none", "fuelStop": True, "made": 0, "done": False,
                "note": "not enough fuel left in this run for a sync tick — "
                        "run it as a cron tick / its own run, or pass a "
                        "small max_messages"}
    _any.create_type(space, MAILBOX_TYPE)   # ADR-016 §1 provisioning:
    _any.create_type(space, STATE_TYPE)     # idempotent ensure-resolve
    _ensure_dataset(space)
    state_id, state = _ensure_state(space, address)
    mailbox_id = _ensure_mailbox(space, state_id, state, address)
    if not mailbox_id:
        return {"mode": "none", "made": 0, "done": False,
                "error": _NOT_CONNECTED}
    q = q or _DEFAULT_Q
    cap = int(cap or _SLICE)
    if state.get("cursor") and not state.get("page_token"):
        return _incremental(space, state_id, state, mailbox_id, q)
    return _full_slice(space, state_id, state, mailbox_id, q, cap)


# --- backfill chain (self-scheduling once-triggers) ------------------------
# Each hop is its OWN run with a fresh fuel budget; the next hop is
# armed BEFORE the work, so any death — even an uncatchable fuel trap —
# leaves the chain alive to resume from the last checkpoint. Fresh
# record id per hop (the scheduler consumes a once-shot before the run
# and rolls last_run_at into the record afterwards — re-arming the same
# id would race that); fired hops stay behind as the audit trail.

def _space_id(s):
    # spaceConfig → a plain id/name STRING. The agent legitimately
    # passes a list_spaces() row or baoSpaceConfig (start_backfill's
    # docstring says to) — but the chain stores this in trigger args
    # and slices it into trigger ids, so normalize once at the entry
    # (live 08-13: KeyError slice(8,16) building a hop id from a dict).
    if isinstance(s, dict):
        s = s.get("id") or s.get("spaceId") or ""
    if not s:
        raise ValueError("pass a space id/name string, a list_spaces() "
                         "row, or baoSpaceConfig")
    return s


def _tid_frag(space_id):
    # the multibase id minus its constant "bafyrei…" prefix keeps two
    # spaces' chains from colliding; short names pass through whole
    return space_id[8:16] or space_id


def _trigger_anchor(agent_space):
    """The `bao/triggers/v1` bundle child — the one anchor the runtime
    seeds and polls (ADR-017 §0). Resolved via the bundle, never by
    name: the derived id is deterministic per space, so this cannot
    mint a duplicate the trigger loop would never read.
    """
    return _any.bundle_child(agent_space, "bao/v1",
                             "bao/triggers/v1")["objectId"]


def _hop_prefix(space, address, gen):
    # one generation's hop ids of one account share this prefix — armed
    # by _arm_hop, disarmed by stop_backfill. None: the shape from
    # before accounts, which only stop_backfill still names.
    acct = f"-{_acct_frag(address)}" if address else ""
    return f"gmailSyncBackfill-{_tid_frag(space)}{acct}-g{gen}-"


def _arm_hop(agent_space, space, address, q, gen, hop):
    # gen (bumped on every start_backfill) keeps ids fresh across
    # re-arms: a fired once-trigger is consumed forever — the runner's
    # lastRunAt survives upserts (triggers.rs once_due) — so reusing an
    # id from an earlier chain arms a dead trigger while reporting
    # armed (live: 08-13, hop-6 id reuse left the re-armed chain
    # silently inert).
    tid = f"{_hop_prefix(space, address, gen)}h{hop}"
    _any.upsert_record(agent_space, _trigger_anchor(agent_space),
                       "agent_triggers", tid, {
        "kind": "once", "spec": {"at": now()},  # noqa: F821 - past `at` fires late
        "program": "connectors:gmailSync@v1",
        "args": {"space": space, "q": q, "chain": True, "account": address,
                 "triggerSpace": agent_space, "gen": gen, "hop": hop},
        "enabled": True, "name": f"gmail backfill hop {hop} ({address})"})
    return tid


def _notify_agent(agent_space, text):
    # Chain end (drained or breaker) posts a VISIBLE chat message with
    # `agent.react` (the progress@v1 §6 mechanism): the watcher takes
    # it as input, so the loop answers it with the chat's
    # history in context — attributed in
    # chat, not impersonating the user, no trigger plumbing. (Was an
    # invisible toolcaller once-trigger before 2026-08-16.)
    # Best-effort: the sync result must not fail on a notify hiccup.
    try:
        chat = _any.general_chat(agent_space)
        sent = _any.chat_send(agent_space, chat, {
            "text": text,
            # the name: any-ui finds a job notice by it (ADR-009 §8 bridge)
            "agent": {"name": "trigger:gmail-backfill", "done": True, "react": True}})
        return (sent or {}).get("id") or chat
    except Exception as e:  # visible in the trace, never fatal
        print(f"notify failed: {type(e).__name__}: {e}")
        return None


def _chain_hop(address, space, q, agent_space, hop, gen, armed_for):
    # armed_for: the hop's own `account` arg. None = a chain armed before
    # accounts: it follows the default account and keeps its job key.
    job = _job(armed_for)
    state_id, state = _ensure_state(space, address)
    cur_gen = int(state.get("chain_gen") or 0)
    if cur_gen and gen != cur_gen:
        # a hop from a superseded generation — stop_backfill bumped
        # the gen, or a re-arm replaced the chain. Exit without a tick
        # and without arming: the live generation owns the checkpoint.
        return {"mode": "chain", "stale": True, "hop": hop, "gen": gen,
                "chainGen": cur_gen, "done": False, "chainArmed": False,
                "note": f"generation {gen} is stale (current {cur_gen}) "
                        "— nothing run"}
    fails = int(state.get("chain_failures") or 0)
    if fails >= _MAX_CHAIN_FAILURES:
        # keep chain_hop truthful even on the breaker hop — a stale
        # chain_hop fed the 08-13 id-reuse bug
        _any.update_object(space, state_id, {"sync_state": {"chain_hop": hop}})
        _prog.fail(space, job,
                   error="chain circuit-breaker open — fix the cause, then "
                         "start_backfill again",
                   detail=f"stalled after {fails} failed hops")
        notified = _notify_agent(agent_space, (
            "[trigger: gmail backfill] The gmail "
            f"backfill chain of {address} for space '{space}' STOPPED: circuit breaker "
            f"open after {fails} consecutive failed hops. Check the "
            "gmail-backfill process (progress.jobs) and gmailSync.status for the "
            "cause, then reply with ONE short message telling the user what "
            "broke and what you propose to do. Your reply reaches the chat "
            "by itself — do NOT chat_send it, or it posts twice (once as "
            "the user)."))
        return {"mode": "chain", "error": f"circuit breaker open ({fails} "
                "consecutive failed hops)", "done": False, "notified": notified}
    backlog = not state.get("cursor") or bool(state.get("page_token"))
    if backlog:
        _arm_hop(agent_space, space, address, q, gen, hop + 1)
    # bump-early: a hop that dies pre-checkpoint still counts against
    # the breaker; a completed hop resets it below
    _any.update_object(space, state_id, {"sync_state": {
        "chain_hop": hop, "chain_failures": fails + 1}})
    out = _tick(address, space, q=q)
    ok = not out.get("error")
    # per-chain progress for the bar: what THIS chain has listed
    # (made + skipped) — the same measure as the arm-time estimate.
    # Cumulative synced_count spans generations and scopes, so it
    # overflowed the bar on re-arm (1,161/980 live, 08-16).
    # a slice that lists again next hop (relist) counts when it
    # completes: counted now, its landed mail would count twice
    processed = int(state.get("chain_processed") or 0)
    if not out.get("relist"):
        processed += int(out.get("made") or 0) + int(out.get("skipped") or 0)
    _any.update_object(space, state_id, {"sync_state": {
        "chain_failures": 0 if ok else fails + 1,
        "chain_processed": processed}})
    done = ok and not backlog   # a hop entered in steady state ends the chain
    hop_detail = f"hop {hop}: {out.get('mode')} made={out.get('made')}"
    if out.get("rateLimited"):
        hop_detail += " (Gmail throttled; the next hop retries)"
    if not ok:
        # transient hop failure — the next hop's tick reopens in place
        _prog.fail(space, job, error=str(out.get("error") or ""),
                   detail=hop_detail)
    else:
        # final counts land in the last frame, THEN done() emits the
        # terminal state (ADR-014 §4 as amended: the row lingers ~60s)
        _prog.tick(space, job, current=processed, detail=hop_detail)
        if done:
            _prog.done(space, job)
    notified = None
    if done:
        notified = _notify_agent(agent_space, (
            "[trigger: gmail backfill] The gmail "
            f"backfill of {address} for space '{space}' FINISHED: backlog drained, "
            f"{int(out.get('syncedCount') or state.get('synced_count') or 0)} "
            "messages synced in total. Verify with gmailSync.status, then "
            "reply with ONE short completion update (mention the email "
            "count and that incremental ticks take over from here). Your "
            "reply reaches the chat by itself — do NOT chat_send it, or it "
            "posts twice (once as the user)."))
    return {**out, "hop": hop, "gen": gen, "chainArmed": backlog,
            "chainDone": done, "notified": notified}


# --- agent/user surface ----------------------------------------------------

@span("gmailSync.sync_now", kind="mutator")  # noqa: F821 - guest global
def sync_now(space, q=None, max_messages=None, account=None):
    """Run one sync tick now → {mode, made, skipped, …, done, cursor, account}.

    account: which connected Google account to sync (its own mailbox
    and checkpoint in the space); None = the default account.

    First runs drain the backlog one bounded slice at a time (call
    again — or let the cron — until done: True); after that each call
    is a coalesced history increment. A message the cleaner cannot
    process never fails the tick: it counts under `failed`, is listed
    in `skippedMessages`, and waits in status().skipped for
    retry_skipped. q narrows the scope with Gmail
    search syntax (exclusions are negative terms like -from:x; falls
    back to newer_than:1y ONLY on a never-armed sync — an existing
    sync's coverage is status().q). FUEL: each synced message costs ~0.3-0.6B of
    the RUN's 250B budget, shared with every other turn of a
    conversation — from chat, pass max_messages (≤50) and call
    repeatedly, or better register the cron and let ticks run alone.
    The tick self-checkpoints on low fuel (fuelStop: True) — nothing
    is lost, the next call resumes.
    """
    return _for(account, _tick, space, q, max_messages,
                miss={"mode": "none", "made": 0, "done": False})


@span("gmailSync.start_backfill", kind="mutator")  # noqa: F821 - guest global
def start_backfill(space, agent_space, q=None, account=None):
    # ADR-014
    """Drive the WHOLE initial sync unattended → {armed, estimatedTotal, account}.

    account: which connected Google account; None = the default one.
    Each account has its own chain, checkpoint and progress bar.

    The reliable path for big backlogs: arms a self-chaining
    once-trigger — every hop is its own run with a fresh fuel budget,
    the next hop is armed before work starts (a crashed hop resumes
    from the checkpoint), and a circuit breaker stops the chain after
    5 consecutive failed hops. `agent_space` is the serving agent's
    space (baoSpaceConfig — triggers live on its anchor). Progress
    goes through agent:progress@v1 (job "gmail-backfill"):
    a GLOBAL bar (the server process registry) while running; terminal
    states linger ~60s — for history use `status(space)`. When the chain
    ends — backlog drained OR breaker — it arms a toolcaller nudge so
    the agent reports the outcome into its chat. Idempotent: re-arming
    with the SAME q resumes where the checkpoint left off; a DIFFERENT
    q re-lists the new scope from scratch (already-synced messages are
    skipped) — this is the only way to widen a drained sync's window
    (sync_now/cron never re-list). Each arm is a fresh chain
    generation with its own trigger ids.
    """
    # accept any spaceConfig shape (id, name, row, baoSpaceConfig) but
    # chain on plain strings — trigger args and ids are built from them
    space, agent_space = _space_id(space), _space_id(agent_space)
    return _for(account, _start_backfill, space, agent_space, q,
                miss={"armed": False})


def _start_backfill(address, space, agent_space, q):
    q = q or _DEFAULT_Q
    _any.create_type(space, MAILBOX_TYPE)
    _any.create_type(space, STATE_TYPE)
    _ensure_dataset(space)
    state_id, state = _ensure_state(space, address)
    gen = int(state.get("chain_gen") or 0) + 1
    updates = {"chain_failures": 0, "chain_gen": gen, "last_q": q,
               "chain_processed": 0}   # per-chain bar counter, resets per arm
    if q != (state.get("last_q") or ""):
        # a cursor/page_token minted under another q must not survive a
        # scope change: the cursor turns the whole chain into one no-op
        # incremental tick that never lists the widened window (live
        # 08-13: 7d→14d re-arm reported FINISHED at the old count), and
        # a page token is bound to the q that minted it. Clearing both
        # forces a full re-list of the new scope — idempotency skips
        # what's already synced, the drain re-captures a fresh cursor.
        updates.update({"cursor": "", "page_token": ""})
    _any.update_object(space, state_id, {"sync_state": updates})
    total, token = 0, None
    while total < 5000:            # bounded estimate; 0 stays honest
        page = _gm.list_messages(q=q, max_results=100, page_token=token)
        if not page.get("ok"):
            break
        total += len(page.get("messages") or [])
        token = page.get("nextPageToken")
        if not token:
            break
    hop = int(state.get("chain_hop") or 0) + 1
    _prog.start(space, _job(address), label=f"Gmail backfill {address}",
                total=total if token is None else 0,  # token left ⇒ indeterminate
                current=0,   # per-chain (chain_processed), not synced_count
                detail="armed", program="connectors:gmailSync@v1")
    trigger = _arm_hop(agent_space, space, address, q, gen, hop)
    return {"armed": True, "trigger": trigger,
            "estimatedTotal": total if token is None else None,
            "resumingFrom": int(state.get("synced_count") or 0)}


@span("gmailSync.stop_backfill", kind="mutator")  # noqa: F821 - guest global
def stop_backfill(space, agent_space, account=None):
    """Stop a running backfill chain → {stopped, disarmed, gen, syncedCount, pageToken, account}.

    account: whose chain; None = the default account's.

    Disables the current generation's pending hop trigger(s) in place
    (`enabled: false` — the fired hops stay behind as the audit trail)
    and bumps `chain_gen`, so a hop already mid-run finishes its tick
    and its successor exits as stale instead of continuing the chain.
    The checkpoint (cursor, page token, synced count) survives:
    `start_backfill` with the same q resumes exactly where the stop
    landed; incremental ticks (sync_now / cron) keep working on what
    was synced. The progress bar closes as failed with "stopped".
    `stopped: False` means no chain was armed for this space.
    """
    space, agent_space = _space_id(space), _space_id(agent_space)
    return _for(account, _stop_backfill, space, agent_space, account,
                miss={"stopped": False, "disarmed": []})


def _stop_backfill(address, space, agent_space, named):
    state_id, state = _ensure_state(space, address)
    gen = int(state.get("chain_gen") or 0)
    if not gen:
        return {"stopped": False, "disarmed": [], "gen": 0,
                "note": "no backfill chain was ever armed for this account "
                        "in this space"}
    anchor = _trigger_anchor(agent_space)
    prefixes = [_hop_prefix(space, address, gen)]
    # a hop armed before accounts has no account in its id and follows
    # the default account: it is this chain's only when that is `address`
    if not named or (_auth.status().get("account") or "").lower() == address:
        prefixes.append(_hop_prefix(space, None, gen))
    disarmed = []
    for rec in _any.query(agent_space, anchor, "agent_triggers", limit=500):
        tid = str(rec.get("id") or "")
        if not tid.startswith(tuple(prefixes)) or not rec.get("enabled", True):
            continue
        _any.modify(agent_space, {
            "objectId": anchor, "dataset": "agent_triggers",
            "records": [{"id": tid, "ops": [
                {"type": "$set", "path": "enabled", "value": False}]}]})
        disarmed.append(tid)
    # bump-after-disarm: the running hop (if any) already armed its
    # successor — disabled above; anything it arms after this point
    # carries the old gen and exits as stale (_chain_hop)
    _any.update_object(space, state_id, {"sync_state": {
        "chain_gen": gen + 1, "chain_failures": 0}})
    legacy = any(not t.startswith(prefixes[0]) for t in disarmed)
    _prog.fail(space, _job(None if legacy else address), error="backfill stopped",
               detail=f"stopped at hop {int(state.get('chain_hop') or 0)} "
                      f"— {len(disarmed)} pending hop(s) disarmed")
    return {"stopped": True, "disarmed": disarmed, "gen": gen,
            "syncedCount": int(state.get("synced_count") or 0),
            "pageToken": state.get("page_token") or "",
            "note": "checkpoint kept — start_backfill with the same q "
                    "resumes from here"}


@span("gmailSync.retry_skipped", kind="mutator")  # noqa: F821 - guest global
def retry_skipped(space, account=None):
    # ADR-012 §2
    """Re-process the messages earlier ticks skipped.

    Returns {retried, made, gone, stillSkipped, skippedCount, fuelStop?,
    account}. account: whose mailbox; None = the default account's.

    The retry path for `status().skipped`: hydrates those ids
    again — no re-listing of the mailbox — and runs them through the
    CURRENT cleaner. A message that now converts lands as a record and
    leaves the list; one that still fails stays with the fresh reason;
    one Gmail no longer has is dropped as gone. Bounded by the kept
    worklist (newest 1000) and by fuel (fuelStop: True = call again).
    """
    out = {"mode": "retry", "retried": 0, "made": 0, "skipped": 0,
           "failed": 0, "gone": 0}
    return _for(account, _retry_skipped, _space_id(space), out, miss=out)


def _retry_skipped(address, space, out):
    import json as _json

    state_id, state = _ensure_state(space, address)
    entries = _json.loads(state.get("skipped") or "[]")
    if not entries:
        return {**out, "stillSkipped": 0, "skippedCount": 0,
                "note": "nothing skipped — every listed message is synced"}
    mailbox_id = _ensure_mailbox(space, state_id, state, address)
    if not mailbox_id:
        return {**out, "error": _NOT_CONNECTED}
    still, ids = [], [e["id"] for e in entries]
    for i in range(0, len(ids), _HYDRATE_CHUNK):
        if _fuel_low():
            out["fuelStop"] = True
            still += entries[i:]          # untouched tail keeps its place
            break
        chunk = ids[i:i + _HYDRATE_CHUNK]
        raws, miss = _batch_get(chunk, "full")
        records, again = [], []
        for mid in chunk:
            if mid not in raws:
                why = miss.get(mid, "missing")
                if why in ("gone", "missing"):
                    out["gone"] += 1      # deleted in Gmail — nothing to sync
                else:                     # throttled or another error: kept
                    again.append({"id": mid, "error": why})
                    out["rateLimited"] = out.get("rateLimited") or why == "throttled"
                continue
            out["retried"] += 1
            rec = _record_or_skip(out, again, raws[mid])
            if rec:
                records.append(rec)
        if records:
            _upsert(out, space, mailbox_id, records)
        still += again
        if out.get("rateLimited"):
            still += entries[i + _HYDRATE_CHUNK:]   # untouched tail keeps its place
            break
    _any.update_object(space, state_id, {"sync_state": {
        "skipped": _json.dumps(still), "skipped_count": len(still),
        "synced_count": int(state.get("synced_count") or 0) + out["made"]}})
    return {**out, "stillSkipped": len(still), "skippedCount": len(still)}


def _status_of(space, st):
    """One state as status reports it."""
    import json as _json

    count, mid = 0, st.get("mailbox_id") or ""
    if mid:
        agg = _any.aggregate(space, [{"$count": "n"}],
                             object_id=mid, dataset=_DATASET)
        recs = (agg or {}).get("records") or []
        count = int((recs[0] or {}).get("n") or 0) if recs else 0
    skipped = _json.loads(st.get("skipped") or "[]")
    return {"account": (st.get("account") or "").lower(),
            "q": st.get("last_q") or "",
            "cursor": st.get("cursor") or "",
            "pageToken": st.get("page_token") or "",
            "syncedCount": int(st.get("synced_count") or 0),
            "skippedCount": int(st.get("skipped_count") or 0),
            "skipped": skipped[-20:],
            "mailboxId": mid, "emailCount": count}


@span("gmailSync.status", kind="getter")  # noqa: F821 - guest global
def status(space, account=None):
    """Sync bookkeeping → {q, cursor, pageToken, syncedCount, skippedCount, …}.

    Returns {account, q, cursor, pageToken, syncedCount, skippedCount,
    skipped, mailboxId, emailCount, mailboxes} for one account's
    mailbox: `account`, else the default Google account. mailboxes =
    the same fields for EVERY mailbox synced into this space, one per
    account — read it when the user did not say which mailbox.

    `q` is the COVERAGE: the Gmail query the last backfill listed
    (empty = never armed). The corpus contains that scope and nothing
    older — never infer coverage from a default or from the dates of
    synced messages (a 7d corpus also "falls within" two weeks). A
    wider ask ⇒ re-arm start_backfill with the wider q. emailCount is
    the live email_messages record count on the mailbox (server-side
    $count); a cursor with an empty pageToken means backlog drained,
    ticking incrementally. skippedCount = messages listed but NOT
    synced because the cleaner could not process them (so syncedCount
    stays honest); `skipped` shows the newest 20 with the reason —
    `retry_skipped(space)` re-runs them, no re-listing.
    """
    types = {t.get("xKey") for t in _any.list_types(space)}
    if "sync_state" not in types:
        return {"configured": False, "emailCount": 0, "mailboxes": []}
    rows = _state_rows(space)
    # a read: nothing is stamped here. A state from before accounts has
    # no `account` and answers for the default one.
    wanted = (account or "").strip().lower()
    if not wanted:
        wanted = (_auth.status().get("account") or "").lower()
    mine = [r for r in rows if _account_of(r) == wanted]
    if not mine and not account:
        mine = [r for r in rows if not _account_of(r)] or rows
    boxes = [_status_of(space, dict(r.get("sync_state") or {})) for r in rows]
    if not mine:
        return {"configured": False, "account": wanted, "emailCount": 0,
                "mailboxes": boxes}
    out = _status_of(space, dict(mine[0].get("sync_state") or {}))
    return {"configured": True, **out, "account": out["account"] or wanted,
            "mailboxes": boxes}


def main(args):
    # trigger entry (§1): cron args {"space", "q"?, "maxMessages"?,
    # "account"?}; backfill-chain hops add {"chain": True, "triggerSpace",
    # "gen", "hop"}. No "account" (a trigger from before accounts, or the
    # brain's cron): the default account, resolved at each tick.
    account = args.get("account") or None
    miss = {"mode": "none", "made": 0, "done": False}
    if args.get("chain"):
        return _for(account, _chain_hop, args["space"],
                    args.get("q") or _DEFAULT_Q, args["triggerSpace"],
                    int(args.get("hop") or 1), int(args.get("gen") or 0),
                    account, miss=miss)
    return _for(account, _tick, args["space"], args.get("q"),
                args.get("maxMessages"), miss=miss)
