"""programs/gmail@v1 through the REAL guest kernel. Inline fixtures
model live Gmail v1 replies. Pinned here: the trimmed message shape
(Gmail's own field names + the documented derived header/body keys,
C1), base64url MIME decoding (plain, nested multipart, html-only
fallback), repeated-key query assembly (labelIds), the managed-ref
credential plumbing (ADR-011 §4 full shape), the typed not-connected
contract (prefix match → googleAuth.connect() guidance), 429 and
403-rate-limit backoff through the sleep effect, and the 403 reason
split (throttle vs missing scope vs other).
"""

import base64
import json

from connectorenv import connector_kernel

CRED = {"ref": "connector.oauth.google", "header": "Authorization",
        "prefix": "Bearer "}


def b64url(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def ok_json(body):
    return {"status": 200, "headers": {}, "body": json.dumps(body), "url": ""}


MESSAGE = {
    "id": "m1", "threadId": "t1", "labelIds": ["INBOX", "UNREAD"],
    "historyId": "h9", "internalDate": "1785400000000",
    "snippet": "hey — quick question",
    "payload": {
        "mimeType": "multipart/alternative",
        "headers": [
            {"name": "From", "value": "Boss <boss@example.com>"},
            {"name": "To", "value": "me@example.com"},
            {"name": "Subject", "value": "quick question"},
            {"name": "Date", "value": "Thu, 30 Jul 2026 09:00:00 +0200"},
        ],
        "parts": [
            {"mimeType": "text/plain", "body": {"data": b64url("plain wins\nover html")}},
            {"mimeType": "text/html", "body": {"data": b64url("<p>plain wins</p>")}},
        ],
    },
}

TRIMMED = {
    "id": "m1", "threadId": "t1", "labelIds": ["INBOX", "UNREAD"],
    "internalDate": "1785400000000",
    "from": "Boss <boss@example.com>", "to": "me@example.com", "cc": "",
    "subject": "quick question", "date": "Thu, 30 Jul 2026 09:00:00 +0200",
    "list_unsubscribe": "", "precedence": "",
    "snippet": "hey — quick question", "body": "plain wins\nover html",
}


class FakeGmail:
    """Routes http.get by url substring — first match wins; a list
    value is a consumable script (429 retries); an Exception raises
    host-side → guest EffectError. Captures sleep effects.
    """

    def __init__(self, routes):
        self.routes = list(routes)
        self.requests = []
        self.slept = []

    def __call__(self, name, payload):
        if name == "sleep":
            self.slept.append(payload["seconds"])
            return {"slept": payload["seconds"]}
        assert name == "http.get", f"unexpected effect {name}"
        assert payload["credential"] == CRED
        self.requests.append(payload)
        for pattern, resp in self.routes:
            if pattern in payload["url"]:
                if isinstance(resp, list):
                    resp = resp.pop(0) if len(resp) > 1 else resp[0]
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"no route for {payload['url']}")


def load(routes):
    fake = FakeGmail(routes)
    gm = connector_kernel(effect=fake).use("gmail@v1")
    return gm, fake


# ---- transport + auth contract ----------------------------------------------

def test_list_labels_and_credential_plumbing():
    gm, fake = load([("/labels", ok_json({"labels": [
        {"id": "INBOX", "name": "INBOX", "type": "system",
         "messagesTotal": 991}]}))])
    out = gm.list_labels()
    # trimmed to id/name/type — the count fields stay behind
    assert out == {"ok": True, "labels": [
        {"id": "INBOX", "name": "INBOX", "type": "system"}]}
    req = fake.requests[0]
    assert req["url"].startswith("https://gmail.googleapis.com/gmail/v1/users/me")
    assert req["credential"] == CRED


def test_not_connected_maps_to_connect_help():
    not_connected = type("not_connected", (Exception,), {})(
        "google is not connected — run the provider's connect first")
    gm, _ = load([("/labels", not_connected)])
    out = gm.list_labels()
    assert out["ok"] is False
    assert out["error"].startswith("not_connected")
    assert "connect()" in out["error"]


def test_http_401_points_at_reconnect():
    gm, _ = load([("/labels",
                   {"status": 401, "headers": {}, "body": "{}", "url": ""})])
    out = gm.list_labels()
    assert out["ok"] is False and out["status"] == 401
    assert "googleAuth.connect()" in out["error"]


def test_429_backs_off_then_succeeds():
    gm, fake = load([("/labels", [
        {"status": 429, "headers": {"retry-after": "1"}, "body": "{}", "url": ""},
        ok_json({"labels": []}),
    ])])
    out = gm.list_labels()
    assert out == {"ok": True, "labels": []}
    assert fake.slept == [1]


def google_403(reason, message="", www_auth=""):
    """A Gmail 403 body in Google's shape: errors[].reason + details."""
    body = {"error": {"code": 403, "message": message, "status": "PERMISSION_DENIED",
                      "errors": [{"message": message, "domain": "usageLimits",
                                  "reason": reason}]}}
    headers = {"www-authenticate": www_auth} if www_auth else {}
    return {"status": 403, "headers": headers, "body": json.dumps(body), "url": ""}


# the body run_73abfdd86f6d46f9 got from Gmail (trimmed): a throttle,
# not a missing scope
RATE_403 = google_403(
    "rateLimitExceeded",
    "Quota exceeded for quota metric 'Total Query Cost' and limit "
    "'Units per minute per user' of service 'gmail.googleapis.com'")


def test_403_rate_limit_backs_off_then_succeeds():
    gm, fake = load([("/labels", [RATE_403, RATE_403, ok_json({"labels": []})])])
    out = gm.list_labels()
    assert out == {"ok": True, "labels": []}
    assert fake.slept == [5, 10]


def test_403_rate_limit_exhausted_says_throttle_not_scope():
    gm, fake = load([("/labels", [RATE_403])])
    out = gm.list_labels()
    assert out["ok"] is False and out["status"] == 403
    assert out["rate_limited"] is True
    assert "rate limit" in out["error"] and "scope" not in out["error"]
    assert fake.slept == [5, 10, 20]


def test_403_daily_quota_no_retry():
    gm, fake = load([("/labels", google_403("dailyLimitExceeded", "Daily Limit Exceeded"))])
    out = gm.list_labels()
    assert out["rate_limited"] is True and "Daily Limit Exceeded" in out["error"]
    assert "scope" not in out["error"] and fake.slept == []


def test_403_missing_scope_keeps_connect_help():
    gm, fake = load([("/labels", google_403(
        "insufficientPermissions", "Request had insufficient authentication scopes."))])
    out = gm.list_labels()
    assert "gmail.readonly" in out["error"] and "googleAuth.connect()" in out["error"]
    assert fake.slept == []

    gm, _ = load([("/labels", google_403(
        "forbidden", "x", www_auth='Bearer error="insufficient_scope"'))])
    assert "gmail.readonly" in gm.list_labels()["error"]


def test_403_unknown_reason_passes_google_message():
    gm, fake = load([("/labels", google_403("domainPolicy", "Disabled by the admin"))])
    out = gm.list_labels()
    assert out["error"] == "Gmail error (HTTP 403 domainPolicy): Disabled by the admin"
    assert fake.slept == []


# ---- listing + search -------------------------------------------------------

def test_list_messages_query_assembly():
    gm, fake = load([("/messages", ok_json({
        "messages": [{"id": "m1", "threadId": "t1"}],
        "resultSizeEstimate": 1}))])
    out = gm.list_messages(q="from:boss is:unread",
                           label_ids=["INBOX", "UNREAD"])
    assert out == {"ok": True, "messages": [{"id": "m1", "threadId": "t1"}],
                   "nextPageToken": None, "resultSizeEstimate": 1}
    url = fake.requests[0]["url"]
    assert "q=from%3Aboss%20is%3Aunread" in url
    assert "labelIds=INBOX&labelIds=UNREAD" in url  # repeated, not JSON-packed
    assert "maxResults=20" in url  # default page size


def test_search_requires_query():
    gm, fake = load([])
    assert gm.search("")["ok"] is False
    assert fake.requests == []


# ---- message decoding (the reason this connector exists) --------------------

def test_get_message_trims_and_decodes():
    gm, fake = load([("/messages/m1", ok_json(MESSAGE))])
    out = gm.get_message("m1")
    assert out == {"ok": True, "message": TRIMMED}
    assert "format=full" in fake.requests[0]["url"]


def test_get_message_html_only_falls_back_to_stripped_text():
    msg = json.loads(json.dumps(MESSAGE))
    msg["payload"]["parts"] = [
        {"mimeType": "text/html",
         "body": {"data": b64url("<p>only &amp; html</p>")}}]
    gm, _ = load([("/messages/m1", ok_json(msg))])
    out = gm.get_message("m1")
    assert out["message"]["body"] == "only & html"


def test_get_message_requires_id():
    gm, fake = load([])
    assert gm.get_message("")["ok"] is False
    assert fake.requests == []


def test_get_thread_orders_trimmed_messages():
    second = json.loads(json.dumps(MESSAGE))
    second["id"] = "m2"
    gm, _ = load([("/threads/t1", ok_json(
        {"id": "t1", "messages": [MESSAGE, second]}))])
    out = gm.get_thread("t1")
    assert out["ok"] is True and out["id"] == "t1"
    assert [m["id"] for m in out["messages"]] == ["m1", "m2"]
    assert out["messages"][0] == TRIMMED


# ---- drafts (ADR-011 §12): create, never send --------------------------------

import email  # noqa: E402
import email.policy  # noqa: E402

DRAFTS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
DRAFT = {"id": "r1", "message": {"id": "m9", "threadId": "t9",
                                 "labelIds": ["DRAFT"], "historyId": "h1"}}


class FakeGmailRW:
    """Records every http effect; routes by (verb, url substring)."""

    def __init__(self, routes):
        self.routes = list(routes)
        self.requests = []

    def __call__(self, name, payload):
        assert name in ("http.get", "http.post"), f"unexpected effect {name}"
        assert payload["credential"] == CRED
        self.requests.append((name, payload))
        for verb, pattern, resp in self.routes:
            if verb == name and pattern in payload["url"]:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"no route for {name} {payload['url']}")


def load_rw(routes):
    fake = FakeGmailRW(routes)
    gm = connector_kernel(effect=fake).use("gmail@v1")
    return gm, fake


def sent_message(fake):
    """The one POST's draft message, and its `raw` parsed as mail."""
    posts = [p for name, p in fake.requests if name == "http.post"]
    assert len(posts) == 1
    assert posts[0]["url"] == DRAFTS_URL  # the one write the host admits
    message = posts[0]["json"]["message"]
    raw = base64.urlsafe_b64decode(message["raw"])
    return message, email.message_from_bytes(raw, policy=email.policy.default), raw


def test_create_draft_posts_one_message_and_trims_the_reply():
    gm, fake = load_rw([("http.post", "/drafts", ok_json(DRAFT))])
    out = gm.create_draft("boss@example.com", "Lunch on Friday?",
                          "Hi,\n\nFriday at 12?\n")
    assert out == {"ok": True, "id": "r1", "message": {
        "id": "m9", "threadId": "t9", "labelIds": ["DRAFT"]}}
    message, mail, raw = sent_message(fake)
    assert set(message) == {"raw"}
    assert mail["To"] == "boss@example.com"
    assert mail["Subject"] == "Lunch on Friday?"
    assert mail.get_content() == "Hi,\n\nFriday at 12?\n"
    assert mail["Cc"] is None and mail["Bcc"] is None
    assert b"\r\n\r\n" in raw and b"\n\n" not in raw.replace(b"\r\n", b"")


def test_create_draft_encodes_names_subject_and_body():
    gm, fake = load_rw([("http.post", "/drafts", ok_json(DRAFT))])
    body = "Привет — 你好 ✓\n" * 40
    out = gm.create_draft(["Жанна <zh@example.com>", "b@example.com"],
                          "Встреча — пятница", body,
                          cc="c@example.com", bcc=["d@example.com"])
    assert out["ok"] is True
    _, mail, raw = sent_message(fake)
    assert raw.isascii()
    assert [a.addr_spec for a in mail["To"].addresses] == ["zh@example.com", "b@example.com"]
    assert mail["To"].addresses[0].display_name == "Жанна"
    assert mail["Subject"] == "Встреча — пятница"
    assert mail["Cc"] == "c@example.com" and mail["Bcc"] == "d@example.com"
    assert mail.get_content() == body


def test_create_draft_refuses_bad_input_before_any_request():
    gm, fake = load_rw([])
    cases = [
        (dict(to="a@example.com", subject="x\r\nBcc: evil@example.com"), "Subject"),
        (dict(to="a@example.com\nBcc: evil@example.com", subject="x"), "to"),
        (dict(to="a@example.com", subject="x",
              cc=["ok@example.com", "c@example.com\r\nX: y"]), "cc"),
        (dict(to="not an address", subject="x"), "not an email address"),
        (dict(to=None, subject="x"), "to is required"),
        (dict(to=[], subject="x"), "to is required"),
        (dict(to="a@example.com", subject="x", body=None), "body must be text"),
        (dict(to="a@example.com", subject="x", reply_to=""), "reply_to"),
    ]
    for kwargs, needle in cases:
        out = gm.create_draft(**kwargs)
        assert out["ok"] is False and needle in out["error"], (kwargs, out)
    assert fake.requests == []


def test_create_draft_as_a_reply_joins_the_thread():
    original = {"id": "m1", "threadId": "t1", "payload": {"headers": [
        {"name": "Message-ID", "value": "<m1@mail.example.com>"},
        # a hostile header value: only the ids survive
        {"name": "References",
         "value": "<a@x.example> <b@x.example>\r\nBcc: evil@example.com"},
        {"name": "Subject", "value": "quick question"}]}}
    gm, fake = load_rw([("http.get", "/messages/m1", ok_json(original)),
                        ("http.post", "/drafts", ok_json(DRAFT))])
    out = gm.create_draft("boss@example.com", body="Yes.", reply_to="m1")
    assert out["ok"] is True
    get = fake.requests[0][1]["url"]
    assert "format=metadata" in get and "metadataHeaders=Message-ID" in get
    message, mail, raw = sent_message(fake)
    assert message["threadId"] == "t1"
    assert mail["Subject"] == "Re: quick question"
    assert mail["In-Reply-To"] == "<m1@mail.example.com>"
    assert mail["References"].split() == [
        "<a@x.example>", "<b@x.example>", "<m1@mail.example.com>"]
    assert mail["Bcc"] is None and b"evil" not in raw

    # an explicit subject wins; an unreadable original stops the draft
    gm, fake = load_rw([("http.get", "/messages/m1", ok_json(original)),
                        ("http.post", "/drafts", ok_json(DRAFT))])
    gm.create_draft("boss@example.com", "Re: other", "Yes.", reply_to="m1")
    assert sent_message(fake)[1]["Subject"] == "Re: other"
    gm, fake = load_rw([("http.get", "/messages/gone",
                         {"status": 404, "headers": {}, "body": "{}", "url": ""})])
    out = gm.create_draft("boss@example.com", "x", "y", reply_to="gone")
    assert out["ok"] is False and out["status"] == 404
    assert [name for name, _ in fake.requests] == ["http.get"]


def test_create_draft_without_the_grant_says_how_to_get_it():
    grant_required = type("grant_required", (Exception,), {})(
        'the "drafts" grant of google is not enabled')
    gm, _ = load_rw([("http.post", "/drafts", grant_required)])
    out = gm.create_draft("boss@example.com", "x", "y")
    assert out["ok"] is False
    assert out["error"].startswith("grant_required")
    assert 'googleAuth.connect(grant="drafts")' in out["error"]

    refused = type("credential_request_refused", (Exception,), {})(
        "credential ref admits no POST request")
    gm, _ = load_rw([("http.post", "/drafts", refused)])
    out = gm.create_draft("boss@example.com", "x", "y")
    assert "cannot send mail" in out["error"]

    gm, _ = load_rw([("http.post", "/drafts",
                      {"status": 403, "headers": {}, "body": "{}", "url": ""})])
    out = gm.create_draft("boss@example.com", "x", "y")
    assert out["status"] == 403 and 'connect(grant="drafts")' in out["error"]


# ---- several accounts (ADR-011 §11.5) ----------------------------------------

from connectorenv import AccountFake, for_account  # noqa: E402


def test_every_gmail_request_names_the_account_of_the_call():
    def reply(payload):
        if "/messages/m1" in payload["url"]:
            return ok_json(MESSAGE)
        if "/drafts" in payload["url"]:
            return ok_json(DRAFT)
        return ok_json({"labels": [], "messages": []})

    fake = AccountFake(reply)
    gm = connector_kernel(effect=fake).use("gmail@v1")
    work = for_account("work@example.com")
    out = gm.list_labels(account="Work@Example.com")
    assert out == {"ok": True, "labels": [], "account": "work@example.com"}
    # search calls list_messages: the same account
    assert gm.search("is:unread", account="work@example.com")["account"] == "work@example.com"
    # a reply draft reads the original and writes the draft in one account
    gm.create_draft("boss@example.com", body="Yes.", reply_to="m1",
                    account="work@example.com")
    assert [name for name, _ in fake.requests] == [
        "http.get", "http.get", "http.get", "http.post"]
    assert fake.credentials() == [work] * 4
    # by position, and then nothing of it is left for the next call
    assert gm.get_message("m1", "work@example.com")["account"] == "work@example.com"
    out = gm.list_labels()
    assert "account" not in out
    assert fake.credentials()[-2:] == [work, CRED]
    assert gm.list_labels(account="not an address")["ok"] is False
