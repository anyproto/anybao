"""programs/googleAuth@v1 through the REAL guest kernel. Pinned here:
the thin wrapping of the oauth.* effects (payload shapes in, envelope
passthrough out), the shared _CRED managed ref the family imports
(anybao ADR-011 §4: full {ref, header, prefix} shape), and the
prefix-matched typed-failure → actionable-message mapping (ADR-011
§5/§6 failure contract; managed refs do NOT use the static
"no secret for credential ref" substring)."""

from connectorenv import connector_kernel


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


def load(routes):
    fake = FakeOauth(routes)
    ga = connector_kernel(effect=fake).use("googleAuth@v1")
    return ga, fake


def test_cred_is_the_managed_google_ref():
    ga, _ = load({})
    assert ga._CRED == {"ref": "connector.oauth.google",
                        "header": "Authorization", "prefix": "Bearer "}


def test_connect_passes_scopes_and_timeout():
    granted = {"ok": True, "provider": "google",
               "grantedScopes": ["s1", "s2"], "account": "u@example.com"}
    ga, fake = load({"oauth.connect": granted})
    out = ga.connect(scopes=["s1", "s2"], timeout=30)
    assert out == granted
    client = {"client_id": ga._CLIENT_ID, "client_secret": ga._CLIENT_SECRET}
    assert client["client_id"] and client["client_secret"]  # bundled, ADR-011 §3
    assert fake.calls == [("oauth.connect", {
        "provider": "google", "scopes": ["s1", "s2"], "timeout": 30.0, **client})]

    out = ga.connect()
    assert out == granted
    assert fake.calls[1] == ("oauth.connect", {"provider": "google", **client})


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
         ("ships its own OAuth client", "Credentials")),
        ("consent_timeout", "consent for google is still pending",
         ("status()",)),
        ("not_connected", "google is not connected",
         ("connect()",)),
        ("oauth_reconsent_required", "refresh token is no longer valid",
         ("connect()",)),
        ("consent_denied", 'the provider reported "access_denied"',
         ("connect()",)),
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


def test_cred_and_multi_account_slots():
    st = {"connected": True, "pending": False, "scopes": ["s1"],
          "account": "work@example.com", "slot": "work",
          "expiresAt": 1785500000.0}
    list_st = {**st, "accounts": [
        {"slot": None, "ref": "connector.oauth.google", "connected": True,
         "pending": False, "account": "me@example.com", "scopes": ["s1"]},
        {"slot": "work", "ref": "connector.oauth.google.work", "connected": True,
         "pending": False, "account": "work@example.com", "scopes": ["s1"]},
    ]}
    ga, fake = load({
        "oauth.connect": {"ok": True, "provider": "google", "slot": "work",
                          "grantedScopes": ["s1"], "account": "work@example.com"},
        "oauth.status": list_st,
        "oauth.disconnect": {"ok": True, "provider": "google", "slot": "work",
                             "revoked": True},
    })
    assert ga.cred() == {"ref": "connector.oauth.google",
                         "header": "Authorization", "prefix": "Bearer "}
    assert ga.cred(" Work ") == {"ref": "connector.oauth.google.work",
                                "header": "Authorization", "prefix": "Bearer "}
    assert ga.connect(account="Work")["slot"] == "work"
    assert fake.calls[0][1]["account"] == "work"
    assert len(ga.accounts()["accounts"]) == 2
    assert ga.status(account="work")["accounts"]
    assert fake.calls[2] == ("oauth.status", {"provider": "google", "account": "work"})
    assert ga.disconnect(account="work")["slot"] == "work"
    assert fake.calls[3] == ("oauth.disconnect", {"provider": "google", "account": "work"})


def test_invalid_account_maps_to_guidance():
    ga, _ = load({"oauth.connect": typed("invalid_account", "invalid oauth account slot")})
    out = ga.connect(account="bad.slot")
    assert out["ok"] is False
    assert "short slot like 'work'" in out["error"]


def test_connect_drafts_opt_in_appends_write_scopes():
    granted = {"ok": True, "provider": "google", "grantedScopes": ["s1"], "account": "u@e.com"}
    ga, fake = load({"oauth.connect": granted})
    ga.connect(drafts=True)
    _, payload = fake.calls[0]
    assert "https://www.googleapis.com/auth/gmail.readonly" in payload["scopes"]
    assert "https://www.googleapis.com/auth/gmail.compose" in payload["scopes"]
    assert "https://www.googleapis.com/auth/calendar.events" in payload["scopes"]

    ga.connect(account="work", drafts=True, scopes=["openid", "email"])
    _, payload2 = fake.calls[1]
    assert payload2["account"] == "work"
    assert payload2["scopes"] == [
        "openid", "email",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/calendar.events",
    ]
