# ADR-011
"""Google accounts — connect one or several; gmail/calendar/drive/sheets.

connect(grant?, timeout?, account?) runs Google's consent in the user's
browser (host-side OAuth — no token enters guest code) → {ok, provider,
grant, grantedScopes, account}. Call it again to add another account
(personal, work). No grant = read access; grant="drafts" adds Gmail
drafts and tentative events (a second consent; ask the user first).
accounts() lists the connected ones; every Google method takes
account="a@b.c", and with none reads the default (set_default).
status(), disable(grant), disconnect(). connect blocks up to 120s —
user-facing turns only; after consent_timeout poll status()."""

__any_tool__ = True  # agent-callable (ADR-010 §4)

import inspect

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
# the host. The host stores the pair a consent ran on with the account
# it connected, after the consent succeeds, and refreshes that account
# with it (ADR-011 §13): a space can change its client, and each
# account stays on its own until the user reconnects it. A space with
# no client program needs the self-hosted override, a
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
# The credential of the default account (ADR-011 §11.3). `cred()` is the
# credential of the account a call is for.
_CRED = {"ref": "connector.oauth.google", "header": "Authorization", "prefix": "Bearer "}

# The account of the public method that is running (set by
# `_for_account`), and whether this runtime knows accounts at all.
_CURRENT = [None]
_ACCOUNTS_KNOWN = [None]
_OLD_RUNTIME = ("this runtime is older than several Google accounts — update the app; "
                "until then, call without `account`.")

_CONFIGURE_HINT = (
    " — the connectors space holds no Google OAuth client (the program "
    "googleOAuthClient@v1, planted by the owner of the space), or the "
    "provider table lacks google; a self-hosted override is a "
    "connector.oauth.google.client_id row in Credentials in the app."
)


def _client():
    """The OAuth client of this connectors space → {client_id,
    client_secret}, or {} when the space holds none: the host then
    uses a self-hosted override, or fails not_configured."""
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
    if msg.startswith("account_required"):
        return (msg + " — if the user did not say which account, ask them; then "
                      'pass account="<address>" (googleAuth.accounts() lists them, '
                      "set_default(account) picks the one calls read with no account).")
    if msg.startswith("client_changed"):
        return (msg + " — bao moved to a new Google app and this account is "
                      "still on the earlier one. Ask the user: it takes two "
                      "Google consents, the reconnect and then the grant.")
    if msg.startswith("consent_busy"):
        return msg + " — ask the user to finish that consent in their browser first."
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


def _address(account):
    """`account` as the host compares it: trimmed, lowercase. None for
    no account. Raises ValueError for anything that is not an address."""
    if account is None or account == "":
        return None
    if not isinstance(account, str) or "@" not in account or " " in account.strip():
        raise ValueError(f"account must be an email address, not {account!r}")
    return account.strip().lower()


def _accounts_known():
    """Does this runtime keep several accounts (ADR-011 §11)? An older
    one ignores `account` and would answer from the one account it has —
    the wrong mailbox, with no error. Asked once per run."""
    if _ACCOUNTS_KNOWN[0] is None:
        st = _call("oauth.status", {"provider": _PROVIDER})
        _ACCOUNTS_KNOWN[0] = "accounts" in st
    return _ACCOUNTS_KNOWN[0]


def _named(payload, account):
    """`payload` with the account a caller named → (payload, error)."""
    try:
        address = _address(account)
    except ValueError as e:
        return payload, {"ok": False, "error": str(e)}
    if address:
        if not _accounts_known():
            return payload, {"ok": False, "error": _OLD_RUNTIME}
        payload["account"] = address
    return payload, None


def cred(account=None):
    """The credential of one account, for `http.*(credential=…)`.

    account: an address; None = the account of the running call, else
    the default account. The host holds the tokens; this is a name."""
    address = _address(account) or _CURRENT[0]
    return dict(_CRED, account=address) if address else _CRED


def _for_account(fn):
    """Decorator of a Google family method that takes a keyword
    `account=None`: while it runs, `cred()` is the credential of that
    account, also in the methods it calls. The result repeats `account`
    when the caller named one. The method body does not read `account`
    itself — one place decides which account a request names."""
    params = inspect.signature(fn)

    def run(*args, **kw):
        try:
            # by keyword or by position: a missed account would read
            # the default one with no error
            given = params.bind_partial(*args, **kw).arguments.get("account")
        except TypeError:
            return fn(*args, **kw)  # the method's own argument error
        try:
            address = _address(given)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if address and not _accounts_known():
            return {"ok": False, "error": _OLD_RUNTIME}
        outer = _CURRENT[0]
        _CURRENT[0] = address or outer
        try:
            out = fn(*args, **kw)
        finally:
            _CURRENT[0] = outer
        if address and isinstance(out, dict):
            out.setdefault("account", address)
        return out
    run.__name__ = fn.__name__
    run.__qualname__ = fn.__qualname__
    run.__doc__ = fn.__doc__
    run.__wrapped__ = fn  # help() shows the method's own signature
    return run


@span("googleAuth.connect", kind="mutator")  # noqa: F821 - guest global
def connect(grant=None, timeout=None, account=None):
    """Run Google consent → {ok, provider, grant, grantedScopes, account}.

    Opens the browser on the serve machine and BLOCKS up to `timeout`
    seconds (default 120) — call only from a user-facing turn. On
    consent_timeout the window stays open ~5 min; poll status().
    Each call can add one more account: the user picks it in the
    browser, and `account` in the result is the one they picked
    (`requested` is set when it is not the one asked for).
    account: the address to preselect. grant: None = read access
    (gmail, calendar, drive, sheets, meet transcripts); "drafts" adds Gmail
    drafts and tentative Calendar events to an account that is already
    connected — a second consent, only after the user agreed.
    `ended` in the result lists grants that this reconnect removed (the
    account moved to bao's new Google app): the user allows them again."""
    payload = {"provider": _PROVIDER, **_client()}
    if grant:
        payload["grant"] = str(grant)
    if timeout is not None:
        payload["timeout"] = float(timeout)
    payload, err = _named(payload, account)
    if err:
        return err
    out = _call("oauth.connect", payload)
    if grant and out.get("ok") and out.get("grant") != grant:
        # a runtime older than grants ignores the field and ran the
        # read consent again
        return {"ok": False,
                "error": f"this runtime is older than the {grant!r} grant — update "
                         "the app, then call connect again."}
    return out


@span("googleAuth.disable", kind="mutator")  # noqa: F821 - guest global
def disable(grant, account=None):
    """Remove one grant, keep the connection → {ok, provider, account, grant, revoked}.

    grant: "drafts". Deletes its token on that account (default: the
    default account); reading keeps working. revoked=False is normal
    for Google: its revoke would end the whole connection, so the
    consent stays listed at https://myaccount.google.com/permissions
    until disconnect()."""
    if not grant or not isinstance(grant, str):
        return {"ok": False, "error": 'grant is required, e.g. "drafts"'}
    payload, err = _named({"provider": _PROVIDER, "grant": grant}, account)
    return err or _call("oauth.disconnect", payload)


@span("googleAuth.status", kind="getter")  # noqa: F821 - guest global
def status(account=None):
    """State of one account → {connected, pending, scopes, account, expiresAt, grants, accounts}.

    account: None = the default account. No network: pending=True
    means a consent window is open right now; expiresAt is the cached
    access token's expiry (null when cold — the host refreshes on the
    next request, that's normal). grants = [{name, scopes}] for each
    grant that holds a token: "read", and "drafts" once the user
    allowed drafts. accounts = every connected account, as accounts()
    returns them. connected=False with a non-empty accounts means
    several accounts and no default: pass `account`."""
    payload, err = _named({"provider": _PROVIDER}, account)
    return err or _mark_reconnect(_call("oauth.status", payload))


def _mark_reconnect(st):
    """`reconnect: True` on each account of a status that is on another
    OAuth client than this space has (ADR-011 §13.6). The account works
    on its own client until the user reconnects it."""
    space = _client().get("client_id")
    for entry in (st.get("accounts") or []) if space else []:
        if entry.get("client") and entry["client"] != space:
            entry["reconnect"] = True
    return st


@span("googleAuth.accounts", kind="getter")  # noqa: F821 - guest global
def accounts():
    """The connected Google accounts → {ok, accounts: [{account, default, scopes, grants}]}.

    account is the address to pass as `account=` to any Google method;
    default marks the one a call with no `account` reads. When more
    than one is connected and the user did not say which, ask them or
    read each. An empty list: nothing is connected — offer connect().
    reconnect=True: the account still works, on an earlier Google app
    of bao — offer connect(account=…) to move it; drafts must then be
    allowed again."""
    st = _mark_reconnect(_call("oauth.status", {"provider": _PROVIDER}))
    if st.get("ok") is False:
        return st
    if "accounts" in st:
        return {"ok": True, "accounts": st["accounts"]}
    # a runtime older than several accounts: the one it has, if any
    one = {"account": st.get("account"), "default": True,
           "scopes": st.get("scopes"), "grants": st.get("grants") or []}
    return {"ok": True, "accounts": [one] if st.get("connected") else []}


@span("googleAuth.set_default", kind="mutator")  # noqa: F821 - guest global
def set_default(account):
    """Choose the account that calls with no `account` read → {ok, provider, account}.

    account: the address of a connected account (see accounts()). Only
    when the user asks: every sync and every call with no `account`
    follows it."""
    payload, err = _named({"provider": _PROVIDER}, account)
    if err:
        return err
    if "account" not in payload:
        return {"ok": False, "error": "account is required: the address of a connected account"}
    return _call("oauth.set_default", payload)


@span("googleAuth.disconnect", kind="mutator")  # noqa: F821 - guest global
def disconnect(account=None):
    """Revoke one account at Google + delete its grants → {ok, provider, account, revoked}.

    account: required when more than one is connected (the error
    lists them). revoked=False means Google's revoke endpoint didn't
    confirm — the local grants are deleted regardless; the user can
    also revoke at https://myaccount.google.com/permissions."""
    payload, err = _named({"provider": _PROVIDER}, account)
    return err or _call("oauth.disconnect", payload)


def main(args):
    return status()
