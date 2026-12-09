# ADR-011
"""Google account connection — one consent covers gmail/calendar/drive/sheets.

connect(grant?, timeout?) runs Google's consent in the user's browser
(host-side OAuth — no token ever enters guest code)
→ {ok, provider, grant, grantedScopes, account}. No grant = read
access. grant="drafts" adds Gmail drafts and tentative Calendar events
(a second consent; ask the user first); disable("drafts") removes it.
status() → {connected, pending, scopes, account, expiresAt, grants};
disconnect() revokes at Google AND deletes every grant. Exposes _CRED,
the shared credential ref of the Google family. connect blocks up to
120s — user-facing turns only; after consent_timeout poll status()."""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# The whole token lifecycle is host-side (ADR-011 §6): the broker
# resolves the managed ref below by caching/refreshing access tokens
# and injecting the header at request time. Typed failures arrive as
# EffectError "type: message" — matched by PREFIX here (the static
# connectors' "no secret for credential ref" substring contract does
# not apply to managed refs).

_PROVIDER = "google"
# The OAuth client (ADR-011 §3) is NOT in this source. It is a program
# of the connectors space, `googleOAuthClient@v1`, with two constants,
# CLIENT_ID and CLIENT_SECRET; whoever owns the space plants it there,
# so a fork never ships this project's client. A Google "Desktop app"
# client is a PUBLIC client — its id and "secret" are extractable by
# design and prove nothing; PKCE + the loopback redirect are the
# protection. Only the refresh token is a secret, and it never leaves
# the host. The host remembers the pair it connected with as
# non-secret metadata rows, so refresh works across restarts and with
# no guest call; a space with no client program falls back to those
# rows, and a self-hosted override is a
# `connector.oauth.google.client_id` row in Credentials.
_CLIENT_PROGRAM = "googleOAuthClient@v1"
# ADR-021 §8.1: the managed ref's declared destinations — the Google
# API hosts the family (gmail/calendar/drive/sheets) sends the access
# token to; the token endpoint is host-side and not listed here.
#
# ADR-036 / ADR-011 §12: the grants. Each grant is one consent and one
# token, and `admit` lists the only requests that token rides. The HOST
# checks every request against these rules: one that no rule admits
# gets no token, whoever sends it.
# - `read` is the base grant: GET and HEAD, plus the Gmail batch POST
#   gmailSync reads messages through (the read token cannot write,
#   whatever the batch body says). It holds `drive.readonly` and
#   `meetings.space.readonly` for Meet transcripts: the narrower
#   `drive.meet.readonly` lists the Meet files but cannot export a
#   transcript Doc (ADR-011 §12.1, measured 2026-12-09).
# - `drafts` holds `gmail.compose`, a scope that can also SEND: Google
#   has none for drafts alone. So its rules admit the draft-create POST
#   and nothing else of Gmail — no send, no upload, no update. For
#   Calendar they admit an event with no `attendees`, and a change or a
#   delete only of an event whose id starts with `baodraft`.
__any_credentials__ = [{
    "ref": "connector.oauth.google",
    "about": {"label": "Google account (OAuth)",
              "hosts": ["www.googleapis.com", "gmail.googleapis.com",
                        "sheets.googleapis.com", "meet.googleapis.com"]},
    "grants": [
        {"name": "read",
         "scopes": ["https://www.googleapis.com/auth/gmail.readonly",
                    "https://www.googleapis.com/auth/calendar.readonly",
                    "https://www.googleapis.com/auth/drive.readonly",
                    "https://www.googleapis.com/auth/spreadsheets.readonly",
                    "https://www.googleapis.com/auth/meetings.space.readonly"],
         "admit": [{"methods": ["GET", "HEAD"]},
                   {"methods": ["POST"], "host": "gmail.googleapis.com",
                    "path": "/batch/gmail/v1"}]},
        {"name": "drafts",
         "label": "Create Gmail drafts and tentative Calendar events",
         "scopes": ["https://www.googleapis.com/auth/gmail.compose",
                    "https://www.googleapis.com/auth/calendar.events.owned"],
         "admit": [{"methods": ["POST"], "host": "gmail.googleapis.com",
                    "path": "/gmail/v1/users/me/drafts"},
                   {"methods": ["POST"], "host": "www.googleapis.com",
                    "path": "/calendar/v3/calendars/*/events",
                    "json_forbid": ["attendees"]},
                   {"methods": ["PATCH"], "host": "www.googleapis.com",
                    "path": "/calendar/v3/calendars/*/events/baodraft*",
                    "json_forbid": ["attendees"]},
                   {"methods": ["DELETE"], "host": "www.googleapis.com",
                    "path": "/calendar/v3/calendars/*/events/baodraft*"}]}
    ]}]
_CRED = {"ref": "connector.oauth.google", "header": "Authorization", "prefix": "Bearer "}

_CONFIGURE_HINT = (
    " — the connectors space holds no Google OAuth client (the program "
    "googleOAuthClient@v1, planted by the owner of the space), or the "
    "provider table lacks google; a self-hosted override is a "
    "connector.oauth.google.client_id row in Credentials in the app."
)


def _client():
    """The OAuth client of this connectors space → {client_id,
    client_secret}, or {} when the space holds none: the host then
    uses the pair it already stores, or fails not_configured."""
    try:
        mod = use(_CLIENT_PROGRAM)  # noqa: F821 - guest global
    except Exception:  # noqa: BLE001 - a missing program is the normal miss
        return {}
    client_id = str(getattr(mod, "CLIENT_ID", "") or "")
    if not client_id:
        return {}
    return {"client_id": client_id,
            "client_secret": str(getattr(mod, "CLIENT_SECRET", "") or "")}


def _friendly(msg):
    """Map the host's typed failure prefixes (ADR-011 §5/§6) to
    actionable guidance; unknown types pass through verbatim."""
    if msg.startswith("not_configured"):
        return msg + _CONFIGURE_HINT
    if msg.startswith("consent_timeout"):
        return (msg + " — ask the user to finish the Google consent in their "
                      "browser, then call status(): it flips to connected "
                      "when they do.")
    if msg.startswith(("not_connected", "oauth_reconsent_required")):
        return msg + " — call connect() in a user-facing turn to (re)authorize."
    if msg.startswith("consent_denied"):
        return msg + " — the user declined; call connect() again when they are ready."
    if msg.startswith("grant_required"):
        return (msg + " — bao may not write to this Google account yet. Ask the "
                      'user; when they agree, call googleAuth.connect(grant="drafts") '
                      "in a user-facing turn (a second Google consent), then retry.")
    if msg.startswith("account_mismatch"):
        return msg + " — ask the user to pick the connected account in the consent."
    if msg.startswith("credential_request_refused"):
        return (msg + " — the host does not let bao do this with the Google "
                      "account: it reads, creates Gmail drafts and makes tentative "
                      "events with no guests. It cannot send mail or invite people; "
                      "the user sends a draft themselves.")
    return msg


def _call(name, payload):
    try:
        return effect(name, payload)  # noqa: F821 - guest global
    except EffectError as e:  # noqa: F821 - guest global
        return {"ok": False, "error": _friendly(str(e))}


@span("googleAuth.connect", kind="mutator")  # noqa: F821 - guest global
def connect(grant=None, timeout=None):
    """Run Google consent → {ok, provider, grant, grantedScopes, account}.

    Opens the browser on the serve machine and BLOCKS up to `timeout`
    seconds (default 120) — call only from a user-facing turn. On
    consent_timeout the window stays open ~5 min; poll status().
    grant: None connects the account with read access (gmail, calendar,
    drive, sheets, meet transcripts). "drafts" adds Gmail drafts and
    tentative Calendar events for the connected account: a second consent,
    only after the user agreed. The host picks the scopes of each grant."""
    payload = {"provider": _PROVIDER, **_client()}
    if grant:
        payload["grant"] = str(grant)
    if timeout is not None:
        payload["timeout"] = float(timeout)
    out = _call("oauth.connect", payload)
    if grant and out.get("ok") and out.get("grant") != grant:
        # a runtime older than grants ignores the field and ran the
        # read consent again
        return {"ok": False,
                "error": f"this runtime is older than the {grant!r} grant — update "
                         "the app, then call connect again."}
    return out


@span("googleAuth.disable", kind="mutator")  # noqa: F821 - guest global
def disable(grant):
    """Remove one grant, keep the connection → {ok, provider, grant, revoked}.

    grant: "drafts". Deletes its token on this account; reading keeps
    working. revoked=False is normal for Google: its revoke would end
    the whole connection, so the consent stays listed at
    https://myaccount.google.com/permissions until disconnect()."""
    if not grant or not isinstance(grant, str):
        return {"ok": False, "error": 'grant is required, e.g. "drafts"'}
    return _call("oauth.disconnect", {"provider": _PROVIDER, "grant": grant})


@span("googleAuth.status", kind="getter")  # noqa: F821 - guest global
def status():
    """Connection state → {connected, pending, scopes, account, expiresAt, grants}.

    No network: pending=True means a consent window is open right now;
    expiresAt is the cached access token's expiry (null when cold —
    the host refreshes on the next request, that's normal). grants =
    [{name, scopes}] for each grant that holds a token: "read", and
    "drafts" once the user allowed drafts."""
    return _call("oauth.status", {"provider": _PROVIDER})


@span("googleAuth.disconnect", kind="mutator")  # noqa: F821 - guest global
def disconnect():
    """Revoke at Google + delete every grant locally → {ok, provider, revoked}.

    revoked=False means Google's revoke endpoint didn't confirm — the
    local grants are deleted regardless; the user can also revoke at
    https://myaccount.google.com/permissions."""
    return _call("oauth.disconnect", {"provider": _PROVIDER})


def main(args):
    return status()
