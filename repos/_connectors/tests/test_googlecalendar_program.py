"""programs/googleCalendar@v1 through the REAL guest kernel
(connectorenv wires anybao's tests/kernelenv.py at this repo's
programs/). Fixtures are inline dicts modeled on Calendar REST v3
replies. Pinned here: the trimmed event shape (upstream names
verbatim, C1; conferenceLink is the one derived key), managed-ref
credential plumbing on every request, the typed not-connected
EffectError mapping to googleAuth._friendly's connect() guidance, the
syncToken-vs-window param exclusivity (a sync call must NOT send
timeMin/timeMax/orderBy/q — Google rejects the mix), and upcoming()'s
timeMin coming from the recorded time.now effect.
"""

import datetime
import json

from connectorenv import connector_kernel

CRED = {"ref": "connector.oauth.google", "header": "Authorization",
        "prefix": "Bearer "}
EPOCH = 1785456000.0  # 2026-07-31T00:00:00Z
STAMP = datetime.datetime.fromtimestamp(
    EPOCH, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

# The host's typed failure contract (ADR-011): EffectError arrives as
# "type: message" — kernelenv builds it from the raised exception's
# CLASS NAME + str, so an exception class literally named
# not_connected yields the prefix the connector matches on.
NotConnected = type("not_connected", (Exception,), {})


def ok(payload, status=200, headers=None):
    return {"status": status, "headers": headers or {},
            "body": json.dumps(payload), "url": ""}


RAW_EVENT = {
    "kind": "calendar#event", "etag": '"3391"',
    "id": "ev_abc123", "status": "confirmed",
    "htmlLink": "https://www.google.com/calendar/event?eid=abc",
    "created": "2026-07-01T08:00:00.000Z",
    "updated": "2026-07-30T09:15:00.000Z",
    "summary": "Sync weekly", "description": "agenda in doc",
    "location": "Berlin HQ",
    "creator": {"email": "boss@anyorg.io"},
    "organizer": {"email": "boss@anyorg.io", "displayName": "Boss"},
    "start": {"dateTime": "2026-07-31T10:00:00+02:00",
              "timeZone": "Europe/Berlin"},
    "end": {"dateTime": "2026-07-31T11:00:00+02:00",
            "timeZone": "Europe/Berlin"},
    "recurringEventId": "ev_abc123_r",
    "iCalUID": "ev_abc123@google.com", "sequence": 2,
    "attendees": [
        {"email": "boss@anyorg.io", "displayName": "Boss",
         "organizer": True, "responseStatus": "accepted"},
        {"email": "me@anyorg.io", "self": True,
         "responseStatus": "needsAction", "comment": "maybe"}],
    "hangoutLink": "https://meet.google.com/xyz-abcd-efg",
    "conferenceData": {"entryPoints": [
        {"entryPointType": "video", "uri": "https://meet.google.com/xyz-abcd-efg"}]},
    "reminders": {"useDefault": True}, "eventType": "default",
}

TRIMMED_EVENT = {
    "id": "ev_abc123", "summary": "Sync weekly", "status": "confirmed",
    "start": {"dateTime": "2026-07-31T10:00:00+02:00",
              "timeZone": "Europe/Berlin"},
    "end": {"dateTime": "2026-07-31T11:00:00+02:00",
            "timeZone": "Europe/Berlin"},
    "attendees": [
        {"email": "boss@anyorg.io", "responseStatus": "accepted",
         "displayName": "Boss", "organizer": True},
        {"email": "me@anyorg.io", "responseStatus": "needsAction",
         "self": True}],
    "location": "Berlin HQ", "description": "agenda in doc",
    "organizer": {"email": "boss@anyorg.io", "displayName": "Boss"},
    "conferenceLink": "https://meet.google.com/xyz-abcd-efg",
    "htmlLink": "https://www.google.com/calendar/event?eid=abc",
    "updated": "2026-07-30T09:15:00.000Z",
    "recurringEventId": "ev_abc123_r",
}


class FakeGoogle:
    """Serves http.get + sleep + time.now from ordered (url-substring
    → response) routes — first match wins. Asserts the managed
    credential ref on every http request; an Exception value is
    raised host-side → guest EffectError.
    """

    def __init__(self, routes, epoch=EPOCH):
        self.routes = list(routes)
        self.requests = []
        self.slept = []
        self.epoch = epoch

    def __call__(self, name, payload):
        if name == "time.now":
            return {"epoch": self.epoch}
        if name == "sleep":
            self.slept.append(payload["seconds"])
            return {"slept": payload["seconds"]}
        assert name == "http.get", f"unexpected effect {name}"
        # tokens never cross the boundary — only the managed ref does
        assert payload["credential"] == CRED
        self.requests.append(payload)
        url = payload["url"]
        for pattern, resp in self.routes:
            if pattern in url:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"no route for {url}")


def load(routes):
    fake = FakeGoogle(routes)
    gc = connector_kernel(effect=fake).use("googleCalendar@v1")
    return gc, fake


# ---- auth + request plumbing ------------------------------------------------

def test_list_calendars_trim_and_credential_plumbing():
    gc, fake = load([("/users/me/calendarList", ok({
        "kind": "calendar#calendarList",
        "items": [
            {"kind": "calendar#calendarListEntry", "id": "me@anyorg.io",
             "summary": "me@anyorg.io", "primary": True,
             "accessRole": "owner", "timeZone": "Europe/Berlin",
             "colorId": "14", "selected": True,
             "defaultReminders": [{"method": "popup", "minutes": 10}]},
            {"id": "team@group.calendar.google.com", "summary": "Team",
             "accessRole": "reader", "timeZone": "UTC"}],
        "nextPageToken": "cal-page-2"}))])
    out = gc.list_calendars()
    assert out == {"ok": True, "calendars": [
        {"id": "me@anyorg.io", "summary": "me@anyorg.io", "primary": True,
         "selected": True, "hidden": False,
         "accessRole": "owner", "timeZone": "Europe/Berlin"},
        {"id": "team@group.calendar.google.com", "summary": "Team",
         "selected": False, "hidden": False,
         "primary": False, "accessRole": "reader", "timeZone": "UTC"}],
        "nextPageToken": "cal-page-2"}
    url = fake.requests[0]["url"]
    assert url.startswith(
        "https://www.googleapis.com/calendar/v3/users/me/calendarList")
    assert "maxResults=50" in url  # default page clamp
    assert fake.requests[0]["credential"] == CRED


def _google_403(reason, message):
    body = {"error": {"code": 403, "message": message, "status": "PERMISSION_DENIED",
                      "errors": [{"message": message, "reason": reason}]}}
    return {"status": 403, "headers": {}, "body": json.dumps(body), "url": ""}


def test_403_rate_limit_retries_and_says_throttle():
    gc, fake = load([("/users/me/calendarList",
                      _google_403("rateLimitExceeded", "Rate Limit Exceeded"))])
    out = gc.list_calendars()
    assert out["ok"] is False and out["rate_limited"] is True
    assert "Calendar rate limit" in out["error"] and "scope" not in out["error"]
    assert fake.slept == [5, 10, 20]


def test_403_missing_scope_keeps_connect_help():
    gc, fake = load([("/users/me/calendarList", _google_403(
        "insufficientPermissions", "Request had insufficient authentication scopes."))])
    out = gc.list_calendars()
    assert "calendar.readonly" in out["error"] and fake.slept == []


def test_list_calendars_preserves_selection_and_hidden_without_filtering():
    entries = [
        {"id": "selected", "selected": True, "hidden": False},
        {"id": "disabled", "selected": False, "hidden": False},
        {"id": "hidden", "selected": True, "hidden": True},
        {"id": "omitted"},
    ]
    gc, _ = load([("/users/me/calendarList", ok({"items": entries}))])

    out = gc.list_calendars()

    assert out["ok"] is True
    assert [(c["id"], c.get("selected"), c.get("hidden"))
            for c in out["calendars"]] == [
        ("selected", True, False),
        ("disabled", False, False),
        ("hidden", True, True),
        ("omitted", False, False),
    ]


def test_not_connected_surfaces_friendly_connect_message():
    gc, _ = load([("/users/me/calendarList", NotConnected(
        "google is not connected — run the provider's connect first"))])
    out = gc.list_calendars()
    assert out["ok"] is False
    assert out["error"].startswith("not_connected: google is not connected")
    assert "connect()" in out["error"]


# ---- events -----------------------------------------------------------------

def test_list_events_trims_c1():
    gc, fake = load([("/calendars/primary/events", ok({
        "kind": "calendar#events", "summary": "me@anyorg.io",
        "timeZone": "Europe/Berlin", "accessRole": "owner",
        "items": [RAW_EVENT], "nextPageToken": "ev-page-2",
        "nextSyncToken": "sync-tok-9"}))])
    out = gc.list_events(time_min="2026-07-01T00:00:00Z", q="sync")
    assert out["ok"] is True and out["calendarId"] == "primary"
    assert out["events"] == [TRIMMED_EVENT]  # exact keys, upstream names
    assert out["nextPageToken"] == "ev-page-2"
    assert out["nextSyncToken"] == "sync-tok-9"
    assert out["timeZone"] == "Europe/Berlin"
    url = fake.requests[0]["url"]
    assert "singleEvents=true" in url and "orderBy=startTime" in url
    assert "timeMin=2026-07-01T00%3A00%3A00Z" in url and "q=sync" in url


def test_sync_token_excludes_window_params():
    gc, fake = load([("/calendars/primary/events", ok({
        "items": [], "nextSyncToken": "sync-tok-10"}))])
    out = gc.list_events(sync_token="sync-tok-9",
                         time_min="2026-07-01T00:00:00Z", q="standup")
    assert out["ok"] is True and out["nextSyncToken"] == "sync-tok-10"
    url = fake.requests[0]["url"]
    assert "syncToken=sync-tok-9" in url
    # Google rejects mixing syncToken with the window params — none may cross
    assert "timeMin" not in url and "timeMax" not in url
    assert "orderBy" not in url and "q=" not in url
    assert "singleEvents" not in url


def test_get_event_conference_link_falls_back_to_entry_point():
    raw = {k: v for k, v in RAW_EVENT.items() if k != "hangoutLink"}
    gc, fake = load([("/calendars/team%40group.calendar.google.com/events/ev_abc123",
                      ok(raw))])
    out = gc.get_event("ev_abc123", calendar_id="team@group.calendar.google.com")
    assert out["ok"] is True
    # derived key: no hangoutLink → first video entryPoint uri
    assert out["event"]["conferenceLink"] == "https://meet.google.com/xyz-abcd-efg"
    assert out["event"]["id"] == "ev_abc123"
    assert fake.requests[0]["credential"] == CRED


def test_get_event_requires_event_id():
    gc, fake = load([])
    out = gc.get_event("")
    assert out["ok"] is False and "event_id is required" in out["error"]
    assert fake.requests == []  # nothing crossed the boundary


def test_upcoming_time_min_is_now_rfc3339():
    gc, fake = load([("/calendars/primary/events", ok({"items": []}))])
    out = gc.upcoming(max_results=5)
    assert out["ok"] is True and out["calendarId"] == "primary"
    url = fake.requests[0]["url"]
    assert "timeMin=" + STAMP.replace(":", "%3A") in url
    assert "maxResults=5" in url


# ---- tentative events (ADR-011 §12): no guests, only bao's own ---------------

EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
UUID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
OWN_ID = "baodraft" + UUID.replace("-", "")


class FakeCalendarRW:
    """Records every http effect as (verb, payload); answers each with
    `reply` (an Exception raises host-side). uuid4 is fixed.
    """

    def __init__(self, reply):
        self.reply = reply
        self.requests = []

    def __call__(self, name, payload):
        if name == "uuid4":
            return {"hex": UUID}
        assert name.startswith("http."), f"unexpected effect {name}"
        assert payload["credential"] == CRED
        self.requests.append((name, payload))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def load_rw(reply):
    fake = FakeCalendarRW(reply)
    gc = connector_kernel(effect=fake).use("googleCalendar@v1")
    return gc, fake


def made_event(**over):
    return {"id": OWN_ID, "status": "tentative", "summary": "Lunch",
            "htmlLink": "https://www.google.com/calendar/event?eid=own",
            "start": {"dateTime": "2026-12-11T12:00:00+01:00"},
            "end": {"dateTime": "2026-12-11T13:00:00+01:00"}, **over}


def test_create_tentative_event_sends_no_guests_and_its_own_id():
    gc, fake = load_rw(ok(made_event()))
    out = gc.create_tentative_event(
        "Lunch", "2026-12-11T12:00:00+01:00", "2026-12-11T13:00:00+01:00",
        description="at the corner", location="Cafe")
    assert out["ok"] is True and out["calendarId"] == "primary"
    assert out["event"]["id"] == OWN_ID and out["event"]["status"] == "tentative"
    assert out["event"]["htmlLink"].startswith("https://www.google.com/calendar/")
    ((verb, req),) = fake.requests
    # the exact request the host admits: this path, no query, no attendees
    assert verb == "http.post" and req["url"] == EVENTS_URL
    assert req["json"] == {
        "id": OWN_ID, "status": "tentative", "summary": "Lunch",
        "start": {"dateTime": "2026-12-11T12:00:00+01:00"},
        "end": {"dateTime": "2026-12-11T13:00:00+01:00"},
        "description": "at the corner", "location": "Cafe"}
    # Google's rule for a client id: a-v and 0-9, 5 to 1024 characters
    assert set(OWN_ID) <= set("abcdefghijklmnopqrstuv0123456789")


def test_create_tentative_event_takes_dates_dicts_and_an_owned_calendar():
    gc, fake = load_rw(ok(made_event()))
    out = gc.create_tentative_event(
        "Offsite", "2026-12-11", {"date": "2026-12-12", "timeZone": "Europe/Berlin", "x": 1},
        calendar_id="me@example.com")
    assert out["ok"] is True and out["calendarId"] == "me@example.com"
    (_, req), = fake.requests
    # the address goes into the path as it is: the host admits no escape
    assert req["url"] == ("https://www.googleapis.com/calendar/v3/calendars/"
                          "me@example.com/events")
    assert req["json"]["start"] == {"date": "2026-12-11"}
    assert req["json"]["end"] == {"date": "2026-12-12", "timeZone": "Europe/Berlin"}


def test_tentative_event_writes_refuse_bad_input_before_any_request():
    gc, fake = load_rw(ok(made_event()))
    t0, t1 = "2026-12-11T12:00:00+01:00", "2026-12-11T13:00:00+01:00"
    bad = [
        gc.create_tentative_event("", t0, t1),
        gc.create_tentative_event("Lunch", "tomorrow at noon", t1),
        gc.create_tentative_event("Lunch", "2026-12-11T12:00:00", t1),  # no offset
        gc.create_tentative_event("Lunch", t0, None),
        gc.create_tentative_event("Lunch", t0, t1, calendar_id="a/b"),
        gc.create_tentative_event("Lunch", t0, t1, calendar_id="en.usa#holiday@group.v"),
        gc.create_tentative_event("Lunch", t0, t1, description=["x"]),
        # not bao's: an id with no mark, a path inside an id, the mark alone
        gc.update_tentative_event("ev_abc123", summary="x"),
        gc.update_tentative_event(OWN_ID + "/move", summary="x"),
        gc.update_tentative_event("baodraft", summary="x"),
        gc.update_tentative_event(OWN_ID),  # nothing to change
        gc.delete_tentative_event("ev_abc123"),
        gc.delete_tentative_event(None),
    ]
    for out in bad:
        assert out["ok"] is False and out["error"], out
    assert "bao created" in bad[7]["error"]
    assert fake.requests == []


def test_update_and_delete_touch_only_the_event_bao_made():
    gc, fake = load_rw(ok(made_event(summary="Lunch (moved)")))
    out = gc.update_tentative_event(OWN_ID, summary="Lunch (moved)",
                                    start="2026-12-11T12:30:00+01:00")
    assert out["ok"] is True and out["event"]["summary"] == "Lunch (moved)"
    ((verb, req),) = fake.requests
    assert verb == "http.patch" and req["url"] == f"{EVENTS_URL}/{OWN_ID}"
    # only what the caller changed; never a status, an id or attendees
    assert req["json"] == {"summary": "Lunch (moved)",
                           "start": {"dateTime": "2026-12-11T12:30:00+01:00"}}

    gc, fake = load_rw({"status": 204, "headers": {}, "body": "", "url": ""})
    out = gc.delete_tentative_event(OWN_ID)
    assert out == {"ok": True, "calendarId": "primary", "id": OWN_ID}
    ((verb, req),) = fake.requests
    assert verb == "http.delete" and req["url"] == f"{EVENTS_URL}/{OWN_ID}"
    assert "json" not in req


def test_event_writes_without_the_grant_say_how_to_get_it():
    grant_required = type("grant_required", (Exception,), {})(
        'the "drafts" grant of google is not enabled')
    gc, _ = load_rw(grant_required)
    out = gc.create_tentative_event("Lunch", "2026-12-11", "2026-12-12")
    assert out["ok"] is False and out["error"].startswith("grant_required")
    assert 'googleAuth.connect(grant="drafts")' in out["error"]

    refused = type("credential_request_refused", (Exception,), {})(
        "credential ref admits no PATCH request")
    gc, _ = load_rw(refused)
    out = gc.update_tentative_event(OWN_ID, summary="x")
    assert "invite people" in out["error"]

    gc, _ = load_rw({"status": 403, "headers": {}, "body": "{}", "url": ""})
    out = gc.create_tentative_event("Lunch", "2026-12-11", "2026-12-12",
                                    calendar_id="team@group.calendar.google.com")
    assert out["status"] == 403 and "owns" in out["error"]


# ---- several accounts (ADR-011 §11.5) ----------------------------------------

from connectorenv import AccountFake, for_account  # noqa: E402


def test_every_calendar_request_names_the_account_of_the_call():
    fake = AccountFake(ok({"items": [RAW_EVENT], **made_event()}))
    gc = connector_kernel(effect=fake).use("googleCalendar@v1")
    work = for_account("work@example.com")
    # upcoming calls list_events: the same account
    out = gc.upcoming(account="Work@Example.com")
    assert out["ok"] is True and out["account"] == "work@example.com"
    gc.get_event("ev_abc123", account="work@example.com")
    out = gc.create_tentative_event("Lunch", "2026-12-11", "2026-12-12",
                                    account="work@example.com")
    assert out["account"] == "work@example.com"
    gc.delete_tentative_event(OWN_ID, account="work@example.com")
    assert [name for name, _ in fake.requests] == [
        "http.get", "http.get", "http.post", "http.delete"]
    assert fake.credentials() == [work] * 4
    # the account is not part of any request but its credential
    assert all("account" not in payload.get("json", {}) and "work" not in payload["url"]
               for _, payload in fake.requests)
    out = gc.list_calendars()
    assert "account" not in out and fake.credentials()[-1] == CRED
