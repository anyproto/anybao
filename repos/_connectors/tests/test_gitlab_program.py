"""programs/gitlab@v1 through the REAL guest kernel. Replies are cut
down from the live gitlab.com API (public project
gitlab-org/gitlab-runner, 2026-12-29); notes, todos and search follow
the API docs, since they need a token. Pinned here: the credential
plumbing, that no call can bring back a project's `runners_token`,
parsing of pasted URLs, trimmed shapes (C1), paging, backoff, and the
error contract.
"""

import base64
import json

import pytest
from connectorenv import connector_kernel

API = "https://gitlab.com/api/v4"
PROJECT = "gitlab-org/gitlab-runner"
ENC = "gitlab-org%2Fgitlab-runner"
ANN = {"id": 1, "username": "ann", "name": "Ann", "avatar_url": "https://x", "state": "active"}


def reply(body, status=200, headers=None):
    return {"status": status, "headers": headers or {}, "body": json.dumps(body), "url": ""}


ISSUE = {"id": 222846, "iid": 12, "project_id": 250833, "title": "x509 error",
         "description": "d" * 3000, "state": "opened", "labels": ["type::bug"],
         "web_url": f"https://gitlab.com/{PROJECT}/-/work_items/12", "due_date": None,
         "confidential": False, "user_notes_count": 2, "created_at": "2022-02-28T22:00:19.259Z",
         "updated_at": "2026-12-29T09:35:36.159Z", "closed_at": None,
         "references": {"short": "#12", "full": f"{PROJECT}#12"}, "author": ANN,
         "assignees": [ANN], "milestone": {"id": 5, "title": "Backlog", "due_date": None}}
MR = {"id": 9, "iid": 34, "project_id": 250833, "title": "Fix", "description": "why",
      "state": "merged", "draft": False, "labels": [], "source_branch": "fix",
      "target_branch": "main", "detailed_merge_status": "not_open", "has_conflicts": False,
      "web_url": f"https://gitlab.com/{PROJECT}/-/merge_requests/34", "user_notes_count": 1,
      "references": {"full": f"{PROJECT}!34"}, "author": ANN, "assignees": [],
      "reviewers": [ANN], "changes_count": "2",
      "head_pipeline": {"id": 7, "status": "success", "web_url": "https://p", "sha": "s"}}
SIMPLE = {"id": 250833, "name": "gitlab-runner", "path_with_namespace": PROJECT,
          "description": "Runs jobs", "default_branch": "main", "visibility": "public",
          "topics": ["ci"], "star_count": 5, "last_activity_at": "2026-12-29T09:00:00Z",
          "web_url": f"https://gitlab.com/{PROJECT}", "namespace": {"id": 1}}


class FakeGitLab:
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


def load(*replies):
    fake = FakeGitLab(list(replies))
    return connector_kernel(effect=fake).use("gitlab@v1"), fake


# ---- auth + transport contract ---------------------------------------------

def test_whoami_and_credential_plumbing():
    gitlab, fake = load(reply({**ANN, "web_url": "https://gitlab.com/ann", "email": "a@b.c"}))
    assert gitlab.whoami() == {"ok": True, "id": 1, "username": "ann", "name": "Ann",
                               "web_url": "https://gitlab.com/ann"}
    req = fake.requests[0]
    assert req["url"] == f"{API}/user"
    cred = req["credential"]
    assert (cred["ref"], cred["header"], cred["prefix"]) == (
        "connector.key.gitlab", "Authorization", "Bearer ")
    assert cred["about"]["hosts"] == ["gitlab.com"]
    assert "scopes=read_api" in cred["about"]["help"]


def test_every_project_read_is_the_simple_one():
    """The full project carries `runners_token` for its owner."""
    gitlab, fake = load(reply([SIMPLE]))
    gitlab.list_projects("runner")
    gitlab.get_project(PROJECT)
    assert len(fake.requests) == 2
    for req in fake.requests:
        assert req["url"].endswith("/projects")
        assert req["params"]["simple"] == "true"


def test_missing_secret_maps_to_connect_help():
    gitlab, _ = load(RuntimeError('no secret for credential ref "connector.key.gitlab"'))
    out = gitlab.whoami()
    assert out["ok"] is False
    assert "read_api" in out["error"] and "credential prompt" in out["error"]


@pytest.mark.parametrize(("status", "body", "says"), [
    (401, {"message": "401 Unauthorized"}, "expired"),
    (403, {"error": "insufficient_scope", "error_description": "needs more"}, "needs more"),
    (404, {"message": "404 Project Not Found"}, "cannot see it"),
    (400, {"message": {"state": ["is invalid"]}}, "is invalid"),
])
def test_errors_say_what_to_do(status, body, says):
    gitlab, fake = load(reply(body, status))
    out = gitlab.list_issues(PROJECT)
    assert (out["ok"], out["status"]) == (False, status)
    assert says in out["error"]
    assert len(fake.requests) == 1


def test_rate_limit_waits_as_told_then_gives_up():
    gitlab, fake = load(reply({}, 429, {"retry-after": "7"}), reply({}, 429))
    assert gitlab.whoami()["status"] == 429
    assert (len(fake.requests), fake.slept) == (4, [7, 2, 4])


def test_a_non_json_reply_is_an_error_not_a_traceback():
    gitlab, _ = load({"status": 200, "headers": {}, "body": "<html>", "url": ""})
    assert gitlab.whoami()["ok"] is False


# ---- projects and URLs -----------------------------------------------------

@pytest.mark.parametrize("given", [
    PROJECT, f"https://gitlab.com/{PROJECT}", f"https://gitlab.com/{PROJECT}.git",
    f"gitlab.com/{PROJECT}/-/tree/main?ref_type=heads", f" {PROJECT}/ "])
def test_a_project_is_a_path_or_a_url(given):
    gitlab, fake = load(reply([]))
    assert gitlab.list_pipelines(given)["ok"] is True
    assert fake.requests[0]["url"] == f"{API}/projects/{ENC}/pipelines"


def test_a_project_id_works_too():
    gitlab, fake = load(reply([]))
    gitlab.list_pipelines(250833)
    gitlab.list_pipelines("250833")
    assert {r["url"] for r in fake.requests} == {f"{API}/projects/250833/pipelines"}


@pytest.mark.parametrize("given", ["", "runner", True, "https://gitlab.example.com/a/b",
                                   "https://evilgitlab.com/a/b", "a/b c"])
def test_a_bad_project_never_reaches_gitlab(given):
    gitlab, fake = load(reply([]))
    for out in (gitlab.list_issues(given), gitlab.get_issue(given, 1),
                gitlab.list_merge_requests(given), gitlab.list_changes(given, 1),
                gitlab.list_pipelines(given), gitlab.list_jobs(given, 1),
                gitlab.list_commits(given), gitlab.list_files(given),
                gitlab.get_file(given, "a"), gitlab.get_project(given),
                gitlab.search("x", project=given)):
        assert out["ok"] is False
    assert fake.requests == []


def test_get_project_looks_in_the_group_then_the_person():
    gitlab, fake = load(
        reply({"message": "404 Group Not Found"}, 404),
        reply([{**SIMPLE, "path_with_namespace": "ann/tool-old"},
               {**SIMPLE, "path_with_namespace": "Ann/Tool"}]))
    assert gitlab.get_project("ann/tool")["project"]["path_with_namespace"] == "Ann/Tool"
    assert [r["url"] for r in fake.requests] == [
        f"{API}/groups/ann/projects", f"{API}/users/ann/projects"]


def test_get_project_says_when_only_similar_names_exist():
    gitlab, _ = load(reply([{**SIMPLE, "path_with_namespace": f"{PROJECT}-operator"}]))
    assert gitlab.get_project(PROJECT)["status"] == 404


# ---- issues and merge requests ---------------------------------------------

def test_issues_default_to_the_users_own():
    gitlab, fake = load(reply([ISSUE], headers={"x-next-page": "2"}))
    out = gitlab.list_issues()
    assert fake.requests[0]["url"] == f"{API}/issues"
    assert fake.requests[0]["params"] == {
        "state": "opened", "order_by": "updated_at", "per_page": 20, "scope": "assigned_to_me"}
    assert out["next_page"] == 2
    issue = out["issues"][0]
    assert issue["references"] == {"full": f"{PROJECT}#12"}
    assert issue["author"] == {"username": "ann", "name": "Ann"}
    assert issue["milestone"] == {"title": "Backlog", "due_date": None}
    assert issue["description"].endswith("…[truncated]") and len(issue["description"]) < 1100


def test_project_issues_default_to_all():
    gitlab, fake = load(reply([], headers={"x-next-page": ""}))
    out = gitlab.list_issues(PROJECT, labels="a,b", author="ann", limit=500, page=3)
    assert out == {"ok": True, "issues": [], "next_page": None}
    assert fake.requests[0]["params"] == {
        "state": "opened", "labels": "a,b", "author_username": "ann", "order_by": "updated_at",
        "per_page": 100, "page": 3}


def test_all_without_a_project_is_refused():
    gitlab, fake = load(reply([]))
    assert gitlab.list_issues(scope="all")["ok"] is False
    assert gitlab.list_merge_requests(scope="all")["ok"] is False
    assert fake.requests == []


@pytest.mark.parametrize("args", [
    (PROJECT, 12), (PROJECT, "#12"),
    (f"https://gitlab.com/{PROJECT}/-/issues/12#note_1",),
    (f"https://gitlab.com/{PROJECT}/-/work_items/12",)])
def test_an_issue_by_number_or_url_with_its_comments(args):
    notes = [{"id": 2, "body": "later", "author": ANN, "system": False, "created_at": "t2"},
             {"id": 3, "body": "moved", "author": ANN, "system": True, "created_at": "t2"},
             {"id": 1, "body": "first", "author": ANN, "system": False, "created_at": "t1"}]
    gitlab, fake = load(reply(ISSUE), reply(notes, headers={"x-next-page": "2"}))
    out = gitlab.get_issue(*args)
    assert [r["url"] for r in fake.requests] == [
        f"{API}/projects/{ENC}/issues/12", f"{API}/projects/{ENC}/issues/12/notes"]
    assert [n["body"] for n in out["notes"]] == ["first", "later"]
    assert out["older_notes"] is True
    assert len(out["issue"]["description"]) == 3000


def test_unreadable_comments_do_not_hide_the_issue():
    gitlab, _ = load(reply(ISSUE), reply({"message": "403 Forbidden"}, 403))
    out = gitlab.get_issue(PROJECT, 12)
    assert (out["ok"], out["issue"]["iid"], out["notes"]) == (True, 12, [])
    assert "denied" in out["notes_error"]


def test_a_merge_request_url_is_not_an_issue():
    gitlab, fake = load(reply(ISSUE))
    assert gitlab.get_issue(MR["web_url"])["ok"] is False
    assert gitlab.get_merge_request(ISSUE["web_url"])["ok"] is False
    assert fake.requests == []


def test_a_merge_request_shows_its_pipeline_and_line_comments():
    note = {"id": 1, "body": "nit", "author": ANN, "system": False, "created_at": "t",
            "resolved": False, "position": {"new_path": "a.go", "new_line": 4, "old_line": None,
                                            "base_sha": "x"}}
    gitlab, _ = load(reply(MR), reply([note]))
    out = gitlab.get_merge_request(MR["web_url"])
    assert out["merge_request"]["head_pipeline"] == {
        "id": 7, "status": "success", "web_url": "https://p"}
    assert out["merge_request"]["reviewers"] == [{"username": "ann", "name": "Ann"}]
    assert out["notes"][0]["position"] == {"new_path": "a.go", "new_line": 4, "old_line": None}


def test_reviews_for_me():
    gitlab, fake = load(reply([MR]))
    assert gitlab.list_merge_requests(scope="reviews_for_me")["merge_requests"][0]["iid"] == 34
    assert fake.requests[0]["params"]["scope"] == "reviews_for_me"


def test_changes_carry_a_bounded_diff():
    gitlab, fake = load(reply([{"old_path": "a", "new_path": "b", "new_file": False,
                                "renamed_file": True, "deleted_file": False,
                                "diff": "+" * 9000, "a_mode": "100644"}]))
    change = gitlab.list_changes(PROJECT, 34)["changes"][0]
    assert fake.requests[0]["url"].endswith("/merge_requests/34/diffs")
    assert "a_mode" not in change and len(change["diff"]) < 6100


# ---- code, pipelines, inbox, search ----------------------------------------

def test_jobs_need_a_pipeline_id():
    gitlab, fake = load(reply([{"id": 1, "name": "test", "stage": "test", "status": "failed",
                                "failure_reason": "script_failure", "allow_failure": False,
                                "duration": 3.5, "web_url": "https://j", "runner": {"id": 2}}]))
    assert gitlab.list_jobs(PROJECT, "../x")["ok"] is False
    assert fake.requests == []
    job = gitlab.list_jobs(PROJECT, 7)["jobs"][0]
    assert job["failure_reason"] == "script_failure" and "runner" not in job


def file_reply(raw):
    return reply({"file_path": "docs/a b.md", "ref": "HEAD", "size": len(raw),
                  "encoding": "base64", "content": base64.b64encode(raw).decode()})


def test_a_long_file_reads_in_parts():
    gitlab, fake = load(file_reply(("é" * 25000).encode()))
    first = gitlab.get_file(PROJECT, "docs/a b.md")
    assert fake.requests[0]["url"].endswith("/repository/files/docs%2Fa%20b.md")
    assert fake.requests[0]["params"] == {"ref": "HEAD"}
    assert (len(first["text"]), first["next_offset"]) == (20000, 20000)
    rest = gitlab.get_file(PROJECT, "docs/a b.md", offset=first["next_offset"])
    assert (len(rest["text"]), rest["next_offset"]) == (5000, None)


def test_a_binary_file_is_refused():
    gitlab, _ = load(file_reply(b"\x89PNG\0\0"))
    assert "binary" in gitlab.get_file(PROJECT, "a.png")["error"]


def test_todos_are_trimmed():
    gitlab, fake = load(reply([{
        "id": 1, "action_name": "review_requested", "target_type": "MergeRequest",
        "target_url": MR["web_url"], "target": MR, "project": SIMPLE, "author": ANN,
        "body": "Fix", "created_at": "t", "state": "pending"}]))
    todo = gitlab.list_todos()["todos"][0]
    assert fake.requests[0]["params"]["state"] == "pending"
    assert todo["target"] == {"iid": 34, "title": "Fix", "state": "merged"}
    assert todo["project"] == {"path_with_namespace": PROJECT}


def test_search_scopes():
    gitlab, fake = load(reply([{"path": "a.go", "ref": "main", "startline": 3, "project_id": 1,
                                "data": "cache", "basename": "a", "filename": "a.go"}]))
    assert gitlab.search("cache", "projects")["ok"] is False
    assert gitlab.search("")["ok"] is False
    assert fake.requests == []
    out = gitlab.search("cache", "blobs", PROJECT)
    assert fake.requests[0]["url"] == f"{API}/projects/{ENC}/search"
    assert out["results"] == [{"path": "a.go", "ref": "main", "startline": 3, "project_id": 1,
                               "data": "cache"}]
