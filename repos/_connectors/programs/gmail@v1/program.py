"""Gmail connector — multi-account read + host-gated drafts (no send).

Search/read messages, threads, and labels, plus create/update/list/get/
delete drafts (host blocks autonomous sends). Pass `account` (e.g. "work")
to select a googleAuth slot; omit for the default account. Methods return
{ok, ...} or {ok: False, error}. Scopes: gmail.readonly, gmail.compose."""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# Tokens never enter guest code: every request names the managed
# `credential: {ref: "connector.oauth.google[.<slot>]", ...}` (from
# googleAuth@v1) and the broker refreshes/injects host-side at
# request time (anybao ADR-011 §6), enforcing drafts-only writes.

import base64
import re
from email.header import Header
from email.utils import formataddr, getaddresses

_auth = use("googleAuth@v1")  # noqa: F821 - guest global
_CRED = _auth._CRED

_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
_DEFAULT_MAX = 20
_HARD_MAX = 100
_MAX_RETRIES = 3
_TIMEOUT_S = 60
_BODY_CAP = 20_000

_AUTH_PREFIXES = ("not_connected", "oauth_reconsent_required",
                  "not_configured", "consent_timeout", "invalid_account")


def _clamp(n):
    if not isinstance(n, (int, float)) or n <= 0:
        return _DEFAULT_MAX
    return min(int(n), _HARD_MAX)


def _quote(s):
    """Percent-encode for a URL query value (no urllib in the kernel)."""
    safe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"
    return "".join(c if c in safe else "".join(f"%{b:02X}" for b in c.encode()) for c in str(s))


def _qs(params):
    """?k=v&k=v query string; list values repeat the key (labelIds);
    None/"" skipped. The broker's `params` kwarg can't repeat keys,
    hence guest-side assembly."""
    parts = []
    for k, v in params.items():
        if v is None or v == "" or v == []:
            continue
        for item in v if isinstance(v, list) else [v]:
            if item is None or item == "":
                continue
            parts.append(f"{_quote(k)}={_quote(item)}")
    return "?" + "&".join(parts) if parts else ""


def _request(method, path, body=None, account=None, need_scope="gmail.readonly"):
    """One authed Gmail HTTP call with bounded 429 backoff → {ok, body} |
    {ok: False, error, status?}."""
    cred = _auth.cred(account)
    fn = getattr(http, method)  # noqa: F821 - guest global
    kw = {"timeout": _TIMEOUT_S, "credential": cred}
    if body is not None:
        kw["json"] = body
    for attempt in range(_MAX_RETRIES + 1):
        try:
            resp = fn(_BASE + path, **kw)
        except EffectError as e:  # noqa: F821 - guest global
            msg = str(e)
            if msg.startswith(_AUTH_PREFIXES):
                return {"ok": False, "error": _auth._friendly(msg)}
            if msg.startswith("oauth_write_blocked"):
                return {"ok": False, "error": msg}
            return {"ok": False, "error": f"request failed: {msg}"}
        if resp.status == 429 and attempt < _MAX_RETRIES:
            try:
                wait = int(resp.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0
            effect("sleep", {"seconds": min(max(wait, 2 ** attempt), 60)})  # noqa: F821 - guest global
            continue
        if resp.status >= 300:
            if resp.status == 429:
                return {"ok": False, "status": 429,
                        "error": f"Gmail rate limit — still throttled after "
                                 f"{_MAX_RETRIES} retries; back off and retry later."}
            acct_arg = f'account="{account}"' if account else ""
            if resp.status == 401:
                return {"ok": False, "status": 401,
                        "error": f"Gmail rejected the token (HTTP 401) — run "
                                 f"googleAuth.connect({acct_arg}) in a user-facing turn "
                                 f"to reauthorize."}
            if resp.status == 403:
                reauth = f'account="{account}", drafts=True' if (
                    account and need_scope == "gmail.compose") else (
                    "drafts=True" if need_scope == "gmail.compose" else acct_arg)
                return {"ok": False, "status": 403,
                        "error": f"Gmail denied access (HTTP 403) — the grant is likely "
                                 f"missing the {need_scope} scope; re-run "
                                 f"googleAuth.connect({reauth}) to extend consent."}
            try:
                api_msg = (resp.json().get("error") or {}).get("message") or f"HTTP {resp.status}"
            except (ValueError, AttributeError):
                api_msg = f"HTTP {resp.status}"
            return {"ok": False, "status": resp.status, "error": f"Gmail error: {api_msg}"}
        if resp.status == 204 or not (getattr(resp, "text", "") or "").strip():
            return {"ok": True, "body": {}}
        try:
            return {"ok": True, "body": resp.json()}
        except ValueError:
            return {"ok": False, "error": "Gmail returned a non-JSON body"}
    return {"ok": False, "error": "unreachable"}  # the last attempt returns above


def _get(path, account=None):
    return _request("get", path, account=account, need_scope="gmail.readonly")


def _mutate(method, path, body=None, account=None):
    return _request(method, path, body=body, account=account, need_scope="gmail.compose")


def _b64url(data):
    """Gmail body data is URL-safe base64 without padding → utf-8 text."""
    if not data or not isinstance(data, str):
        return ""
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
            "utf-8", errors="replace")
    except (ValueError, TypeError):
        return ""


def _headers_of(payload):
    """{from,to,cc,subject,date,list_unsubscribe,precedence} from
    payload.headers (case-insensitive). The last two are the bulk-mail
    signals (ADR-012 §5 noise gate) — dropping them left sender
    classification to address heuristics alone."""
    out = {"from": "", "to": "", "cc": "", "subject": "", "date": "",
           "list-unsubscribe": "", "precedence": ""}
    for h in (payload or {}).get("headers") or []:
        name = (h.get("name") or "").lower()
        if name in out:
            out[name] = h.get("value") or ""
    return out


def _find_part(payload, mime):
    """Depth-first first part of `mime` with body data → decoded text."""
    if not payload:
        return ""
    if payload.get("mimeType") == mime and (payload.get("body") or {}).get("data"):
        return _b64url(payload["body"]["data"])
    for part in payload.get("parts") or []:
        got = _find_part(part, mime)
        if got:
            return got
    return ""


def _strip_html(s):
    """Crude html→text fallback for html-only mail — lossy by design."""
    t = re.sub(r"<\s*(script|style)[^>]*>.*?<\s*/\s*\1\s*>", " ", s or "",
               flags=re.I | re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    for ent, ch in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"),
                    ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'")):
        t = t.replace(ent, ch)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _extract_text(payload):
    plain = _find_part(payload, "text/plain")
    if plain:
        return plain
    html = _find_part(payload, "text/html")
    return _strip_html(html) if html else ""


def _trim_message(raw):
    """Raw messages.get → the trimmed shape (the MIME tree is dropped)."""
    if not raw:
        return None
    h = _headers_of(raw.get("payload"))
    body = _extract_text(raw.get("payload"))
    if len(body) > _BODY_CAP:
        body = body[:_BODY_CAP] + "\n…[truncated]"
    return {"id": raw.get("id"), "threadId": raw.get("threadId"),
            "labelIds": raw.get("labelIds") or [],
            "internalDate": raw.get("internalDate"),
            "from": h["from"], "to": h["to"], "cc": h["cc"],
            "subject": h["subject"], "date": h["date"],
            "list_unsubscribe": h["list-unsubscribe"],
            "precedence": h["precedence"],
            "snippet": raw.get("snippet") or "", "body": body}


def _clean_header(val):
    """Collapse CR/LF into spaces so header values cannot inject headers."""
    return re.sub(r"[\r\n]+", " ", str(val or "")).strip()


def _format_addrs(val):
    """Format an address string or list of addresses safely for RFC 2822."""
    raw = [_clean_header(v) for v in val] if isinstance(val, list) else [_clean_header(val)]
    parsed = getaddresses([v for v in raw if v])
    formatted = [formataddr((_clean_header(name), _clean_header(addr)))
                 for name, addr in parsed if addr]
    if formatted:
        return ", ".join(formatted)
    return ", ".join(v for v in raw if v)


def _encode_subject(val):
    s = _clean_header(val)
    return s if s.isascii() else Header(s, "utf-8").encode()


def _build_raw_mime(to, subject, body, cc=None, bcc=None,
                    in_reply_to=None, references=None):
    """Build a UTF-8 RFC 2822 text/plain message → unpadded base64url string."""
    headers = [f"To: {_format_addrs(to)}"]
    if cc:
        cc_str = _format_addrs(cc)
        if cc_str:
            headers.append(f"Cc: {cc_str}")
    if bcc:
        bcc_str = _format_addrs(bcc)
        if bcc_str:
            headers.append(f"Bcc: {bcc_str}")
    headers.append(f"Subject: {_encode_subject(subject)}")
    if in_reply_to:
        headers.append(f"In-Reply-To: {_clean_header(in_reply_to)}")
    if references:
        headers.append(f"References: {_clean_header(references)}")
    headers.extend([
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=utf-8",
        "Content-Transfer-Encoding: 8bit",
    ])
    norm_body = (body or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    raw = "\r\n".join(headers) + "\r\n\r\n" + norm_body
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


@span("gmail.list_messages", kind="getter")  # noqa: F821 - guest global
def list_messages(q=None, label_ids=None, max_results=None, page_token=None, account=None):
    """Message stubs by Gmail query/labels → {ok, messages, nextPageToken, resultSizeEstimate}.

    messages are {id, threadId} stubs — fetch bodies one by one with
    get_message (20 quota units each; that's why pages cap at 100).
    q uses Gmail search syntax (from:, newer_than:7d, is:unread…).
    account: optional googleAuth slot name (omit for default)."""
    r = _get("/messages" + _qs({"q": q, "labelIds": label_ids,
                                "maxResults": _clamp(max_results),
                                "pageToken": page_token}),
             account=account)
    if not r["ok"]:
        return r
    b = r["body"] or {}
    return {"ok": True, "messages": b.get("messages") or [],
            "nextPageToken": b.get("nextPageToken"),
            "resultSizeEstimate": b.get("resultSizeEstimate")}


@span("gmail.search", kind="getter")  # noqa: F821 - guest global
def search(query, label_ids=None, max_results=None, page_token=None, account=None):
    """Gmail q: search → {ok, messages, nextPageToken, resultSizeEstimate}.

    Same as list_messages with a required query, e.g.
    "from:boss newer_than:7d is:unread". account selects a googleAuth slot."""
    if not query or not isinstance(query, str):
        return {"ok": False,
                "error": 'query is required (Gmail q: syntax, e.g. "newer_than:7d from:boss")'}
    return list_messages(q=query, label_ids=label_ids,
                         max_results=max_results, page_token=page_token, account=account)


@span("gmail.get_message", kind="getter")  # noqa: F821 - guest global
def get_message(id, account=None):
    """One message decoded → {ok, message} — headers + snippet + text body.

    message = {id, threadId, labelIds, internalDate, from, to, cc,
    subject, date, list_unsubscribe, precedence, snippet, body} — the
    derived keys are the decoded header scalars and body;
    list_unsubscribe/precedence are the bulk-mail signals (empty for
    most human mail). body is the first text/plain part
    (html-stripped fallback), capped at 20k chars; the raw MIME
    payload tree never returns."""
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    r = _get(f"/messages/{_quote(id)}" + _qs({"format": "full"}), account=account)
    if not r["ok"]:
        return r
    msg = _trim_message(r["body"])
    if not msg:
        return {"ok": False, "error": f"message not found: {id}"}
    return {"ok": True, "message": msg}


@span("gmail.get_thread", kind="getter")  # noqa: F821 - guest global
def get_thread(id, account=None):
    """Every message of a thread, in order → {ok, id, messages}.

    messages carry the same trimmed shape as get_message."""
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    r = _get(f"/threads/{_quote(id)}" + _qs({"format": "full"}), account=account)
    if not r["ok"]:
        return r
    b = r["body"] or {}
    msgs = [m for m in (_trim_message(raw) for raw in b.get("messages") or []) if m]
    return {"ok": True, "id": b.get("id") or id, "messages": msgs}


@span("gmail.list_labels", kind="getter")  # noqa: F821 - guest global
def list_labels(account=None):
    """The account's labels → {ok, labels: [{id, name, type}]}.

    No pagination — Gmail returns the full set; also the cheapest
    connectivity check."""
    r = _get("/labels", account=account)
    if not r["ok"]:
        return r
    labels = [{"id": lb.get("id"), "name": lb.get("name"), "type": lb.get("type")}
              for lb in (r["body"] or {}).get("labels") or []]
    return {"ok": True, "labels": labels}


@span("gmail.list_drafts", kind="getter")  # noqa: F821 - guest global
def list_drafts(q=None, max_results=None, page_token=None, account=None):
    """Draft stubs → {ok, drafts: [{id, message: {id, threadId}}], nextPageToken}."""
    r = _get("/drafts" + _qs({"q": q, "maxResults": _clamp(max_results),
                              "pageToken": page_token}),
             account=account)
    if not r["ok"]:
        return r
    b = r["body"] or {}
    drafts = [{"id": d.get("id"), "message": d.get("message")}
              for d in b.get("drafts") or []]
    return {"ok": True, "drafts": drafts, "nextPageToken": b.get("nextPageToken")}


@span("gmail.get_draft", kind="getter")  # noqa: F821 - guest global
def get_draft(id, account=None):
    """One draft decoded → {ok, id, message}."""
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    r = _get(f"/drafts/{_quote(id)}" + _qs({"format": "full"}), account=account)
    if not r["ok"]:
        return r
    b = r["body"] or {}
    return {"ok": True, "id": b.get("id") or id, "message": _trim_message(b.get("message"))}


@span("gmail.create_draft", kind="mutator")  # noqa: F821 - guest global
def create_draft(to, subject, body, cc=None, bcc=None, thread_id=None,
                 in_reply_to=None, references=None, account=None):
    """Create a Gmail draft (never sends) → {ok, id, message}.

    to: recipient email string or list. Pass thread_id (+ optional
    in_reply_to / references Message-IDs) to thread a reply draft.
    Host enforces drafts-only: autonomous send endpoints are blocked."""
    if not to or (not isinstance(to, (str, list))):
        return {"ok": False, "error": "to is required"}
    if isinstance(to, list) and not any(str(x or "").strip() for x in to):
        return {"ok": False, "error": "to is required"}
    if isinstance(to, str) and not to.strip():
        return {"ok": False, "error": "to is required"}
    raw = _build_raw_mime(to, subject, body, cc=cc, bcc=bcc,
                          in_reply_to=in_reply_to, references=references)
    payload = {"message": {"raw": raw}}
    if thread_id:
        payload["message"]["threadId"] = str(thread_id)
    r = _mutate("post", "/drafts", body=payload, account=account)
    if not r["ok"]:
        return r
    b = r["body"] or {}
    msg = _trim_message(b.get("message")) or b.get("message")
    return {"ok": True, "id": b.get("id"), "message": msg}


@span("gmail.update_draft", kind="mutator")  # noqa: F821 - guest global
def update_draft(id, to, subject, body, cc=None, bcc=None, thread_id=None,
                 in_reply_to=None, references=None, account=None):
    """Replace an existing Gmail draft (never sends) → {ok, id, message}."""
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    if not to or (not isinstance(to, (str, list))):
        return {"ok": False, "error": "to is required"}
    if isinstance(to, list) and not any(str(x or "").strip() for x in to):
        return {"ok": False, "error": "to is required"}
    if isinstance(to, str) and not to.strip():
        return {"ok": False, "error": "to is required"}
    raw = _build_raw_mime(to, subject, body, cc=cc, bcc=bcc,
                          in_reply_to=in_reply_to, references=references)
    payload = {"message": {"raw": raw}}
    if thread_id:
        payload["message"]["threadId"] = str(thread_id)
    r = _mutate("put", f"/drafts/{_quote(id)}", body=payload, account=account)
    if not r["ok"]:
        return r
    b = r["body"] or {}
    msg = _trim_message(b.get("message")) or b.get("message")
    return {"ok": True, "id": b.get("id") or id, "message": msg}


@span("gmail.delete_draft", kind="mutator")  # noqa: F821 - guest global
def delete_draft(id, account=None):
    """Delete a Gmail draft → {ok, id}."""
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    r = _mutate("delete", f"/drafts/{_quote(id)}", account=account)
    if not r["ok"]:
        return r
    return {"ok": True, "id": id}


def main(args):
    args = args if isinstance(args, dict) else {}
    return list_labels(account=args.get("account"))
