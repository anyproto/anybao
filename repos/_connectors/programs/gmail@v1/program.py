"""Gmail connector — search, messages, threads, labels; drafts, never send.

Message stubs by Gmail query/labels, one message decoded (headers +
snippet + text/plain body — never the raw MIME tree), whole threads
in order, the label list, a q: search wrapper, and create_draft: a
draft the USER reviews and sends — bao cannot send mail. Auth rides
googleAuth@v1; create_draft needs its "drafts" grant (ask the user,
then googleAuth.connect(grant="drafts")). Every method takes
account="a@b.c" for one of several connected accounts
(googleAuth.accounts()); none = the default. Returns {ok, ...} or
{ok: False, error}. Synced mail: any's `get_skill("gmailSync")`.
"""

__any_tool__ = True  # agent-callable (ADR-010 §4)
__any_collections__ = {"connector": {}}  # in the app's Connectors list (ADR-010 §4a)

# Tokens never enter guest code: every request names the managed
# `credential: {ref: "connector.oauth.google", ...}` (from
# googleAuth@v1) and the broker refreshes/injects host-side at
# request time (anybao ADR-011 §6). Trim, don't rename (C1): kept
# fields carry Gmail's own names (id, threadId, labelIds, snippet,
# internalDate); the derived keys are the decoded header/body scalars
# Gmail buries in the MIME tree (from, to, cc, subject, date, body).

import base64
import re
from email.header import Header  # tier-1 stdlib (ADR-012 §6)
from email.utils import formataddr, getaddresses

_auth = use("googleAuth@v1")  # noqa: F821 - guest global
_CRED = _auth._CRED

_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
_DEFAULT_MAX = 20
_HARD_MAX = 100
_BODY_CAP = 20_000

_DRAFT_BODY_CAP = 200_000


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
    hence guest-side assembly.
    """
    parts = []
    for k, v in params.items():
        if v is None or v == "" or v == []:
            continue
        for item in v if isinstance(v, list) else [v]:
            if item is None or item == "":
                continue
            parts.append(f"{_quote(k)}={_quote(item)}")
    return "?" + "&".join(parts) if parts else ""


def _get(path, post=None):
    """One authed GET — or, with `post`, a POST of that JSON — through
    googleAuth's family request (retry on a throttle, the 403 split)
    → {ok, body} | {ok: False, error, status?, rate_limited?}.
    """
    return _auth._request(
        _BASE + path, verb="post" if post is not None else "get", json=post,
        name="Gmail",
        scope_help="the grant is likely missing the gmail.readonly scope; "
                   "re-run googleAuth.connect() to extend consent.",
        write_help="the drafts grant is likely missing its scope; ask the "
                   'user, then run googleAuth.connect(grant="drafts") again.')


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
    classification to address heuristics alone.
    """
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


@span("gmail.list_messages", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def list_messages(q=None, label_ids=None, max_results=None, page_token=None, account=None):
    """Message stubs by Gmail query/labels → {ok, messages, nextPageToken, resultSizeEstimate}.

    messages are {id, threadId} stubs — fetch bodies one by one with
    get_message (20 quota units each; that's why pages cap at 100).
    q uses Gmail search syntax (from:, newer_than:7d, is:unread…).
    account: the address of a connected Google account; None = the default one.
    """
    r = _get("/messages" + _qs({"q": q, "labelIds": label_ids,
                                "maxResults": _clamp(max_results),
                                "pageToken": page_token}))
    if not r["ok"]:
        return r
    b = r["body"] or {}
    return {"ok": True, "messages": b.get("messages") or [],
            "nextPageToken": b.get("nextPageToken"),
            "resultSizeEstimate": b.get("resultSizeEstimate")}


@span("gmail.search", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def search(query, label_ids=None, max_results=None, page_token=None, account=None):
    """Gmail q: search → {ok, messages, nextPageToken, resultSizeEstimate}.

    Same as list_messages with a required query, e.g.
    "from:boss newer_than:7d is:unread".
    account: the address of a connected Google account; None = the default one.
    """
    if not query or not isinstance(query, str):
        return {"ok": False,
                "error": 'query is required (Gmail q: syntax, e.g. "newer_than:7d from:boss")'}
    return list_messages(q=query, label_ids=label_ids,
                         max_results=max_results, page_token=page_token)


@span("gmail.get_message", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def get_message(id, account=None):
    """One message decoded → {ok, message} — headers + snippet + text body.

    message = {id, threadId, labelIds, internalDate, from, to, cc,
    subject, date, list_unsubscribe, precedence, snippet, body} — the
    derived keys are the decoded header scalars and body;
    list_unsubscribe/precedence are the bulk-mail signals (empty for
    most human mail). body is the first text/plain part
    (html-stripped fallback), capped at 20k chars; the raw MIME
    payload tree never returns.
    account: the address of a connected Google account; None = the default one.
    """
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    r = _get(f"/messages/{_quote(id)}" + _qs({"format": "full"}))
    if not r["ok"]:
        return r
    msg = _trim_message(r["body"])
    if not msg:
        return {"ok": False, "error": f"message not found: {id}"}
    return {"ok": True, "message": msg}


@span("gmail.get_thread", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def get_thread(id, account=None):
    """Every message of a thread, in order → {ok, id, messages}.

    messages carry the same trimmed shape as get_message.
    account: the address of a connected Google account; None = the default one.
    """
    if not id or not isinstance(id, str):
        return {"ok": False, "error": "id is required"}
    r = _get(f"/threads/{_quote(id)}" + _qs({"format": "full"}))
    if not r["ok"]:
        return r
    b = r["body"] or {}
    msgs = [m for m in (_trim_message(raw) for raw in b.get("messages") or []) if m]
    return {"ok": True, "id": b.get("id") or id, "messages": msgs}


@span("gmail.list_labels", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def list_labels(account=None):
    """The account's labels → {ok, labels: [{id, name, type}]}.

    No pagination — Gmail returns the full set; also the cheapest
    connectivity check.
    account: the address of a connected Google account; None = the default one.
    """
    r = _get("/labels")
    if not r["ok"]:
        return r
    labels = [{"id": lb.get("id"), "name": lb.get("name"), "type": lb.get("type")}
              for lb in (r["body"] or {}).get("labels") or []]
    return {"ok": True, "labels": labels}


def _addresses(value, field):
    """`to`/`cc`/`bcc` (a string or a list of strings, each "a@b.c" or
    "Name <a@b.c>") → the header value, one address per folded line.
    Raises ValueError on a value that is not an address list.
    """
    items = [value] if isinstance(value, str) else list(value or [])
    for item in items:
        # a line break inside a value would start a header of its own
        if not isinstance(item, str) or "\r" in item or "\n" in item:
            raise ValueError(f"{field} must be an address or a list of addresses")
    out = []
    for name, addr in getaddresses(items):
        if not re.fullmatch(r"[^@\s<>,;:\"]+@[^@\s<>,;:\"]+\.[^@\s<>,;:\"]+", addr or ""):
            raise ValueError(f"{field}: {addr or name!r} is not an email address")
        out.append(formataddr((name, addr)))
    return ",\r\n ".join(out)


def _text_header(value, field):
    """One unstructured header value; non-ASCII as RFC 2047 words."""
    if not isinstance(value, str) or "\r" in value or "\n" in value:
        raise ValueError(f"{field} must be one line of text")
    if value.isascii():
        return value
    return Header(value, "utf-8", header_name=field).encode(linesep="\r\n")


def _rfc822(headers, body):
    """The message Gmail stores: the given (name, value) headers and a
    utf-8 text/plain body, base64 on the wire so any text survives.
    """
    lines = [f"{name}: {value}" for name, value in headers if value]
    lines += ["MIME-Version: 1.0",
              'Content-Type: text/plain; charset="utf-8"',
              "Content-Transfer-Encoding: base64", ""]
    encoded = base64.encodebytes(body.encode("utf-8")).decode("ascii")
    return "\r\n".join(lines + encoded.splitlines()) + "\r\n"


def _reply_headers(reply_to):
    """What a reply to Gmail message `reply_to` needs → {ok, threadId,
    in_reply_to, references, subject} | the failed read.
    """
    r = _get(f"/messages/{_quote(reply_to)}" + _qs({
        "format": "metadata",
        "metadataHeaders": ["Message-ID", "References", "Subject"]}))
    if not r["ok"]:
        return r
    raw = r["body"] or {}
    found = {(h.get("name") or "").lower(): h.get("value") or ""
             for h in (raw.get("payload") or {}).get("headers") or []}
    msg_id = found.get("message-id", "").strip()
    # ids only: nothing of the old message becomes a header line here
    ids = re.findall(r"<[^<>\s]+>", found.get("references", "") + " " + msg_id)
    subject = " ".join(found.get("subject", "").split())
    if subject and not subject.lower().startswith("re:"):
        subject = "Re: " + subject
    return {"ok": True, "threadId": raw.get("threadId"),
            "in_reply_to": ids[-1] if msg_id and ids else "",
            "references": "\r\n ".join(ids), "subject": subject}


@span("gmail.create_draft", kind="mutator")  # noqa: F821 - guest global
@_auth._for_account
def create_draft(to, subject=None, body="", cc=None, bcc=None, reply_to=None, account=None):
    """Create a Gmail draft for the user to review and send → {ok, id, message}.

    Nothing is sent: bao cannot send mail. Tell the user the draft is
    in Gmail ▸ Drafts; they edit and send it. Needs the "drafts" grant:
    on grant_required ask the user, then
    googleAuth.connect(grant="drafts"). to/cc/bcc: "a@b.c",
    "Name <a@b.c>", or a list of them. body: plain text (no HTML, no
    attachments). reply_to: a Gmail message id — the draft joins that
    thread, and subject defaults to "Re: …". A draft cannot be changed
    or deleted from here; to revise, create a new one. id is the draft
    id; message = {id, threadId, labelIds}, Gmail's own names.
    account: the address of a connected Google account; None = the default one.
    """
    if not isinstance(body, str):
        return {"ok": False, "error": "body must be text"}
    if len(body) > _DRAFT_BODY_CAP:
        return {"ok": False, "error": f"body is over {_DRAFT_BODY_CAP} characters"}
    reply = None
    if reply_to is not None:
        if not reply_to or not isinstance(reply_to, str):
            return {"ok": False, "error": "reply_to must be a Gmail message id"}
        reply = _reply_headers(reply_to)
        if not reply["ok"]:
            return reply
        subject = subject or reply["subject"]
    try:
        headers = [("To", _addresses(to, "to")),
                   ("Cc", _addresses(cc, "cc")),
                   ("Bcc", _addresses(bcc, "bcc")),
                   ("Subject", _text_header(subject or "", "Subject"))]
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if not headers[0][1]:
        return {"ok": False, "error": "to is required: an address or a list of addresses"}
    message = {}
    if reply:
        headers += [("In-Reply-To", reply["in_reply_to"]),
                    ("References", reply["references"])]
        if reply["threadId"]:
            message["threadId"] = reply["threadId"]
    raw = _rfc822(headers, body).encode("ascii")
    message["raw"] = base64.urlsafe_b64encode(raw).decode("ascii")
    r = _get("/drafts", post={"message": message})
    if not r["ok"]:
        return r
    draft = r["body"] or {}
    made = draft.get("message") or {}
    return {"ok": True, "id": draft.get("id"),
            "message": {"id": made.get("id"), "threadId": made.get("threadId"),
                        "labelIds": made.get("labelIds") or []}}


def main(args):
    return list_labels()
