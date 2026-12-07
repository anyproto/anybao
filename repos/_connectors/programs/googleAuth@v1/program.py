# ADR-011
"""Google account connection — one consent covers gmail/calendar/drive/sheets.

Supports multiple Google accounts via optional `account` slot names (e.g.
"work", "personal"; omit for the default slot). connect(scopes?, timeout?,
account?) runs Google's consent in the user's browser → {ok, provider,
grantedScopes, account, slot?}. status(account?) → {connected, pending,
scopes, account, expiresAt, accounts?}; accounts() lists connected slots;
disconnect(account?) revokes at Google AND deletes the local grant."""

__any_tool__ = True  # agent-callable (ADR-010 §4)

# The whole token lifecycle is host-side (ADR-011 §6): the broker
# resolves the managed ref below by caching/refreshing access tokens
# and injecting the header at request time. Typed failures arrive as
# EffectError "type: message" — matched by PREFIX here (the static
# connectors' "no secret for credential ref" substring contract does
# not apply to managed refs).

_PROVIDER = "google"
# The OAuth client this connector ships with (ADR-011 §3): a Google
# "Desktop app" client is a PUBLIC client — its id and "secret" are
# bundled, extractable by design, and prove nothing; PKCE + the loopback
# redirect are the protection. Only the refresh token is a secret, and
# it never leaves the host. The host remembers these as non-secret
# metadata rows so refresh keeps working across restarts; a self-hosted
# override is a `connector.oauth.google.client_id` row in Credentials.
_CLIENT_ID = "519847309896-if7o0qblp6dr4d5elr1ibuhkge8c2mc3.apps.googleusercontent.com"
_CLIENT_SECRET = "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"
# ADR-021 §8.1: the managed ref's declared destinations — the Google
# API hosts the family (gmail/calendar/drive/sheets) sends the access
# token to; the token endpoint is host-side and not listed here
__any_credentials__ = [{"ref": "connector.oauth.google",
                        "about": {"label": "Google account (OAuth)",
                                  "hosts": ["www.googleapis.com", "gmail.googleapis.com",
                                            "sheets.googleapis.com", "meet.googleapis.com"]}}]
_CRED = {"ref": "connector.oauth.google", "header": "Authorization", "prefix": "Bearer "}

_READ_SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/drive.metadata.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
]
_DRAFT_SCOPES = [
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
]

_CONFIGURE_HINT = (
    " — this connector ships its own OAuth client, so this means the "
    "runtime is older than the connector or the provider table lacks "
    "google; a self-hosted override is a connector.oauth.google.client_id "
    "row in Credentials in the app."
)


def _acct(account):
    return (account or "").strip().lower()


def cred(account=None):
    """Build the managed credential dict for `account` (None = default slot)."""
    acct = _acct(account)
    if not acct:
        return dict(_CRED)
    return {"ref": f"connector.oauth.google.{acct}",
            "header": "Authorization", "prefix": "Bearer "}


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
    if msg.startswith("invalid_account"):
        return msg + " — pass a short slot like 'work' or 'personal' (letters, digits, '-', '_')."
    return msg


def _call(name, payload):
    try:
        return effect(name, payload)  # noqa: F821 - guest global
    except EffectError as e:  # noqa: F821 - guest global
        return {"ok": False, "error": _friendly(str(e))}


@span("googleAuth.connect", kind="mutator")  # noqa: F821 - guest global
def connect(scopes=None, timeout=None, account=None, drafts=False):
    """Run Google consent → {ok, provider, grantedScopes, account, slot?}.

    Opens the browser on the serve machine and BLOCKS up to `timeout`
    seconds (default 120) — call only from a user-facing turn. On
    consent_timeout the window stays open ~5 min; poll status().
    account: optional slot name (e.g. "work", "personal"); omit for default.
    drafts: pass True to also request host-gated draft scopes (gmail.compose,
    calendar.events) alongside read scopes (default False = read-only).
    scopes: optional list to override the default scopes; Google re-consents
    incrementally, so adding a scope later keeps earlier grants."""
    payload = {"provider": _PROVIDER, "client_id": _CLIENT_ID,
               "client_secret": _CLIENT_SECRET}
    acct = _acct(account)
    if acct:
        payload["account"] = acct
    if drafts:
        merged = list(scopes) if scopes else list(_READ_SCOPES)
        for s in _DRAFT_SCOPES:
            if s not in merged:
                merged.append(s)
        payload["scopes"] = merged
    elif scopes:
        payload["scopes"] = list(scopes)
    if timeout is not None:
        payload["timeout"] = float(timeout)
    return _call("oauth.connect", payload)


@span("googleAuth.status", kind="getter")  # noqa: F821 - guest global
def status(account=None):
    """Connection state → {connected, pending, scopes, account, expiresAt, accounts?}.

    No network: pending=True means a consent window is open right now;
    expiresAt is the cached access token's expiry (null when cold —
    the host refreshes on the next request, that's normal).
    When account is omitted, also returns `accounts`: all connected/pending slots."""
    payload = {"provider": _PROVIDER}
    acct = _acct(account)
    if acct:
        payload["account"] = acct
    return _call("oauth.status", payload)


@span("googleAuth.accounts", kind="getter")  # noqa: F821 - guest global
def accounts():
    """List all connected or pending Google account slots → {ok, accounts}."""
    res = status()
    if res.get("ok") is False:
        return res
    return {"ok": True, "accounts": res.get("accounts") or []}


@span("googleAuth.disconnect", kind="mutator")  # noqa: F821 - guest global
def disconnect(account=None):
    """Revoke the grant at Google + delete it locally → {ok, provider, revoked, slot?}.

    account: optional slot name to disconnect; omit to disconnect default.
    revoked=False means Google's revoke endpoint didn't confirm — the
    local grant is deleted regardless; the user can also revoke at
    https://myaccount.google.com/permissions."""
    payload = {"provider": _PROVIDER}
    acct = _acct(account)
    if acct:
        payload["account"] = acct
    return _call("oauth.disconnect", payload)


def main(args):
    args = args if isinstance(args, dict) else {}
    return status(account=args.get("account"))
