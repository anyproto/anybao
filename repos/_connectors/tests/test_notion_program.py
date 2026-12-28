"""programs/notion@v1 through the REAL guest kernel. Replies are
modeled on the Notion API reference read 2026-12-28 (version
2026-03-11), not recorded. A read-only live run the same day confirmed
the shapes, filters and cursors; it met no comments, so the comment
shape rests on the reference alone. Pinned here: the credential and
version plumbing, id parsing from pasted URLs, the trimmed shapes (C1:
Notion's names and nesting), cursors, backoff, and the error contract.
"""

import json

import pytest
from connectorenv import connector_kernel

PAGE = "11112222-3333-4444-5555-666677778888"
SOURCE = "aaaabbbb-cccc-dddd-eeee-ffff00001111"
HEX = PAGE.replace("-", "")


def reply(body, status=200, headers=None):
    return {"status": status, "headers": headers or {}, "body": json.dumps(body), "url": ""}


def error(status, code, message="nope", **extra):
    return reply({"object": "error", "status": status, "code": code,
                  "message": message, **extra}, status)


def rich(text):
    return [{"type": "text", "text": {"content": text}, "plain_text": text, "href": None,
             "annotations": {"bold": False, "color": "default"}}]


PAGE_BODY = {
    "object": "page", "id": PAGE, "url": f"https://www.notion.so/Launch-{HEX}",
    "created_time": "2026-12-01T10:00:00.000Z", "last_edited_time": "2026-12-20T10:00:00.000Z",
    "in_trash": False, "parent": {"type": "data_source_id", "data_source_id": SOURCE},
    "created_by": {"object": "user", "id": "u1"},
    "properties": {
        "Name": {"id": "title", "type": "title", "title": rich("Launch")},
        "Status": {"id": "a", "type": "status",
                   "status": {"id": "s1", "name": "Doing", "color": "blue"}},
        "Tags": {"id": "b", "type": "multi_select",
                 "multi_select": [{"id": "t1", "name": "web", "color": "red"}]},
        "Owner": {"id": "c", "type": "people",
                  "people": [{"object": "user", "id": "u1", "name": "Ann",
                              "avatar_url": "https://x"}]},
        "Due": {"id": "d", "type": "date",
                "date": {"start": "2026-12-31", "end": None, "time_zone": None}},
        "Empty": {"id": "e", "type": "select", "select": None},
        "Links": {"id": "f", "type": "relation", "relation": [{"id": "p2"}], "has_more": True},
        "Titles": {"id": "g", "type": "rollup", "rollup": {
            "type": "array", "function": "show_original",
            "array": [{"type": "title", "title": rich("Other")}]}},
    }}


class FakeNotion:
    """Answers http.* from one reply or a list consumed in order; an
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
        assert name.startswith("http."), f"unexpected effect {name}"
        self.requests.append({"verb": name[len("http."):], **payload})
        answer = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def load(replies):
    fake = FakeNotion(replies)
    return connector_kernel(effect=fake).use("notion@v1"), fake


# ---- auth + transport contract ---------------------------------------------

def test_whoami_and_credential_plumbing():
    notion, fake = load(reply({
        "object": "user", "id": "b1", "type": "bot", "name": "bao",
        "bot": {"workspace_name": "Any", "owner": {
            "type": "user", "user": {"object": "user", "id": "u1", "name": "Ann"}}}}))
    assert notion.whoami() == {
        "ok": True, "id": "b1", "name": "bao", "workspace_name": "Any",
        "owner": {"type": "user", "user": {"id": "u1", "name": "Ann"}}}
    req = fake.requests[0]
    assert (req["verb"], req["url"]) == ("get", "https://api.notion.com/v1/users/me")
    assert req["headers"]["Notion-Version"] == "2026-03-11"
    cred = req["credential"]
    assert (cred["ref"], cred["header"], cred["prefix"]) == (
        "connector.key.notion", "Authorization", "Bearer ")
    assert cred["about"]["hosts"] == ["api.notion.com"]


def test_missing_secret_maps_to_connect_help():
    notion, _ = load(RuntimeError('no secret for credential ref "connector.key.notion"'))
    out = notion.whoami()
    assert out["ok"] is False
    assert "notion.so/developers/tokens" in out["error"]
    assert "credential prompt" in out["error"]


@pytest.mark.parametrize(("status", "code", "says"), [
    (401, "unauthorized", "expired"),
    (403, "restricted_resource", "capability"),
    (403, "restricted_resource", "closed to the API"),
    (404, "object_not_found", "get_database"),
    (400, "validation_error", "HTTP 400"),
])
def test_errors_say_what_to_do(status, code, says):
    notion, fake = load(error(status, code, "upstream words"))
    out = notion.get_page(PAGE)
    assert (out["ok"], out["status"], out["code"]) == (False, status, code)
    assert says in out["error"] and "upstream words" in out["error"]
    assert len(fake.requests) == 1


def test_rate_limit_waits_as_told_then_succeeds():
    notion, fake = load([
        reply({"code": "rate_limited"}, 429, {"retry-after": "7"}),
        error(529, "service_overload"),
        reply(PAGE_BODY)])
    assert notion.get_page(PAGE)["ok"] is True
    assert fake.slept == [7, 2]


def test_rate_limit_gives_up():
    notion, fake = load(error(429, "rate_limited"))
    out = notion.get_page(PAGE)
    assert (out["ok"], out["status"]) == (False, 429)
    assert len(fake.requests) == 4


def test_a_blocked_caller_is_not_retried():
    notion, fake = load(error(429, "rate_limited", additional_data={
        "rate_limit_reason": "public_api_request_blocked"}))
    assert notion.get_page(PAGE)["ok"] is False
    assert (len(fake.requests), fake.slept) == (1, [])


def test_a_non_json_reply_is_an_error_not_a_traceback():
    notion, _ = load([{"status": 200, "headers": {}, "body": "<html>", "url": ""}])
    assert notion.get_page(PAGE)["ok"] is False


# ---- ids -------------------------------------------------------------------

@pytest.mark.parametrize("given", [
    PAGE, HEX, HEX.upper(), f" {PAGE} ",
    f"https://www.notion.so/any/Launch-plan-{HEX}",
    f"https://www.notion.so/any/Launch-{HEX}?pvs=4#{'9' * 32}",
    f"https://www.notion.so/any/{'9' * 32}?v={'8' * 32}&p={HEX}&pm=s",
])
def test_ids_and_urls_name_the_page(given):
    notion, fake = load(reply(PAGE_BODY))
    assert notion.get_page(given)["ok"] is True
    assert fake.requests[0]["url"].endswith(f"/pages/{PAGE}")


@pytest.mark.parametrize("given", [None, "", "Launch", 7, f"https://www.notion.so/?v={HEX}"])
def test_a_bad_id_never_reaches_notion(given):
    notion, fake = load(reply(PAGE_BODY))
    for method in (notion.get_page, notion.get_page_markdown, notion.get_database,
                   notion.get_data_source, notion.query_data_source, notion.list_comments):
        assert method(given)["ok"] is False
    assert fake.requests == []


# ---- reads -----------------------------------------------------------------

def test_search_filters_and_pages():
    notion, fake = load(reply({"results": [PAGE_BODY], "has_more": True, "next_cursor": "c2"}))
    out = notion.search("launch", object="page", limit=500, start_cursor="c1")
    assert fake.requests[0]["json"] == {
        "page_size": 100, "query": "launch", "start_cursor": "c1",
        "filter": {"property": "object", "value": "page"}}
    assert (out["has_more"], out["next_cursor"]) == (True, "c2")
    assert out["results"][0]["title"] == "Launch"
    assert "properties" not in out["results"][0]


def test_search_without_a_query_lists_the_latest():
    notion, fake = load(reply({"results": [
        {"object": "data_source", "id": SOURCE, "title": rich("Projects"), "properties": {}}],
        "has_more": False, "next_cursor": None}))
    assert notion.search()["results"][0]["title"] == "Projects"
    assert fake.requests[0]["json"]["sort"] == {
        "timestamp": "last_edited_time", "direction": "descending"}


def test_search_refuses_the_retired_database_filter():
    notion, fake = load(reply({}))
    assert "data_source" in notion.search("x", object="database")["error"]
    assert fake.requests == []


def test_page_properties_keep_notions_nesting():
    notion, _ = load(reply(PAGE_BODY))
    page = notion.get_page(PAGE)["page"]
    assert page["title"] == "Launch"
    assert page["properties"] == {
        "Name": {"type": "title", "title": [{"plain_text": "Launch"}]},
        "Status": {"type": "status", "status": {"name": "Doing"}},
        "Tags": {"type": "multi_select", "multi_select": [{"name": "web"}]},
        "Owner": {"type": "people", "people": [{"id": "u1", "name": "Ann"}]},
        "Due": {"type": "date", "date": {"start": "2026-12-31", "end": None, "time_zone": None}},
        "Empty": {"type": "select", "select": None},
        "Links": {"type": "relation", "relation": [{"id": "p2"}], "has_more": True},
        "Titles": {"type": "rollup", "rollup": {
            "type": "array", "function": "show_original",
            "array": [{"type": "title", "title": [{"plain_text": "Other"}]}]}},
    }


def test_markdown_reports_what_is_missing():
    notion, fake = load(reply({"object": "page_markdown", "id": PAGE, "markdown": "# Hi",
                               "truncated": True, "unknown_block_ids": ["b9"]}))
    assert notion.get_page_markdown(PAGE, include_transcript=True) == {
        "ok": True, "id": PAGE, "markdown": "# Hi", "truncated": True,
        "unknown_block_ids": ["b9"]}
    assert fake.requests[0]["params"] == {"markdown_version": "v2", "include_transcript": "true"}


def test_database_leads_to_its_data_sources():
    notion, _ = load(reply({"object": "database", "id": PAGE, "title": rich("Work"),
                            "data_sources": [{"id": SOURCE, "name": "Projects"}]}))
    database = notion.get_database(PAGE)["database"]
    assert (database["title"], database["data_sources"]) == (
        "Work", [{"id": SOURCE, "name": "Projects"}])


def test_schema_lists_options_by_name():
    notion, _ = load(reply({"object": "data_source", "id": SOURCE, "title": rich("Projects"),
                            "properties": {
        "Status": {"id": "a", "name": "Status", "type": "status", "status": {
            "options": [{"id": "s1", "name": "Doing", "color": "blue"}],
            "groups": [{"id": "g1", "name": "Active", "option_ids": ["s1"]}]}},
        "Cost": {"id": "b", "name": "Cost", "type": "number", "number": {"format": "euro"}}}}))
    assert notion.get_data_source(SOURCE)["data_source"]["properties"] == {
        "Status": {"type": "status", "status": {"options": [{"name": "Doing"}]}},
        "Cost": {"type": "number", "number": {"format": "euro"}}}


def test_query_passes_notions_own_filter_through():
    cut = {"type": "incomplete", "incomplete_reason": "query_result_limit_reached"}
    notion, fake = load(reply({"results": [PAGE_BODY], "has_more": False, "next_cursor": None,
                               "request_status": cut}))
    where = {"property": "Status", "status": {"equals": "Doing"}}
    sorts = [{"property": "Due", "direction": "ascending"}]
    out = notion.query_data_source(SOURCE, filter=where, sorts=sorts, limit=5)
    req = fake.requests[0]
    assert (req["verb"], req["url"]) == (
        "post", f"https://api.notion.com/v1/data_sources/{SOURCE}/query")
    assert req["json"] == {"page_size": 5, "filter": where, "sorts": sorts}
    assert out["results"][0]["properties"]["Status"]["status"]["name"] == "Doing"
    assert out["request_status"] == cut


def test_comments_read_as_text():
    notion, fake = load(reply({"results": [{
        "object": "comment", "id": "c1", "discussion_id": "d1",
        "parent": {"type": "page_id", "page_id": PAGE},
        "created_time": "2026-12-20T10:00:00.000Z",
        "created_by": {"object": "user", "id": "u1"}, "rich_text": rich("Ship it")}],
        "has_more": False, "next_cursor": None}))
    out = notion.list_comments(PAGE)
    assert fake.requests[0]["params"] == {"block_id": PAGE, "page_size": 50}
    assert out["comments"] == [{
        "id": "c1", "discussion_id": "d1", "parent": {"type": "page_id", "page_id": PAGE},
        "created_time": "2026-12-20T10:00:00.000Z", "created_by": {"id": "u1"},
        "text": "Ship it"}]
