"""Google Calendar connector — read events; tentative events, no guests.

The calendar list, events in a time window (recurrences expanded,
ordered by start), one event in full, an upcoming view. Incremental
sync: sync_token in, nextSyncToken out — a sync call sends ONLY token
+ paging. Writes: create_tentative_event puts an event with status
"tentative" and no guests on a calendar the user owns, for the user to
review; update_/delete_tentative_event touch only events bao made. Bao
cannot invite people. Writes need googleAuth's "drafts" grant (ask the
user, then googleAuth.connect(grant="drafts")). Every method takes
account="a@b.c" (googleAuth.accounts()); none = the default account."""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# Tokens never enter guest code: every request names the managed
# `credential: {ref: "connector.oauth.google", ...}` (from
# googleAuth@v1) and the broker refreshes/injects host-side at
# request time (anybao ADR-011 §6). Trim, don't rename (C1): kept
# fields carry Google Calendar's own names (summary, start/end,
# responseStatus, htmlLink, nextPageToken, nextSyncToken); the one
# derived key is conferenceLink — hangoutLink when set, else the
# first video entryPoint in conferenceData (upstream has no single
# scalar for "the meeting link").

import datetime
import re

_auth = use("googleAuth@v1")  # noqa: F821 - guest global
_CRED = _auth._CRED

_BASE = "https://www.googleapis.com/calendar/v3"
_DEFAULT_MAX = 50
_HARD_MAX = 250  # recurrence expansion can fan out fast
_MAX_RETRIES = 3
_TIMEOUT_S = 60

# The host changes or deletes an event only when its id starts with this
# (ADR-011 §12.1): the mark of an event bao created. Google takes a
# client id of a-v and 0-9, 5 to 1024 characters.
_OWN_PREFIX = "baodraft"

# the host's typed failures of the managed ref (ADR-011 §5/§6, ADR-036
# §2): googleAuth turns each into what to do next
_AUTH_PREFIXES = ("not_connected", "oauth_reconsent_required",
                  "not_configured", "consent_timeout", "grant_required",
                  "credential_request_refused", "account_required")


def _clamp(n):
    if not isinstance(n, (int, float)) or n <= 0:
        return _DEFAULT_MAX
    return min(int(n), _HARD_MAX)


def _quote(s):
    """Percent-encode for a URL query value (no urllib in the kernel)."""
    safe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"
    return "".join(c if c in safe else "".join(f"%{b:02X}" for b in c.encode()) for c in str(s))


def _qs(params):
    """?k=v&k=v query string; list values repeat the key;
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


def _get(path, verb="get", json=None):
    """One authed request (a GET unless `verb` says otherwise) with
    bounded 429 backoff → {ok, body} | {ok: False, error, status?}.
    body is None for an empty reply (a DELETE)."""
    kw = {"timeout": _TIMEOUT_S, "credential": _auth.cred()}
    if json is not None:
        kw["json"] = json
    for attempt in range(_MAX_RETRIES + 1):
        try:
            resp = getattr(http, verb)(_BASE + path, **kw)  # noqa: F821 - guest global
        except EffectError as e:  # noqa: F821 - guest global
            msg = str(e)
            if msg.startswith(_AUTH_PREFIXES):
                return {"ok": False, "error": _auth._friendly(msg)}
            return {"ok": False, "error": f"request failed: {msg}"}
        if resp.status == 429 and attempt < _MAX_RETRIES:
            try:
                wait = int(resp.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0
            effect("sleep", {"seconds": min(max(wait, 2 ** attempt), 60)})  # noqa: F821 - guest global
            continue
        if resp.status >= 300:
            if resp.status == 401:
                return {"ok": False, "status": 401,
                        "error": "Calendar rejected the token (HTTP 401) — run "
                                 "googleAuth.connect() in a user-facing turn to reauthorize."}
            if resp.status == 403 and verb != "get":
                return {"ok": False, "status": 403,
                        "error": "Calendar denied the write (HTTP 403) — bao writes only "
                                 "to a calendar the user owns, and only with the drafts "
                                 "grant: ask the user, then run "
                                 'googleAuth.connect(grant="drafts") again.'}
            if resp.status == 403:
                return {"ok": False, "status": 403,
                        "error": "Calendar denied access (HTTP 403) — the grant is likely "
                                 "missing the calendar.readonly scope; re-run "
                                 "googleAuth.connect() to extend consent."}
            try:
                api_msg = (resp.json().get("error") or {}).get("message") or f"HTTP {resp.status}"
            except (ValueError, AttributeError):
                api_msg = f"HTTP {resp.status}"
            return {"ok": False, "status": resp.status, "error": f"Calendar error: {api_msg}"}
        if resp.status == 204 or not (resp.text or "").strip():
            return {"ok": True, "body": None}
        try:
            return {"ok": True, "body": resp.json()}
        except ValueError:
            return {"ok": False, "error": "Calendar returned a non-JSON body"}
    return {"ok": False, "error": f"Calendar rate limit — gave up after {_MAX_RETRIES} retries."}


def _trim_attendee(a):
    """email + responseStatus (+ displayName/organizer/self/optional
    only when set); the rest of Google's attendee object drops."""
    if not a:
        return None
    out = {"email": a.get("email") or "", "responseStatus": a.get("responseStatus") or ""}
    if a.get("displayName"):
        out["displayName"] = a["displayName"]
    if a.get("organizer"):
        out["organizer"] = True
    if a.get("self"):
        out["self"] = True
    if a.get("optional"):
        out["optional"] = True
    return out


def _conference_link(ev):
    """Best conferencing link: hangoutLink, else the first video
    entryPoint uri in conferenceData."""
    if ev.get("hangoutLink"):
        return ev["hangoutLink"]
    for ep in (ev.get("conferenceData") or {}).get("entryPoints") or []:
        if ep and ep.get("entryPointType") == "video" and ep.get("uri"):
            return ep["uri"]
    return ""


def _trim_event(ev):
    """Raw Google event → the trimmed shape (field names verbatim, C1;
    conferenceLink is the one derived key)."""
    if not ev:
        return None
    attendees = [t for t in (_trim_attendee(a) for a in ev.get("attendees") or []) if t]
    out = {"id": ev.get("id"), "summary": ev.get("summary") or "",
           "status": ev.get("status") or "",
           "start": ev.get("start") or None, "end": ev.get("end") or None,
           "attendees": attendees,
           "location": ev.get("location") or "",
           "description": ev.get("description") or "",
           "organizer": ev.get("organizer") or None,
           "conferenceLink": _conference_link(ev),
           "htmlLink": ev.get("htmlLink") or "",
           "updated": ev.get("updated") or ""}
    if ev.get("recurringEventId"):
        out["recurringEventId"] = ev["recurringEventId"]
    return out


def _trim_events(items):
    return [t for t in (_trim_event(ev) for ev in items or []) if t]


@span("googleCalendar.list_calendars", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def list_calendars(max_results=None, min_access_role=None, page_token=None, account=None):
    """The user's calendar list → {ok, calendars, nextPageToken}.

    calendars are {id, summary, primary, selected, hidden, accessRole, timeZone};
    selected and hidden default to False when omitted by Google.
    All returned calendars are kept; callers choose whether to filter.
    min_access_role filters (e.g. "writer"). Also the cheapest
    connectivity check. Pages cap at 250.
    account: the address of a connected Google account; None = the default one."""
    r = _get("/users/me/calendarList" + _qs({"maxResults": _clamp(max_results),
                                             "minAccessRole": min_access_role,
                                             "pageToken": page_token}))
    if not r["ok"]:
        return r
    b = r["body"] or {}
    calendars = [{"id": c.get("id"), "summary": c.get("summary") or "",
                  "primary": bool(c.get("primary")),
                  "selected": bool(c.get("selected")),
                  "hidden": bool(c.get("hidden")),
                  "accessRole": c.get("accessRole") or "",
                  "timeZone": c.get("timeZone") or ""}
                 for c in b.get("items") or []]
    return {"ok": True, "calendars": calendars, "nextPageToken": b.get("nextPageToken")}


@span("googleCalendar.list_events", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def list_events(calendar_id=None, time_min=None, time_max=None, q=None,
                max_results=None, page_token=None, sync_token=None, account=None):
    """Events in a time window → {ok, calendarId, events, nextPageToken, nextSyncToken, timeZone}.

    calendar_id defaults to "primary"; time_min/time_max are RFC3339.
    Recurrences expand (singleEvents, orderBy=startTime) UNLESS
    sync_token is given — Google rejects mixing syncToken with
    timeMin/timeMax/orderBy/q, so a sync call sends only the token +
    paging. events carry the trimmed shape of get_event; the derived
    key conferenceLink is hangoutLink or the first video entryPoint.
    Pages cap at 250 (default 50).
    account: the address of a connected Google account; None = the default one."""
    calendar_id = calendar_id or "primary"
    if sync_token:
        params = {"syncToken": sync_token, "pageToken": page_token,
                  "maxResults": _clamp(max_results)}
    else:
        params = {"singleEvents": "true", "orderBy": "startTime",
                  "timeMin": time_min, "timeMax": time_max, "q": q,
                  "maxResults": _clamp(max_results), "pageToken": page_token}
    r = _get(f"/calendars/{_quote(calendar_id)}/events" + _qs(params))
    if not r["ok"]:
        return r
    b = r["body"] or {}
    return {"ok": True, "calendarId": calendar_id,
            "events": _trim_events(b.get("items")),
            "nextPageToken": b.get("nextPageToken"),
            "nextSyncToken": b.get("nextSyncToken"),
            "timeZone": b.get("timeZone") or ""}


@span("googleCalendar.get_event", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def get_event(event_id, calendar_id=None, account=None):
    """One event in full → {ok, event}.

    event is {id, summary, status, start, end, attendees, location,
    description, organizer, conferenceLink, htmlLink, updated,
    recurringEventId?} — names verbatim from Google (C1) except the
    derived conferenceLink (hangoutLink, else the first video
    entryPoint uri). calendar_id defaults to "primary".
    account: the address of a connected Google account; None = the default one."""
    if not event_id or not isinstance(event_id, str):
        return {"ok": False, "error": "event_id is required"}
    calendar_id = calendar_id or "primary"
    r = _get(f"/calendars/{_quote(calendar_id)}/events/{_quote(event_id)}")
    if not r["ok"]:
        return r
    return {"ok": True, "event": _trim_event(r["body"])}


@span("googleCalendar.upcoming", kind="getter")  # noqa: F821 - guest global
@_auth._for_account
def upcoming(max_results=None, calendar_id=None, page_token=None, account=None):
    """Events from now forward on the primary calendar → {ok, calendarId, events, nextPageToken, …}.

    Convenience over list_events(timeMin=now); same return shape.
    calendar_id overrides "primary".
    account: the address of a connected Google account; None = the default one."""
    time_min = datetime.datetime.fromtimestamp(
        now(), datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: F821 - guest global
    return list_events(calendar_id=calendar_id or "primary", time_min=time_min,
                       max_results=max_results, page_token=page_token)


def _when(value, field):
    """A start or an end as Google takes it. A dict passes as it is
    ({dateTime, timeZone} or {date}); "2026-12-11" is an all-day date;
    any other string is an RFC3339 dateTime. Raises ValueError."""
    if isinstance(value, dict) and (value.get("dateTime") or value.get("date")):
        return {k: value[k] for k in ("dateTime", "date", "timeZone") if value.get(k)}
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return {"date": value}
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T[0-9:.]+(Z|[+-]\d{2}:\d{2})",
                                               value):
        return {"dateTime": value}
    raise ValueError(
        f'{field} must be an RFC3339 time with an offset ("2026-12-11T12:00:00+01:00"), '
        f'a date ("2026-12-11"), or Google\'s {{dateTime, timeZone}} / {{date}}')


def _events_path(calendar_id):
    """(calendar id, the path of its events) for a write. The host
    matches the path segment by segment and admits no percent-escape in
    a write (ADR-036 §3), so the id goes in as it is or not at all.
    Raises ValueError."""
    calendar_id = calendar_id or "primary"
    if not isinstance(calendar_id, str) or not re.fullmatch(r"[A-Za-z0-9._@-]+", calendar_id):
        raise ValueError(f"calendar_id {calendar_id!r} is not a calendar bao can write to")
    return calendar_id, f"/calendars/{calendar_id}/events"


def _own_event_path(calendar_id, event_id):
    """(calendar id, the path of one event bao created). Raises
    ValueError for any other event id."""
    calendar_id, path = _events_path(calendar_id)
    if not isinstance(event_id, str) or not re.fullmatch(_OWN_PREFIX + "[a-v0-9]+", event_id):
        raise ValueError(
            f"event_id {event_id!r} is not an event bao created (their ids start with "
            f"{_OWN_PREFIX!r}): bao changes and deletes only its own tentative events")
    return calendar_id, f"{path}/{event_id}"


def _event_fields(summary, start, end, description, location):
    """The fields a caller gave, as Google names them. Never attendees."""
    out = {}
    if summary is not None:
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("summary must be text")
        out["summary"] = summary
    if start is not None:
        out["start"] = _when(start, "start")
    if end is not None:
        out["end"] = _when(end, "end")
    for key, value in (("description", description), ("location", location)):
        if value is not None:
            if not isinstance(value, str):
                raise ValueError(f"{key} must be text")
            out[key] = value
    return out


@span("googleCalendar.create_tentative_event", kind="mutator")  # noqa: F821 - guest global
@_auth._for_account
def create_tentative_event(summary, start, end, description=None, location=None,
                           calendar_id=None, account=None):
    """Put a tentative event with no guests on the user's calendar → {ok, calendarId, event}.

    For the user to review: status is "tentative", nobody is invited —
    bao cannot invite people; the user adds guests and confirms in
    Google Calendar (event.htmlLink opens it). The status is inherited
    from the iCalendar standard (RFC 5545 STATUS) and the Google
    Calendar UI does not show it: there the event looks like any other
    event. Needs the "drafts" grant: on grant_required ask the user,
    then googleAuth.connect(grant="drafts"). start/end: RFC3339 with an
    offset ("2026-12-11T12:00:00+01:00"), a date ("2026-12-11", all
    day; end is the day after), or Google's {dateTime, timeZone}.
    calendar_id defaults to "primary" and must be a calendar the user
    owns. event has the shape of get_event; keep event.id to change or
    delete it later.
    account: the address of a connected Google account; None = the default one."""
    try:
        calendar_id, path = _events_path(calendar_id)
        body = _event_fields(summary, start, end, description, location)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if not all(k in body for k in ("summary", "start", "end")):
        return {"ok": False, "error": "summary, start and end are required"}
    body["id"] = _OWN_PREFIX + uuid4().replace("-", "")  # noqa: F821 - guest global
    body["status"] = "tentative"
    r = _get(path, verb="post", json=body)
    if not r["ok"]:
        return r
    return {"ok": True, "calendarId": calendar_id, "event": _trim_event(r["body"])}


@span("googleCalendar.update_tentative_event", kind="mutator")  # noqa: F821 - guest global
@_auth._for_account
def update_tentative_event(event_id, summary=None, start=None, end=None,
                           description=None, location=None, calendar_id=None, account=None):
    """Change a tentative event bao created → {ok, calendarId, event}.

    Only an event from create_tentative_event (its id starts with
    "baodraft"); an event of the user or of somebody else cannot be
    changed. Pass only the fields to change; guests cannot be added.
    Same grant, same start/end forms as create_tentative_event.
    account: the address of a connected Google account; None = the default one."""
    try:
        calendar_id, path = _own_event_path(calendar_id, event_id)
        body = _event_fields(summary, start, end, description, location)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if not body:
        return {"ok": False, "error": "nothing to change: pass summary, start, end, "
                                      "description or location"}
    r = _get(path, verb="patch", json=body)
    if not r["ok"]:
        return r
    return {"ok": True, "calendarId": calendar_id, "event": _trim_event(r["body"])}


@span("googleCalendar.delete_tentative_event", kind="mutator")  # noqa: F821 - guest global
@_auth._for_account
def delete_tentative_event(event_id, calendar_id=None, account=None):
    """Delete a tentative event bao created → {ok, calendarId, id}.

    Only an event from create_tentative_event (its id starts with
    "baodraft"). Same grant as create_tentative_event.
    account: the address of a connected Google account; None = the default one."""
    try:
        calendar_id, path = _own_event_path(calendar_id, event_id)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    r = _get(path, verb="delete")
    if not r["ok"]:
        return r
    return {"ok": True, "calendarId": calendar_id, "id": event_id}


def main(args):
    args = args if isinstance(args, dict) else {}
    return upcoming(max_results=args.get("max_results"),
                    calendar_id=args.get("calendar_id"),
                    page_token=args.get("page_token"))
