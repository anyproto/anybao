"""programs/todoist@v1 through the REAL guest kernel. Replies are
modeled on the Todoist API v1 OpenAPI file read 2026-12-28, NOT recorded
off the live API: re-check the shapes on the first live run
(testing-flow.md). Pinned here: the credential plumbing, that the
profile endpoint (whose reply holds the token) is never called, id
parsing from pasted URLs, trimmed shapes (C1), cursors, backoff, and the
error contract.
"""

import json

import pytest
from connectorenv import connector_kernel

API = "https://api.todoist.com/api/v1"
TASK_ID = "6XR4GqQQCW6Gv9h4"
PROJECT_ID = "6XGgm6PHrGgMpCFX"


def reply(body, status=200, headers=None):
    return {"status": status, "headers": headers or {}, "body": json.dumps(body), "url": ""}


def error(status, tag, message="nope", headers=None, **extra):
    return reply({"error": message, "error_code": 1, "error_tag": tag, "http_code": status,
                  "error_extra": extra}, status, headers)


TASK = {
    "user_id": "1", "id": TASK_ID, "project_id": PROJECT_ID, "section_id": None,
    "parent_id": None, "added_by_uid": "1", "assigned_by_uid": None, "responsible_uid": None,
    "labels": ["home"], "deadline": {"date": "2027-01-10", "lang": "en"},
    "duration": {"amount": 30, "unit": "minute"}, "is_collapsed": False, "checked": False,
    "is_deleted": False, "added_at": "2026-12-01T10:00:00Z", "completed_at": None,
    "completed_by_uid": None, "updated_at": "2026-12-02T10:00:00Z",
    "due": {"date": "2026-12-29", "timezone": None, "string": "every day", "lang": "en",
            "is_recurring": True},
    "priority": 4, "child_order": 1, "order_key": "a", "content": "Buy milk",
    "description": "", "note_count": 0, "day_order": -1, "completed_count": 0,
    "postponed_count": 0, "attribution": {}}
TRIMMED = {
    "id": TASK_ID, "content": "Buy milk", "description": "", "project_id": PROJECT_ID,
    "section_id": None, "parent_id": None, "labels": ["home"], "priority": 4,
    "due": TASK["due"], "deadline": TASK["deadline"], "duration": TASK["duration"],
    "responsible_uid": None, "added_at": "2026-12-01T10:00:00Z", "checked": False,
    "completed_at": None, "url": f"https://app.todoist.com/app/task/{TASK_ID}"}


class FakeTodoist:
    """Answers http.get from one reply or a list consumed in order; an
    Exception is raised host-side → guest EffectError.
    """

    def __init__(self, replies):
        self.replies = replies if isinstance(replies, list) else [replies]
        self.requests = []
        self.slept = []

    def __call__(self, name, payload):
        if name == "sleep":
            self.slept.append(payload["seconds"])
            return {"slept": payload["seconds"]}
        assert name == "http.get", f"unexpected effect {name}"
        self.requests.append(payload)
        answer = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def load(replies):
    fake = FakeTodoist(replies)
    return connector_kernel(effect=fake).use("todoist@v1"), fake


def page(*items, cursor=None):
    return reply({"results": list(items), "next_cursor": cursor})


# ---- auth + transport contract ---------------------------------------------

def test_check_and_credential_plumbing():
    todoist, fake = load(page({"id": PROJECT_ID, "name": "Inbox"}))
    assert todoist.check() == {"ok": True}
    req = fake.requests[0]
    assert (req["url"], req["params"]) == (f"{API}/projects", {"limit": 1})
    cred = req["credential"]
    assert (cred["ref"], cred["header"], cred["prefix"]) == (
        "connector.key.todoist", "Authorization", "Bearer ")
    assert cred["about"]["hosts"] == ["api.todoist.com"]


def test_no_method_reads_the_profile_that_holds_the_token():
    todoist, fake = load(reply({**TASK, "results": [], "items": []}))
    todoist.check()
    todoist.find_tasks("today")
    todoist.list_tasks()
    todoist.get_task(TASK_ID)
    todoist.list_completed("2026-12-01", "2026-12-28")
    todoist.list_projects()
    todoist.list_projects(archived=True)
    todoist.list_sections()
    todoist.list_labels()
    todoist.list_comments(task=TASK_ID)
    todoist.list_collaborators(PROJECT_ID)
    assert len(fake.requests) == 11
    assert not [r["url"] for r in fake.requests if "/user" in r["url"] or "/sync" in r["url"]]


def test_missing_secret_maps_to_connect_help():
    todoist, _ = load(RuntimeError('no secret for credential ref "connector.key.todoist"'))
    out = todoist.check()
    assert out["ok"] is False
    assert "Integrations" in out["error"] and "credential prompt" in out["error"]


@pytest.mark.parametrize(("status", "tag", "says"), [
    (401, "UNAUTHORIZED", "rejected the token"),
    (403, "FORBIDDEN", "plan"),
    (404, "NOT_FOUND", "list_completed"),
    (400, "INVALID_ARGUMENT_VALUE", "limit"),
])
def test_errors_say_what_to_do(status, tag, says):
    todoist, fake = load(error(status, tag, "upstream words", argument="limit", retry_after=3))
    out = todoist.get_task(TASK_ID)
    assert (out["ok"], out["status"], out["error_tag"]) == (False, status, tag)
    assert says in out["error"] and "upstream words" in out["error"]
    assert (len(fake.requests), fake.slept) == (1, [])


def test_rate_limit_waits_as_told_by_header_or_body():
    todoist, fake = load([
        error(429, "LIMITS_REACHED", headers={"retry-after": "7"}),
        error(503, "SERVICE_UNAVAILABLE", retry_after=9),
        reply(TASK)])
    assert todoist.get_task(TASK_ID)["ok"] is True
    assert fake.slept == [7, 9]


def test_rate_limit_gives_up():
    todoist, fake = load(error(429, "LIMITS_REACHED"))
    assert todoist.get_task(TASK_ID)["status"] == 429
    assert (len(fake.requests), fake.slept) == (4, [1, 2, 4])


def test_a_non_json_reply_is_an_error_not_a_traceback():
    todoist, _ = load({"status": 200, "headers": {}, "body": "<html>", "url": ""})
    assert todoist.get_task(TASK_ID)["ok"] is False


# ---- ids -------------------------------------------------------------------

@pytest.mark.parametrize("given", [
    TASK_ID, f" {TASK_ID} ",
    f"https://app.todoist.com/app/task/{TASK_ID}",
    f"https://app.todoist.com/app/task/buy-milk-{TASK_ID}?x=1#c",
    f"https://app.todoist.com/app/task/buy-milk-{TASK_ID}/",
])
def test_ids_and_urls_name_the_task(given):
    todoist, fake = load(reply(TASK))
    assert todoist.get_task(given) == {"ok": True, "task": TRIMMED}
    assert fake.requests[0]["url"] == f"{API}/tasks/{TASK_ID}"


@pytest.mark.parametrize("given", ["", "Buy milk", "../user", 7])
def test_a_bad_id_never_reaches_todoist(given):
    todoist, fake = load(page())
    if given != "../user":  # a path: its last part reads as an id, never as a path
        for out in (todoist.get_task(given), todoist.list_collaborators(given),
                    todoist.list_tasks(section=given), todoist.list_comments(task=given),
                    todoist.list_sections(given), todoist.find_tasks("today", project=given)):
            assert out["ok"] is False
        assert fake.requests == []
    else:
        todoist.get_task(given)
        assert fake.requests[0]["url"] == f"{API}/tasks/user"


# ---- reads -----------------------------------------------------------------

def test_filter_query_goes_through_as_typed():
    todoist, fake = load(page(TASK, cursor="c.2"))
    out = todoist.find_tasks("today | overdue", project=PROJECT_ID, limit=900, cursor="c.1")
    assert out == {"ok": True, "tasks": [TRIMMED], "next_cursor": "c.2"}
    assert (fake.requests[0]["url"], fake.requests[0]["params"]) == (f"{API}/tasks/filter", {
        "query": "today | overdue", "project_id": PROJECT_ID, "limit": 200, "cursor": "c.1"})


def test_an_empty_query_is_refused():
    todoist, fake = load(page())
    assert todoist.find_tasks("")["ok"] is False
    assert fake.requests == []


def test_list_tasks_narrows_and_skips_deleted():
    todoist, fake = load(page(TASK, {**TASK, "is_deleted": True}))
    out = todoist.list_tasks(section="s1", parent=TASK_ID, label="home")
    assert len(out["tasks"]) == 1
    assert fake.requests[0]["params"] == {
        "label": "home", "limit": 50, "section_id": "s1", "parent_id": TASK_ID}


def test_completed_reads_its_own_envelope_and_dates():
    done = {**TASK, "checked": True, "completed_at": "2026-12-20T09:00:00Z"}
    todoist, fake = load(reply({"items": [done]}))
    out = todoist.list_completed("2026-12-01", "2026-12-28T09:00:00+01:00")
    assert out["tasks"][0]["completed_at"] == "2026-12-20T09:00:00Z"
    assert out["next_cursor"] is None
    assert fake.requests[0]["url"] == f"{API}/tasks/completed/by_completion_date"
    assert fake.requests[0]["params"] == {
        "since": "2026-12-01T00:00:00Z", "until": "2026-12-28T09:00:00+01:00", "limit": 50}


@pytest.mark.parametrize("since", [None, "", "yesterday"])
def test_completed_needs_real_dates(since):
    todoist, fake = load(reply({"items": []}))
    assert todoist.list_completed(since, "2026-12-28")["ok"] is False
    assert fake.requests == []


def test_projects_mark_the_inbox_and_hide_the_public_key():
    todoist, _ = load(page(
        {"id": PROJECT_ID, "name": "Inbox", "inbox_project": True, "public_key": "pk",
         "description": "", "parent_id": None, "is_shared": False, "is_favorite": False,
         "is_archived": False},
        {"id": "p2", "name": "Team", "workspace_id": "w1", "is_shared": True}))
    first, second = todoist.list_projects()["projects"]
    assert first == {"id": PROJECT_ID, "name": "Inbox", "description": "", "parent_id": None,
                     "is_shared": False, "is_favorite": False, "is_archived": False,
                     "inbox_project": True}
    assert second["workspace_id"] == "w1" and "inbox_project" not in second


def test_comments_take_exactly_one_target():
    todoist, fake = load(page({
        "id": "c1", "content": "Oat", "posted_uid": "1", "posted_at": "2026-12-20T09:00:00Z",
        "is_deleted": False, "file_attachment": {
            "file_name": "a.pdf", "file_type": "application/pdf", "file_url": "https://x"}}))
    assert todoist.list_comments()["ok"] is False
    assert todoist.list_comments(task=TASK_ID, project=PROJECT_ID)["ok"] is False
    assert fake.requests == []
    assert todoist.list_comments(task=TASK_ID)["comments"] == [{
        "id": "c1", "content": "Oat", "posted_uid": "1", "posted_at": "2026-12-20T09:00:00Z",
        "file_attachment": {"file_name": "a.pdf", "file_type": "application/pdf"}}]
