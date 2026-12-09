"""programs/googleAuth@v1 through the REAL guest kernel. Pinned here:
the thin wrapping of the oauth.* effects (payload shapes in, envelope
passthrough out), the shared _CRED managed ref the family imports
(anybao ADR-011 §4: full {ref, header, prefix} shape), and the
prefix-matched typed-failure → actionable-message mapping (ADR-011
§5/§6 failure contract; managed refs do NOT use the static
"no secret for credential ref" substring)."""

from connectorenv import GOOGLE_CLIENT, connector_kernel


def typed(type_name, message):
    """An exception whose CLASS NAME is the runtime failure type —
    kernelenv maps host exceptions to {type: cls-name, message}, so
    the guest sees the runtime's "type: message" EffectError string."""
    return type(type_name, (Exception,), {})(message)


class FakeOauth:
    """Routes oauth.* effects; an Exception value raises host-side →
    guest EffectError (str(e) is the runtime's "type: message")."""

    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls = []

    def __call__(self, name, payload):
        self.calls.append((name, payload))
        resp = self.routes.get(name)
        if resp is None:
            raise AssertionError(f"unexpected effect {name}")
        if isinstance(resp, Exception):
            raise resp
        return resp


def load(routes, google_client=True):
    fake = FakeOauth(routes)
    ga = connector_kernel(effect=fake, google_client=google_client).use("googleAuth@v1")
    return ga, fake


def test_cred_is_the_managed_google_ref():
    ga, _ = load({})
    assert ga._CRED == {"ref": "connector.oauth.google",
                        "header": "Authorization", "prefix": "Bearer "}


def test_connect_passes_grant_and_timeout_and_never_scopes():
    granted = {"ok": True, "provider": "google", "grant": "drafts",
               "grantedScopes": ["s1", "s2"], "account": "u@example.com"}
    ga, fake = load({"oauth.connect": granted})
    out = ga.connect(grant="drafts", timeout=30)
    assert out == granted
    # the client is the one planted in the connectors space (ADR-011 §3)
    client = GOOGLE_CLIENT
    # the host owns the scopes of a grant (ADR-036 §4): none in the payload
    assert fake.calls == [("oauth.connect", {
        "provider": "google", "grant": "drafts", "timeout": 30.0, **client})]

    ga, fake = load({"oauth.connect": {**granted, "grant": "read"}})
    assert ga.connect()["ok"] is True
    assert fake.calls == [("oauth.connect", {"provider": "google", **client})]


def test_the_source_holds_no_oauth_client():
    import connectorenv
    src = (connectorenv.PROGRAMS_DIR / "googleAuth@v1" / "program.py").read_text()
    assert "googleusercontent.com" not in src and "GOCSPX" not in src


def test_connect_in_a_space_with_no_client_program_passes_none():
    # the host then uses the pair it stores, or fails not_configured
    ga, fake = load({"oauth.connect": {"ok": True, "provider": "google",
                                       "grant": "read", "grantedScopes": ["s1"],
                                       "account": "u@example.com"}},
                    google_client=False)
    assert ga.connect()["ok"] is True
    assert fake.calls == [("oauth.connect", {"provider": "google"})]

    ga, fake = load({"oauth.connect": typed("not_configured", "no OAuth client for google")},
                    google_client=False)
    out = ga.connect()
    assert out["ok"] is False and "googleOAuthClient@v1" in out["error"]


def test_connect_names_a_runtime_older_than_grants():
    # an old runtime ignores `grant` and runs the read consent again:
    # its result has no `grant`
    ga, _ = load({"oauth.connect": {"ok": True, "provider": "google",
                                    "grantedScopes": ["s1"], "account": "u@example.com"}})
    out = ga.connect(grant="drafts")
    assert out["ok"] is False
    assert "older" in out["error"]
    assert ga.connect()["ok"] is True  # the read consent itself is fine


def test_disable_removes_one_grant():
    ga, fake = load({"oauth.disconnect": {"ok": True, "provider": "google",
                                          "grant": "drafts", "revoked": False}})
    assert ga.disable("drafts")["revoked"] is False
    assert fake.calls == [("oauth.disconnect", {"provider": "google", "grant": "drafts"})]
    assert ga.disable(None)["ok"] is False
    assert len(fake.calls) == 1


def test_the_declared_grants_are_what_adr_011_section_12_says():
    """The declaration is the policy the host enforces: pin it."""
    ga, _ = load({})
    (entry,) = ga.__any_credentials__
    read, drafts = entry["grants"]
    assert read["name"] == "read"
    assert not any("compose" in s or "events" in s for s in read["scopes"])
    # Meet transcripts (§12.1, amended): file content, not metadata only
    assert [s.rsplit("/", 1)[-1] for s in read["scopes"]] == [
        "gmail.readonly", "calendar.readonly", "drive.readonly",
        "spreadsheets.readonly", "meetings.space.readonly"]
    assert read["admit"] == [
        {"methods": ["GET", "HEAD"]},
        {"methods": ["POST"], "host": "gmail.googleapis.com", "path": "/batch/gmail/v1"}]
    assert drafts["name"] == "drafts"
    assert drafts["scopes"] == ["https://www.googleapis.com/auth/gmail.compose",
                                "https://www.googleapis.com/auth/calendar.events.owned"]
    # every write rule names its host and its whole path
    assert all(r.get("host") and r.get("path") for r in drafts["admit"])
    gmail = [r for r in drafts["admit"] if r["host"] == "gmail.googleapis.com"]
    assert gmail == [{"methods": ["POST"], "host": "gmail.googleapis.com",
                      "path": "/gmail/v1/users/me/drafts"}]
    # a Calendar rule with a body forbids guests
    for rule in drafts["admit"]:
        if rule["host"] == "www.googleapis.com" and rule["methods"] != ["DELETE"]:
            assert rule["json_forbid"] == ["attendees"]
        if rule["methods"] in (["PATCH"], ["DELETE"]):
            assert rule["path"].endswith("/events/baodraft*")


def test_status_and_disconnect_pass_through():
    st = {"connected": True, "pending": False, "scopes": ["s1"],
          "account": "u@example.com", "expiresAt": 1785500000.0}
    ga, fake = load({"oauth.status": st,
                     "oauth.disconnect": {"ok": True, "provider": "google",
                                          "revoked": True}})
    assert ga.status() == st
    assert ga.disconnect()["revoked"] is True
    assert [c[0] for c in fake.calls] == ["oauth.status", "oauth.disconnect"]


def test_typed_failures_map_to_actionable_messages():
    cases = [
        ("not_configured", "no OAuth client for google",
         ("googleOAuthClient@v1", "Credentials")),
        ("consent_timeout", "consent for google is still pending",
         ("status()",)),
        ("not_connected", "google is not connected",
         ("connect()",)),
        ("oauth_reconsent_required", "refresh token is no longer valid",
         ("connect()",)),
        ("consent_denied", 'the provider reported "access_denied"',
         ("connect()",)),
        ("grant_required", 'the "drafts" grant of google is not enabled',
         ('connect(grant="drafts")', "Ask the user")),
        ("account_mismatch", "the consent came from other@example.com",
         ("connected account",)),
        ("credential_request_refused", "admits no POST request",
         ("cannot send mail",)),
        ("account_required", "google has more than one connected account",
         ("ask them", "accounts()")),
        ("consent_busy", "a consent for google account a@example.com is pending",
         ("finish that consent",)),
    ]
    for type_name, message, needles in cases:
        ga, _ = load({"oauth.connect": typed(type_name, message)})
        out = ga.connect()
        assert out["ok"] is False
        assert out["error"].startswith(f"{type_name}: {message}"), out["error"]
        for needle in needles:
            assert needle in out["error"], (type_name, out["error"])


def test_unknown_failure_passes_through_verbatim():
    ga, _ = load({"oauth.status": typed("URLError", "transport down")})
    out = ga.status()
    assert out == {"ok": False, "error": "URLError: transport down"}


# ---- several accounts (ADR-011 §11.5) ----------------------------------------

ACCOUNTS = [
    {"account": "home@example.com", "default": True, "scopes": ["s1"],
     "grants": [{"name": "read", "scopes": ["s1"]}]},
    {"account": "work@example.com", "default": False, "scopes": ["s1"],
     "grants": [{"name": "read", "scopes": ["s1"]}, {"name": "drafts", "scopes": ["s2"]}]},
]
STATUS = {"connected": True, "pending": False, "scopes": ["s1"],
          "account": "home@example.com", "expiresAt": None,
          "grants": [{"name": "read", "scopes": ["s1"]}], "accounts": ACCOUNTS}
# what a runtime older than several accounts answers: no `accounts`
OLD_STATUS = {k: v for k, v in STATUS.items() if k != "accounts"}


def test_an_account_rides_every_effect_trimmed_and_lowercase():
    done = {"ok": True, "provider": "google", "account": "work@example.com"}
    ga, fake = load({"oauth.status": STATUS, "oauth.connect": {**done, "grant": "drafts"},
                     "oauth.disconnect": done, "oauth.set_default": done})
    ga.connect(grant="drafts", account=" Work@Example.com ")
    ga.status(account="work@example.com")
    ga.disable("drafts", account="work@example.com")
    ga.set_default("WORK@example.com")
    ga.disconnect(account="work@example.com")
    # the first call asks once whether this runtime knows accounts
    assert fake.calls[0] == ("oauth.status", {"provider": "google"})
    named = fake.calls[1:]
    assert [name for name, _ in named] == [
        "oauth.connect", "oauth.status", "oauth.disconnect", "oauth.set_default",
        "oauth.disconnect"]
    assert all(payload["account"] == "work@example.com" for _, payload in named)
    assert named[2][1] == {"provider": "google", "grant": "drafts",
                           "account": "work@example.com"}


def test_no_account_sends_none_and_asks_nothing_first():
    done = {"ok": True, "provider": "google"}
    ga, fake = load({"oauth.status": STATUS, "oauth.disconnect": done})
    ga.disconnect()
    ga.status()
    assert fake.calls == [("oauth.disconnect", {"provider": "google"}),
                          ("oauth.status", {"provider": "google"})]


def test_accounts_lists_them_and_falls_back_on_an_old_runtime():
    ga, _ = load({"oauth.status": STATUS})
    assert ga.accounts() == {"ok": True, "accounts": ACCOUNTS}
    ga, _ = load({"oauth.status": OLD_STATUS})
    assert ga.accounts() == {"ok": True, "accounts": [
        {"account": "home@example.com", "default": True, "scopes": ["s1"],
         "grants": [{"name": "read", "scopes": ["s1"]}]}]}
    ga, _ = load({"oauth.status": {**OLD_STATUS, "connected": False}})
    assert ga.accounts() == {"ok": True, "accounts": []}


def test_an_old_runtime_refuses_a_named_account_instead_of_answering_from_another():
    ga, fake = load({"oauth.status": OLD_STATUS})
    for out in (ga.connect(account="work@example.com"),
                ga.status(account="work@example.com"),
                ga.disconnect(account="work@example.com"),
                ga.set_default("work@example.com")):
        assert out["ok"] is False and "older" in out["error"], out
    # asked once; no effect carried the account to a runtime that ignores it
    assert fake.calls == [("oauth.status", {"provider": "google"})]


def test_a_value_that_is_not_an_address_is_refused():
    ga, fake = load({"oauth.status": STATUS})
    for bad in ("work", 7, "a b@example.com"):
        out = ga.status(account=bad)
        assert out["ok"] is False and "email address" in out["error"], bad
    assert ga.set_default("")["ok"] is False
    assert fake.calls == []


def test_cred_names_the_account_of_the_running_call():
    ga, fake = load({"oauth.status": STATUS})
    assert ga.cred() == ga._CRED
    assert ga.cred("Work@Example.com") == {**ga._CRED, "account": "work@example.com"}
    seen = []

    def inner(account=None):
        seen.append(ga.cred())
        return {"ok": True}

    inner = ga._for_account(inner)

    def outer(x, account=None):
        seen.append(ga.cred())
        inner()  # a method called by a method reads the same account
        return {"ok": True, "x": x}

    outer = ga._for_account(outer)
    assert outer(1) == {"ok": True, "x": 1}
    assert seen == [ga._CRED, ga._CRED]
    del seen[:]
    assert outer(1, account="Work@Example.com") == {
        "ok": True, "x": 1, "account": "work@example.com"}
    assert seen == [{**ga._CRED, "account": "work@example.com"}] * 2
    # by position too: a missed account would read the default one
    del seen[:]
    assert outer(1, "work@example.com")["account"] == "work@example.com"
    assert seen == [{**ga._CRED, "account": "work@example.com"}] * 2
    # and nothing of it is left for the next call
    assert ga.cred() == ga._CRED
    assert outer(1, account="nope")["ok"] is False
    assert [name for name, _ in fake.calls] == ["oauth.status"]

    ga, _ = load({"oauth.status": OLD_STATUS})
    out = ga._for_account(lambda account=None: {"ok": True})(account="work@example.com")
    assert out["ok"] is False and "older" in out["error"]


def test_an_account_on_another_client_is_marked_reconnect():
    # the space client is GOOGLE_CLIENT (ADR-011 §13.6)
    here, earlier = GOOGLE_CLIENT["client_id"], "earlier.apps.example"
    accounts = [{"account": "home@example.com", "default": True, "client": here},
                {"account": "work@example.com", "default": False, "client": earlier},
                {"account": "old@example.com", "default": False, "client": None}]
    marked = [accounts[0], {**accounts[1], "reconnect": True}, accounts[2]]
    ga, _ = load({"oauth.status": {"connected": True, "accounts": accounts}})
    assert ga.accounts() == {"ok": True, "accounts": marked}
    assert ga.status()["accounts"] == marked
    # a space with no client of its own compares nothing
    ga, _ = load({"oauth.status": {"connected": True, "accounts": accounts}},
                 google_client=False)
    assert ga.accounts() == {"ok": True, "accounts": accounts}


def test_client_changed_says_it_takes_a_reconnect_first():
    ga, _ = load({"oauth.connect": typed(
        "client_changed", "google account u@example.com is connected through an "
                          "earlier OAuth client")})
    out = ga.connect(grant="drafts")
    assert out["ok"] is False
    assert out["error"].startswith("client_changed: ")
    assert "two Google consents" in out["error"]


def test_connect_passes_ended_through():
    done = {"ok": True, "provider": "google", "grant": "read",
            "grantedScopes": ["s1"], "account": "u@example.com", "ended": ["drafts"]}
    ga, _ = load({"oauth.connect": done})
    assert ga.connect() == done
