# ADR-011: OAuth credentials — host-held tokens, `oauth.*` effects, provider descriptors

Status: **Accepted** (2026-07-31; amended in review — open questions
resolved, §4 host binding deferred). §14 (accepted 2026-12-17) corrects
§6, §8 and §11 to §13: read its table in §14.9 beside them
Date: 2026-07-30
Builds on: ADR-002 (effect boundary — credential injection is a
boundary fact, §Design rationale "Secrets"), ADR-006 §3 (secrets on the derived object —
account-scoped since ADR-021 §4 was amended, 2026-08-26), ADR-008 §1–2 (credential refs beyond
the LLM key; the http redirect surface), ADR-009 §6 (lib mode);
`docs/config-secrets.md` (seed/rotate/revoke + the guest read-guard)

## Context

Six token connectors ship (`repos/_connectors`: linear, github,
granola, attio, figma, intercom). The Google family — gmail,
googleCalendar, googleDrive, googleSheets, plus the shared googleAuth
layer — is the one block that never landed, because a static key is
not how Google authenticates: the credential is *minted by a user
consent flow* and *expires hourly*, so acquisition and renewal are
themselves side effects. Today's boundary has neither.

**Source material, not contract.** bobrik-watch shipped a working
version (`internal/anyrt/oauth.go` + `googleAuth@v1.js` on
`feat/bobrik-connectors` in `~/any/any`): a provider-agnostic
`oauthFlow` host fn doing authorization-code + PKCE over a loopback
redirect, returning `{accessToken, refreshToken, …}` **to the guest**,
which then stored the refresh token in guest-readable config, cached
the access token in guest memory, refreshed it with a plain `fetch`,
and set `Authorization: Bearer …` itself.

That shape is unportable here, and the reason is the whole point of
this ADR: **an OAuth token is a secret**, and under ADR-002/006/008
secrets never enter guest memory, guest-readable config, or the trace
— they are named by ref and injected host-side after recording. The
bobrik design violates all three. What survives verbatim is its
*protocol* work (PKCE S256, `state`, loopback redirect, the Google
scope union); what changes is *custody*.

The mechanics needed on the storage side already exist and need no
extension: the `agent_secrets` dataset takes an **open ref set** with
account-scoped values (the row's synced `value`, E2E-encrypted by
any-sync — ADR-021 §4, amended 2026-08-26), hard-seed rotation, empty-value
revoke, and a guest read-guard (`docs/config-secrets.md`).

Second forcing function: **remote instances.** The desktop case (serve
and human on one machine) is solvable with a loopback listener, but the
target is authorizing an `anyrt` running elsewhere, where no browser
exists next to the process. That is a *transport* problem, not a
protocol problem, and this ADR fixes the seam so the remote transport
is an added implementation, not a redesign.

## Decision

### 1. Custody rule (the invariant everything else serves)

**No OAuth token — access, refresh, or authorization code — is ever
returned to guest code, written to a synced field, or recorded in a
trace.** The host acquires, stores, renews, injects, and revokes.
Guest code names a ref and reads statuses.

Corollary, and the reason this is stated first: the guest **also never
receives the consent URL**. It carries `client_id`/`state`/
`code_challenge` — not secrets, but handing URL delivery to the model
makes the phishing surface model-writable (a cell could relay a
lookalike URL into the chat). The host delivers consent to the human
(§5); the guest learns only that consent is pending.

### 2. Provider descriptors: genericity as data

A host-side table, `runtime/src/oauth_providers.json`, embedded with
`include_str!`. The mechanism matches `config_defaults.json`
(ADR-006 §3) but **not** its destination: defaults merge into
guest-readable config, this table never does. Keyed by provider id:

```json
"google": {
  "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth",
  "token_url":     "https://oauth2.googleapis.com/token",
  "revoke_url":    "https://oauth2.googleapis.com/revoke",
  "auth_params":   {"access_type": "offline", "prompt": "consent",
                    "include_granted_scopes": "true"},
  "default_scopes": ["openid", "email", "…/gmail.readonly", "…"],
  "rotates_refresh_token": false,
  "client_auth": "post_body"
}
```

Adding Microsoft/Notion/Slack later is a table row, not code. The
table is **host-only data** — embedded in the binary, never
merged into guest-readable config; `default_scopes` is the consent
default when the guest passes none. Injection metadata and destination
allowlists are deliberately *not* here — they belong to the deferred
host-binding design (§4).

PKCE S256 is unconditional for every provider. No descriptor flag
disables it; a provider that cannot accept a `code_challenge` ignores
it harmlessly.

### 3. Managed credential refs (amends ADR-008 §1)

A ref is now one of two kinds, distinguished by the ref namespace, not
by a new store:

- **static** — `connector.key.<name>`, `llm.key.<provider>`: today's
  behavior, a stored string injected as-is.
- **managed OAuth** — `connector.oauth.<provider>`: not a stored
  string at all but a *handle* to a provider descriptor plus these
  records in `agent_secrets` (open ref set, so zero
  runtime change to store them):
  - `connector.oauth.<provider>.refresh` — the refresh token. The
    crown jewel: durable, offline, equals standing scoped account
    access. Account-scoped (the row's synced `value`, reaching every
    device of the account), never guest-readable.
  - `connector.oauth.<provider>.client_id` /
    `.client_secret` — seeded through the ordinary `.connectors.env`
    path. Bring-your-own client (Google Cloud Console → Credentials →
    OAuth client → **Desktop app**). The "secret" of a desktop client
    is a public-client secret: it is shipped to users and proves
    nothing; PKCE is the actual protection. It is stored as a secret
    anyway (no reason to leak it) but MUST NOT be treated as an
    authentication factor in any decision here.
  - `.granted_scopes` / `.account` — non-secret grant metadata, synced
    `value` (they are useful in the UI and carry no authority).

Access tokens are held **only in host memory** — the managed OAuth
state shared across runs, keyed by ref, with expiry. (Shared, not
per-run: Google caps live tokens per client per account, and a
per-run cache would mint one per conversation/cron run.) They are
short-lived by construction; persisting them buys a few minutes of
warm start against a durable at-rest secret. Not worth it.

**Amended 2026-09-27 (ADR-021 §4, amended 2026-08-26):** secret values are
account-scoped, not device-local — the refresh token is the synced `value` of
its `agent_secrets` row, E2E-encrypted by any-sync and readable by every
device of the account (ADR-006 §3: "there is no device-local tier"). A grant
made through any device's serve is live on all of them; consent location
matters only for where the browser and the redirect receiver run (§5.1). The
"device-local" wording elsewhere in this ADR predates that amendment and is
corrected in place.

**Amended 2026-12-09: the OAuth client is a program of the connectors
space, not a constant in the connector.** *The program form of this
amendment is replaced by §3a, before any release: the client is an
object, written by `anyrt deploy` and read through `any@v1`. The
reasons below stand.* `googleAuth@v1` had the
client id and secret of its Desktop client as two literals. That is
the wrong home: every fork ships this project's client, and a change
of the client is a change of the source. The pair now lives in the
connectors space as the program `googleOAuthClient@v1`, with two
constants, `CLIENT_ID` and `CLIENT_SECRET`. No file in git holds it.

- **Who plants it.** The owner of a connectors space, with
  `anyrt deploy --source <a folder outside git> --target connectors`.
  A deploy never deletes a program that its source folder lacks, so
  the repo deploy leaves the planted program alone. Each space (stable,
  nightly, a test copy, a fork) holds its own client.
- **Who reads it.** `googleAuth.connect()` reads the program with
  `use()` and passes the pair to `oauth.connect`, as it passed the
  literals. A space with no such program passes no pair: the host uses
  the pair it stores from an earlier connect, else a seeded
  `.client_id` row (the self-hosted override), else `not_configured`.
- **Nothing else changes.** The pair is still a public-client pair
  that proves nothing. The host still stores the pair it connected
  with as metadata rows and refreshes with those.
- **Not in this amendment: the switch of a connected account to a new
  client.** The host stores the passed pair when `connect` starts,
  before the consent completes. A refresh token works only with the
  client that minted it. So a consent that the user cancels, and a
  second grant made after the client changed, both leave a stored
  token under the wrong client. The rule that fixes it (the pair is
  stored only after a successful exchange; a grant never changes the
  client of its account) is §13. Until a runtime with §13 ships, a
  space whose users are connected must not get a different client.

#### 3a. The OAuth client is an object of the connectors space (accepted 2026-12-09)

Replaces the program form of the amendment above. The program form is
on `main` and in no release; only the staging space holds a planted
program. The pair is data, so it is stored as data: one object with two
values, not a program with two constants.

**3a.1 Shape**

| | |
|---|---|
| Type | xKey `oauth_client`, name "OAuth Client". A plain user type, declared by the writer (3a.2). |
| Properties | `provider`, `client_id`, `client_secret`. All strings, none a search target (`index: none`, as the `program` properties). |
| Object | One per provider. `provider` is the provider name of the managed ref (`google` for `connector.oauth.google`). `any.name` = `<provider> OAuth client`. |

Each connectors space (stable, nightly, a test copy, a fork) holds its
own object. No file in git holds the pair.

**3a.2 Who writes it: `anyrt deploy`**

A deploy source folder gets a fourth kind beside `programs/`, `skills/`
and `README.md`:

```
<a folder outside git>/
└── oauth-clients/
    └── google.json      the file name is the provider
```

- The file is the client file that the Google console downloads
  (`{"installed": {"client_id": …, "client_secret": …}}`), or the flat
  form `{"client_id": …, "client_secret": …}`.
- Deploy ensures the type (it creates only the missing pieces), then
  finds the object by `provider`. No object: create. Equal values:
  `unchanged`, no write. Other values: update the same object.
- The command is the one the program form used:
  `anyrt deploy --source <folder> --target connectors`, through the
  server of the account that owns the space.
- The repo deploy from `repos/_connectors` has no `oauth-clients/`
  folder, and a deploy deletes nothing, so it leaves the object alone.
  A test fails when a folder under `repos/` holds `oauth-clients/`.

Only the owner's `anyrt` needs this change. A user's runtime gets
nothing new.

**3a.3 Who reads it: `googleAuth@v1`**

`_client()` reads the object instead of `use("googleOAuthClient@v1")`:

1. Get the id of the connectors space: `runtime.get overlays.aliases`,
   key `connectors`.
2. Read the `oauth_client` objects of that space through `any@v1`.
3. Take the object whose `provider` is `google`. Return
   `{client_id, client_secret}`.

The result is kept for the run, so one run reads the space once.
`googleAuth` loads `agent:any@v1` inside `_client()`, not at import:
the other Google connectors load `googleAuth` at import and must not
pay for it.

| Case | `_client()` returns | Then |
|---|---|---|
| No `connectors` alias, no type, no object, empty `client_id` | `{}` | The host uses the seeded client, else `not_configured` (§13.1). As the missing program today. |
| The read fails | `{}` | Same. The server is local; a failed read is rare, and the next run reads again. |
| Several objects for one provider | The oldest (`createdAt`, then id) | Deploy never creates a second; a hand-made duplicate cannot take over. |
| The device has `googleAuth` but the object has not synced yet | `{}` | `not_configured` until the space syncs. A later run works. |

**3a.4 The message when no client is found**

Today the `not_configured` hint names the missing program and the
override rows. It does not say how to get a client. Someone who runs
their own space, or wants their own Google app, cannot act on it.

`googleAuth` answers `not_configured` with three parts:

1. **What is missing, exactly.** `_client()` keeps the reason of its
   miss: no connectors space is wired, the space has no `oauth_client`
   object for `google`, or the read failed. The message states it, with
   the space id.
2. **How to create the Google app.** Short steps, in the message, so
   bao can relay them with no further call:
   - Create a project in the Google Cloud console.
   - Enable the APIs that bao calls: Gmail, Calendar, Drive, Sheets,
     Meet.
   - Set up the consent screen and add the scopes. The message lists
     them from the grants declaration (§12.1), so the list cannot go
     stale.
   - While the app is in "Testing", add each account as a test user.
   - Create an OAuth client of type "Desktop app". Download its file.
3. **Where to put the pair.** Two ways, one line each:
   - The owner of a connectors space: `oauth-clients/google.json` and
     `anyrt deploy` (3a.2). It serves every user of the space.
   - Someone who runs their own `anyrt serve`: the lines
     `connector.oauth.google.client_id=…` and `.client_secret=…` in the
     `.connectors.env` beside the config file (the override, unchanged).
     The released app has no screen that takes these two rows, so the
     message names no such screen.

The connectors README carries the same steps in full, for the owner
who reads the repo. The message is the short form; the README is the
reference.

When the space does hold a client and the host still answers
`not_configured`, the cause is elsewhere (the runtime has no `google`
provider, or the account has no client). The message then says to
update the app and connect again, and gives no setup steps.

Not in the message: the pair itself, and any step that depends on the
state of this project's own Google app.

**3a.5 What does not change**

- §13, all of it. `googleAuth` passes the same pair in the same wire
  form to `oauth.connect`, and compares the same `client_id` for the
  `reconnect` mark.
- The self-hosted override (`connector.oauth.google.client_id` /
  `.client_secret` rows).
- The pair is a public-client pair that proves nothing. Every member of
  the connectors space can read the object, as they could read the
  program. The read result is in the trace, as the `oauth.connect`
  payload is (§13.9, decided).

**3a.6 What goes away**

- The program `googleOAuthClient@v1` and the `_CLIENT_PROGRAM` constant.
- The planted program in the staging space: its owner deletes it by
  hand (deploy has no delete). Nothing reads it after this change.

**3a.7 Alternatives**

| Alternative | Why not |
|---|---|
| Keep the program | No new mechanism, but data sits in code, and the space lists a program that is none. |
| The host reads the object; the connector passes no pair | A runtime change and a new wire form for no gain to the user. §13 keeps the connector as the source of the space client. |
| A new `anyrt` command, or a script, for the write | Deploy already resolves the target space and writes through the owner server. A second tool repeats that. |
| One generic settings object (key and value records) | It has one user today. `oauth_client` with a `provider` property already serves every OAuth provider. |

**3a.8 Rollout**

One change: this section, the `oauth-clients/` kind in deploy,
`googleAuth._client()`, their tests, the connectors README. It lands
before the bao release after 0.14.1, so no released `googleAuth` reads
the program form. The owner writes the object into a channel's space
before that channel's first release with the new `googleAuth`. Writing
it early is safe: an older `googleAuth` does not read it.

**3a.9 Decided in the review**

1. The writer is `anyrt deploy` with `oauth-clients/`, not a command of
   its own.
2. Several objects for one provider: the oldest wins.
3. The type is listed, as `program` is. any-ui hides the repo spaces by
   name, so today no user sees the object there.
4. The setup steps live in the `not_configured` message, not in a skill.

### 4. Host binding deferred; guest shape stays `{ref, header, prefix}` (resolves review Q4)

**Amended 2026-09-08 (ADR-027 §2):** the broker's guest-read guard keys on the secrets store's COLLECTION — every space's is `<typeId>_agent_secrets`, so the `_agent_secrets` suffix is the invariant — plus the secrets object id as before.

**Amended 2026-11-11 (ADR-021 §7.1):** the guard looks for the store's identifiers — object id, collection name, type id — in the whole request (every url form, every body string, `json` and text `body` alike), not in named keys.

**Amended 2026-11-12 (ADR-021 §7.1):** an identifier is not a secret. The guard refuses a request that ADDRESSES the secrets object — its id in the url, or as the body `objectId`. A request that only carries the id as data passes, and so does one that names the secrets collection or type.

**Amended 2026-09-14 (ADR-021 §7/§8):** the deferral ends — host binding is enforced at hop zero from the row's `hosts`, whose source is the deployed module's `__any_credentials__` (declared refs) or the first creation of a `local.key.*` row (open refs). "Raw secrets, no host checks" below describes the interim, not the contract.

Today a guest payload carries `{ref, header, prefix}` and the broker
injects wherever the guest says — any cell can send any secret to any
host in any header, the filed gap (`broker.rs` `sys_http`, dev-space
task "easy UI to insert initial secrets" § Security). The draft closed
it here as a precondition; review (2026-07-31) resolved it the other
way. The `.connectors.env` seeding path is a deliberate **UX
stopgap**, and per-secret destination metadata belongs to the *proper
secret-entry flow* that will replace it: each secret ships with its
host/scope restrictions (most likely bundled with its connector), the
human double-checks the scope at entry, and the design must also cover
the flow where the agent authors a new connector for the user. That
design lives in the "easy UI to insert initial secrets" task — not
here.

Until it lands: **raw secrets, no host checks.** The six existing
connectors are untouched, and a managed OAuth ref uses the *identical*
guest shape — `{ref: "connector.oauth.google", header:
"Authorization", prefix: "Bearer "}` — the only difference being how
the broker resolves the value (§6).

What custody still guarantees despite the open gap: the **refresh
token — the durable secret — is never injectable.** Managed sub-refs
(`connector.oauth.google.refresh`) are not provider handles, so naming
one in a credential is a typed error, and the OAuth sub-ref values are
drained out of the broker's static secret map entirely (§6). What the
gap exposes for OAuth is only the in-flight access token, bounded by
its ~1h life.

**Amended 2026-08-02 (E8): the redirect half no longer waits for the
binding design.** ureq 2.12.1 (verified 2026-07-31) made it two live
bugs, not a future concern: the client's redirect strip list is by
header NAME (`authorization`, `cookie`, `content-length`), so any
*other* header a guest names (`X-Figma-Token`, `x-goog-api-key`) is
replayed verbatim at whatever host answers 3xx — attacker-chosen or
not — while `authorization` is stripped on **every** redirect
including same-host, silently 401ing a legitimate Bearer follow. The
broker now owns the follow decision for credentialed requests
(`sys_http`):

- No `redirects` in the payload → **manual** (`redirects=0`): the 3xx
  and its `location` come back as data — the ADR-008 §2 shape, no new
  surface.
- An explicit `redirects` count follows **same-origin only** (scheme +
  host + port), the credential re-attached host-side per hop;
  301/302/303 downgrade a non-GET/HEAD hop to a bare GET, 307/308
  re-send the body. A cross-origin 3xx is returned as data, never
  followed, and every hop passes the secrets read-guard.
- Uncredentialed requests keep the client's own policy (default
  follow, limit 5) — unchanged.

**Amended 2026-11-11 (ADR-008 §2): the follow moved into the kernel.**
The host sends one request per http effect and never follows, with or
without a credential. The rules above hold unchanged — manual by
default, an explicit count, same-origin only — and the kernel's `http`
facade applies them: each hop is a new credentialed effect, so the
host injects the header and checks the ref's binding per hop.
Uncredentialed requests follow the same way (default 5).

Host *binding* — which hosts a ref may be named for at hop zero —
stays deferred to the secret-entry-flow design above (E7).

### 5. `oauth.connect` — consent as an effect that returns no tokens

New effects — broker match arms like every syscall (the `@effect`
decorator of earlier ADR drafts is spec notation, not shipped code;
there is no `redact=` machinery — redaction is structural, §9). `cap`
defaults to the effect name, so `oauth.*` grants work through the
existing prefix match with no capability code:

| effect             | kind   | contract                                                        |
|--------------------|--------|-----------------------------------------------------------------|
| `oauth.connect`    | mutate | `{provider, scopes?, timeout?}` → consent; returns no tokens    |
| `oauth.status`     | read   | `{connected, pending, scopes, account, expiresAt}`; no network  |
| `oauth.disconnect` | mutate | provider revoke + local delete                                  |
| `oauth.refresh`    | mutate | **host-emitted only** (§6); direct guest call → typed `host_only` failure |

`oauth.connect` returns **`{ok, provider, grantedScopes, account}`** —
no token material, ever. Internally it: binds the redirect receiver →
generates `code_verifier`/`code_challenge` (S256) and `state` → builds
the consent URL → hands it to the human over a **transport** (§5.1) →
receives the code, checking `state` by exact match → exchanges the
code at the token endpoint host-side over TLS → writes the refresh
token to its `agent_secrets` row → caches the access token in memory.

**Blocking (resolves review Q3):** `connect` blocks for
`min(timeout | 120s, 300s)` while the human clicks. On timeout it
fails typed `consent_timeout` — but the receiver keeps running to the
end of its fixed **5-minute window**: slow consent (2FA, an account
chooser) is the *common* case, and killing the listener at 120s turns
it into a dead-end browser error plus a full re-consent for zero
security gain — the window, the single-use receiver, `state`, and
PKCE are the actual bounds. Late completion lands host-side; the
guest observes it by polling `oauth.status` (hence `pending` in its
shape). A concurrent `connect` for the same provider **joins** the
pending flow rather than spawning a second receiver. The receiver is
single-use, torn down on completion, `state` mismatch, or window
expiry. A non-blocking variant (completion as a mailbox/trigger
event) is a dev-space exploration task, not this ADR.

Failure modes are typed and actionable, not strings to grep:
`not_configured` (missing `.client_id`/`.client_secret` — the message
names the `.connectors.env` keys to seed), `consent_denied`,
`consent_timeout`, `state_mismatch`, `token_exchange_failed`,
`no_refresh_token` (the provider returned none — for Google this
means `access_type=offline`/`prompt=consent` were lost, which is a
descriptor bug worth naming loudly rather than failing an hour
later).

#### 5.1 Consent transports (the remote-ready seam)

The host trait is `ConsentTransport`: given a consent URL, deliver it
to the human and yield an authorization code (+ the redirect URI used,
which must match what the exchange sends).

**Local and remote are the same flow — only the listener moves.** A
remote `anyrt` is still operated from an app; the app is simply not on
the serve's machine. So both transports run the identical RFC 8252
native-app pattern (system browser + loopback receiver on the human's
machine), and the only variable is *whose* 127.0.0.1 hosts the
receiver and how the code gets back. There is no second protocol to
design for remote, and no protocol difference to security-review
twice.

Two invariants hold across every transport, and they are what make the
seam safe rather than merely convenient:

- **`code_verifier` and `state` are generated by, and never leave, the
  machine that performs the token exchange** (the serve). A transport
  carries the *code* back, nothing else. Shipping the verifier
  alongside the code would void PKCE on exactly the hop it exists to
  protect — both halves in one message is the same as no PKCE.
- **The serve never accepts tokens from a transport.** A transport
  that did its own exchange would have to send back a refresh token —
  trading a single-use, minutes-lived secret for a durable one. The
  exchange stays host-side, always.

- **A. Loopback (this ADR implements).** Listener on
  `127.0.0.1:<ephemeral>`; redirect URI
  `http://127.0.0.1:<port>/oauth/callback`, which Google special-cases
  for Desktop clients so any port matches (RFC 8252). The URL reaches
  the browser by, in order: the embedder's consent hook in lib mode
  (`ConfigBuilder::consent_hook` — a new ADR-009 §6 surface; any-ui
  opens it, because the serve may be a headless daemon and the *app*
  is what owns a browser session); else the system browser via the
  host (`open` on macOS, `rundll32 url.dll,FileProtocolHandler` on
  Windows, `xdg-open` elsewhere; no new crate); else stderr, which is the
  CLI's honest path. Bind
  before issuing the URL — a URL whose receiver isn't listening
  produces a dead-end consent. Serve already runs a `tiny_http`
  loopback control API (port 7010); the callback receiver is its
  sibling, but stays a **separate ephemeral listener** — the control
  port is long-lived and shouldn't accept OAuth callbacks outside a
  flow window.

  **Amended 2026-11-23 (the return to the app):** when consent ends,
  granted or denied, the receiver answers the browser with a page
  ("consent received" — token exchange has not run yet and may still
  fail — or "authorization was denied"). In lib mode the embedder may
  name a return URL (`ConfigBuilder::oauth_return_url` /
  `Config::oauth_return_url`, a further ADR-009 §6 surface; any-ui
  passes its build's own deep-link scheme, `any://` or `any-nightly://`):
  the page sends the browser there, so the OS brings the app forward
  instead of leaving the human on a dead tab, and keeps a link for a
  browser that asks before opening an app. The URL is the embedder's,
  never the request's — a redirect target taken from the callback
  would be an open redirect. Without a non-empty URL the page stays
  plain text ("you can close this tab"), the CLI's path.
- **B. Delegated (designed here, not built).** For a remote `anyrt`:
  the human isn't at the serve machine, so the *receiver* moves to the
  client — transport A's listener, relocated. The host emits a request
  over the message channel the "easy UI to insert initial secrets"
  task specifies — the chat message's `agent` field, the one channel
  every client sees (desktop and mobile alike), rather than a
  desktop-only command channel. Three hops, and the shape is forced by
  the invariants above:
  1. serve → client: `{kind: "oauth", provider, scopes}`.
  2. client → serve: the `redirect_uri` it has **already bound** on
     its own loopback. The port belongs to the client's machine, and
     the exchange must present the same URI the authorize request
     carried — hence a handshake rather than one message. A fixed
     client port (with an ephemeral fallback) collapses this hop, at
     the cost of a port the client must be able to claim.
  3. serve → client: the consent URL (challenge + `state` built
     serve-side); client opens the system browser, captures the
     redirect, returns **only `{code, state}`**.

  The serve exchanges the code with the verifier that never left it.
  **Why the code and not tokens:** an intercepted authorization code
  is single-use and dies in minutes; an intercepted refresh token is
  durable account access. The write path needs exactly the trust level
  secret insertion needs — no more — and the exposure window is orders
  of magnitude smaller.
  Prerequisite (upstream, not this ADR): the `agent` field on chat
  messages does not exist yet. Specify it verb-extensible —
  `agent.request {kind: "secret" | "oauth", …}` — so this is a second
  verb on shipped plumbing rather than new plumbing.
- **Device authorization grant (RFC 8628) is rejected as the remote
  backbone**, and the reason is recorded so nobody re-proposes it:
  Google restricts the device flow to a small scope list (profile,
  `drive.file`, YouTube-family) — gmail and calendar are not on it —
  and the `oob` copy-paste redirect was removed in 2022. It stays
  available as a per-descriptor option for providers that allow real
  scopes on it.
- **C. CLI (trivial, follows from A).** `anyrt oauth connect
  <provider> [--remote <control-addr>]` runs transport A locally and
  ships the resulting code to a remote serve's control API — the
  no-client fallback for headless boxes.

**Unattended consent does not exist, and no transport will produce
it.** A human must approve once, in a browser, at the provider —
that is what the grant *is*. Everything after that first approval is
unattended (§6 refreshes forever, until revoke / the Testing-status
7-day cap / ~6-month idle), which is what makes a remote agent
practical. The genuine "server OAuth" — a service account with a
signed JWT and no user — is a different product: it reaches only
resources the service account itself owns, or a Workspace domain via
admin-granted domain-wide delegation. It cannot reach a personal
Gmail or Drive, so it is not a shortcut around consent for this use
case. Out of scope; revisit only if a Workspace-tenant deployment
becomes a target.

### 6. Renewal happens inside the boundary, at injection time

When `sys_http` resolves a managed ref: if the cached access token
outlives a safety margin (120s), inject it; otherwise perform the
`refresh_token` exchange host-side, then inject. Rules:

- **Single-flight per ref.** Concurrent cells (and `batch`) must not
  stampede the token endpoint — one refresh, others await it. Google
  caps live tokens per client per account (~50) and a stampede burns
  that budget.
- **Rotation-safe persist.** Providers with
  `rotates_refresh_token: true` invalidate the old token on use;
  persist the new one **before** the new access token is used, or a
  crash between the two bricks the connection.
- **Recorded as its own effect record** — `oauth.refresh`, sequenced
  before the http record that triggered it, stamped
  `meta.hosted: true` + `meta.credential: {ref}` (the batch
  precedent, ADR-002 §Resolved Q3: the host may emit additional
  records within one crossing). Host-emitted records skip the
  capability gate — the guest asked for the http cap; the refresh is
  the host's implementation detail, and a guest lacking
  `oauth.refresh` must not be able to break credentialed http. Output
  is `{ok, expiresAt, scope, rotated}` — no token material. If it
  isn't in the trace it didn't happen; this is the one
  nondeterministic step that would otherwise hide inside an http call.
- **Replay never needs a secret.** Both records replay from the
  trace; no exchange, no store read. One mechanism makes this true:
  host-emitted records precede the guest record that triggered them,
  so the strict replay cursor drains `meta.hosted` records ahead of
  the expected guest record instead of diverging on them. (The
  pre-existing `batch` records have the same trace shape and today's
  cursor does *not* drain them — a filed bug, fixed separately.)
- **The OAuth sub-ref values live outside the broker's static secret
  map.** At bootstrap every `connector.oauth.*` entry is drained into
  the managed state, so per-run secret snapshots never contain a
  refresh token and the static injection path structurally cannot
  leak one (§4).
- **`invalid_grant` is a lifecycle event, not a bug.** Refresh tokens
  die from user revocation, password change (gmail scopes), ~6 months
  idle, per-client limits, and — the one that bites during
  development — **7 days when the Google consent screen is in Testing
  status**. Publishing the app (even unverified) lifts that. The
  broker maps it to a typed `oauth_reconsent_required` failure whose
  message says to re-run connect, and drops the dead refresh token.

### 7. Guest surface: `googleAuth@v1` and the family

In `repos/_connectors`, matching the existing connector conventions
(ADR-010 docstrings, `@span` per method, `{ok, …}` / actionable
`{ok: false, error}`):

- `googleAuth@v1` — `connect(scopes?, timeout?)`, `status()`,
  `disconnect()`, thin wrappers over the effects (the raw `effect()`
  guest global — no kernel change), plus the shared
  `_CRED = {"ref": "connector.oauth.google", "header":
  "Authorization", "prefix": "Bearer "}` the family imports (§4:
  today's full shape). It holds **no** token logic — the bobrik
  module's `refresh()`, `token()`, `authedFetch()` all evaporate into
  §6. Its docstring notes `connect` is for user-facing turns only (it
  blocks up to 120s — never call it from cron programs).
- gmail / googleCalendar / googleDrive / googleSheets — ordinary
  read-only REST connectors passing `credential=_CRED`, structurally
  identical to github@v1. Ported from the bobrik branch for endpoint
  shapes and field trimming (C1: trim, don't rename), not for auth.
- **Calendar selection (2026-10-25, PRO-1919).**
  `googleCalendar@v1.list_calendars()` retains Google's `selected` and
  `hidden` booleans, both false when omitted, alongside calendar
  identity and access metadata. The connector keeps every calendar
  returned by Google; consumers such as Meetings decide which ones
  to use. This preserves the user's selection without changing the
  general calendar-discovery surface. Google defines these flags in
  its [CalendarList contract](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList).
- **Not-connected error contract.** The six static connectors keep
  string-matching `"no secret for credential ref"` — that message
  stays byte-identical. The Google family prefix-matches the typed
  failures from §5/§6 on the flattened `EffectError` string
  (`"not_connected: …"`, `"oauth_reconsent_required: …"`,
  `"not_configured: …"`, `"consent_timeout: …"`), each mapping to a
  connector message that says what to do — the same standard as
  github's not-connected text, pointing at `googleAuth.connect()`
  instead of the .env import sentence.

**One credential per provider account, not per connector.** A single
`connector.oauth.google` consent covers the scope union of every
installed Google connector, with `include_granted_scopes=true` for
incremental re-consent when a new one needs more. Per-connector Google
credentials would multiply consents and refresh-token lifecycle for
zero isolation gain — they would all be the same Google account.

Scope tiering matters operationally: the default union stays in
Google's *sensitive* tier (gmail.readonly, calendar.readonly,
drive.metadata.readonly, spreadsheets.readonly) and out of the
*restricted* tier (full `drive.readonly`), which additionally requires
a CASA security assessment. A BYO client in Testing mode is unaffected
by verification, but the tiering decides what a shared published
client could ever ask for.

### 8. Revoke, rotate, and the store

- `oauth.disconnect(provider)` POSTs the provider's revoke endpoint
  **and** deletes the refresh token's row value. Provider-side revoke
  is the part that actually ends access; local delete alone leaves a
  live grant on the account.
- The existing hard-seed revoke path works unchanged as the blunt
  instrument: an empty value for `connector.oauth.google.refresh` in
  `.connectors.env` deletes the stored token at next serve start
  (`docs/config-secrets.md`). It does **not** revoke provider-side —
  document that difference where it's read.
- A refresh token may also be seeded by hand through the same file
  (migration from another install, or a CI-injected demo build). The
  open ref set makes this free.

### 9. Trace, redaction, and the read-guard

- `oauth.connect` records `{provider, scopesRequested}` in, and
  `{ok, grantedScopes, account}` out. **Redaction is structural, and
  that is the whole mechanism**: there is no `redact=` machinery in
  the runtime — the consent URL, `state`, `code_verifier`,
  authorization code, and every token are simply never placed in any
  effect payload, output, or record; they live only in host memory
  and the flow thread. (Same principle that keeps static secrets out
  of traces today: the credential value is resolved after the
  canonical input is recorded.)
- The `agent_secrets` read-guard already refuses guest http that
  targets the secrets dataset or object; the new refs live there, so
  they inherit it with no change.
- `config.get` refuses secret keys. Static refs are refused by
  presence in the secret map (unseeded falls through to "no config
  value" — nothing to leak); the `connector.oauth.*` namespace is
  refused **wholesale**, because its values live in the managed state,
  never in that map (§6's drain), so presence could not cover them.

### 10. Phasing

One topic = one commit; the ADR is accepted before any code lands.

1. This amendment + the dev-space task updates (no code).
2. §2/§3/§6 — descriptors, managed refs, refresh-at-injection with
   the host-emitted `oauth.refresh` record and its replay drain.
   Independently testable with a hand-seeded refresh token via
   `.connectors.env` (§8) — no consent flow yet.
3. §5 — `oauth.connect`/`status`/`disconnect` + transport A (the
   loopback receiver, consent delivery, the lib consent hook).
4. §7 — `googleAuth@v1` + the four Google connectors, hardened
   through `repos/_connectors/testing-flow.md` (the per-connector
   question checklist on the :7009 rig).
5. Transport B when remote instances become real, gated on the
   upstream `agent` message field.

### 11. Several accounts per provider (accepted 2026-12-09)

Replaces resolved question 5. One person connects more than one
account of a provider (a personal and a work Google account). Each
account has its own grant, token cache and lifecycle.

#### 11.1 The account is a field of the credential, not part of the ref

The guest shape gains one optional field:

```json
{"ref": "connector.oauth.google", "header": "Authorization",
 "prefix": "Bearer ", "account": "work@example.com"}
```

- `account` is the address of the account, compared in lowercase.
- The ref does not change. The host binding (ADR-021 §8.1) stays keyed
  on the declared ref, so one declaration covers every account. A ref
  that carries the account in its name would have no declared entry,
  and `sys_http` applies no host check to a managed ref without one.
- No `account` selects the default account (§11.3).
- An `account` that is not connected fails typed `not_connected`. The
  message names the address.

The address is not a secret. It is part of the recorded input.

#### 11.2 Slots

The host stores each account in a **slot**. The slot id is the first
16 hex characters of the SHA-256 of the lowercase address.

| Row | Key |
|---|---|
| Refresh token | `connector.oauth.<provider>:<slot>.refresh` |
| Address | `connector.oauth.<provider>:<slot>.account` |
| Granted scopes | `connector.oauth.<provider>:<slot>.granted_scopes` |

Reasons for this shape:

- A record id in the secrets store must match `[A-Za-z0-9._:-]+` (the
  SDK default id pattern). A raw address does not fit.
- The id derives from the address in the token response that also
  carries the refresh token. Two devices that connect two accounts at
  the same time write different rows. A token is never stored under
  the address of another account.
- A counter (`:2`, `:3`) fails both points above.

**The rows without a slot stay valid and are never moved.** They are
the *first slot*: the grant that existed before this section. A
runtime older than this section reads only these rows, so it continues
to work on a fleet that is upgraded one device at a time. Rules:

- A consent whose address equals the first slot's `.account` writes the
  first slot.
- Every other consent writes the slot of its address. The first slot
  is never filled again after a disconnect.
- A consent that returns no address can only write the first slot, as
  before this section.

Consequence: an account connected by a new runtime is not visible to a
device on an older runtime. That device reports "not connected" for it.

The token cache, the single-flight gate (§6) and `invalid_grant`
handling are keyed by the slot. A dead grant drops its own slot only.

**The host lists accounts from the metadata rows it holds in memory**
(loaded at boot, updated by its own consents). A request resolves its
account on every call, so this takes no store read. Consequence: an
account connected on another device after boot is not in `accounts`,
and is not a candidate for the default, until this runtime restarts. A
request that names that address still works: the slot derives from the
address, and the token row is read from the store.

#### 11.3 The default account

A request with no `account` resolves in this order:

1. the row `connector.oauth.<provider>.default` (synced metadata, the
   address), when it names a connected account;
2. the account of the first slot;
3. the only connected account;
4. else typed `account_required`. The message lists the connected
   addresses.

`oauth.connect` writes the default row when no account resolves before
it. So the first account of a new install is the default, and adding a
second account does not change which account an existing call reads.

`oauth.disconnect` of the account the default row names deletes the
row. The next request then resolves by rules 2 to 4.

With nothing connected, a request with no `account` fails
`not_connected`, as before this section.

#### 11.4 Effects

| Effect | Change |
|---|---|
| `oauth.connect` | Optional `account`: sent to the provider as `login_hint`. The address in the token response decides the slot, never the hint. The result is `{ok, provider, account, grantedScopes}`, plus `requested` when the hint differs from the result. |
| `oauth.status` | Optional `account`. Returns today's fields for the resolved account, plus `accounts: [{account, scopes, default, grants}]`: the first slot first, the rest by address. With no resolved account: `connected: false` and the list. |
| `oauth.disconnect` | Optional `account`. With more than one connected account it is required (`account_required`): the host does not guess which grant to revoke. The result names the `account` it ended. |
| `oauth.refresh` | Host-emitted only, as before. Payload and `meta.credential` gain `account`. |
| `oauth.set_default` | New, mutate: `{provider, account}` writes the default row. Fails `not_connected` for an unknown address. |

One consent is pending per provider at a time. A `connect` with the
same `account` (or with none) and the same grant joins the pending
flow, as in §5. A `connect` that names a different `account` or
another grant fails typed `consent_busy`: joining would return the
result of the wrong consent.

The http record and the hosted `oauth.refresh` record carry the address
that resolved in `meta.credential.account`, also when the guest named
none.

#### 11.5 Guest surface (amends §7)

- `googleAuth@v1` gains `accounts()`, `set_default(account)` and
  `cred(account=None)`. `connect`, `status` and `disconnect` gain
  `account=None`. `_CRED` stays and means the default account.
- Each public method of gmail, googleCalendar, googleDrive and
  googleSheets gains a last keyword `account=None`. A result repeats
  `account` when the caller passed one.
- The docstrings tell the model to pass `account` when more than one
  account is connected and the user did not say which one.

"One credential per provider account, not per connector" in §7 holds
for each account.

A runtime older than this section ignores `account`: it would answer
from the one account it holds, with no error. So `googleAuth@v1` asks
`oauth.status` once per run whether the runtime lists `accounts`, and a
call that names an account fails on a runtime that does not. A call
with no `account` works on both.

One place decides which account a request names: the family's methods
carry a decorator from `googleAuth@v1`, and each request takes
`googleAuth.cred()`, the credential of the account of the running
call. A method that another method calls reads the same account.

#### 11.6 What clients read

any-ui reads the rows, as today: `<handle>.account` (first slot),
`<handle>:<slot>.account` and `.granted_scopes` (other slots), and
`<handle>.default`. The UI work has its own spec in any-ui.

#### 11.7 Not in this section

- Mail sync per account: ADR-012 §2, amended on the same date.
- Grants with different scopes for one account (drafts): §12.
- A label for an account ("work"). The address is the name.

### 12. The Google `drafts` grant (accepted 2026-12-09)

Bao creates Gmail drafts and tentative Calendar events for the user to
review. The user sends them. Bao cannot send mail and cannot invite
people. This section is the first use of ADR-036 (credential grants
and `admit` rules): it declares the Google grants and adds the guest
methods. The mechanism is in ADR-036 and is not repeated here.

The Google facts below were read from Google's documentation on
2026-12-08.

The `account` parts of this section follow §11.

#### 12.1 Two grants

`googleAuth@v1` declares `grants` on `connector.oauth.google`
(ADR-036 §1).

**`read`** — the base grant: today's scope set. It admits GET and HEAD
on the declared hosts, and the Gmail batch POST
(`POST gmail.googleapis.com /batch/gmail/v1`), which `gmailSync@v1`
reads messages through. The host does not parse the batch body: the
read token cannot write, whatever the inner request lines say.

**Amended 2026-12-09: the `read` grant reads Meet transcripts.** Its
scopes are `gmail.readonly`, `calendar.readonly`, `drive.readonly`,
`spreadsheets.readonly` and `meetings.space.readonly`. `drive.readonly`
replaces `drive.metadata.readonly`.

- **Why.** The point of Drive access is the transcript of a meeting.
  The Meet API (`meetings.space.readonly`, sensitive) covers the last
  30 days: Google deletes the records after that. An older transcript
  exists only as a Google Doc in Drive, and its text needs a scope
  that reads file content.
- **`drive.meet.readonly` does not work.** Its description fits ("View
  Drive files created or edited by Google Meet"), and Google's
  reference lists it for `files.export`. Measured on staging on
  2026-12-09 with a token that held it and no other Drive scope:
  `files.list` returned the Meet files only, and `files.export`
  answered 403 `appNotAuthorizedToFile` for each of seven transcript
  Docs, owned and shared. Other projects report the same.
- **Not chosen: the Docs API with `documents.readonly`** (sensitive,
  Google Docs only). It is narrower, but it was not tested, and it
  needs another API, another host and another reader in the connector.
- **Cost.** `drive.readonly` is a restricted scope, as `gmail.readonly`
  already is. The consent says that bao can see and download all
  Drive files. The host still admits GET and HEAD only.
- **No separate grant.** The first grant that admits wins (ADR-036
  §2), and `read` admits every GET, so a `drive` grant after it would
  never be selected.
- A connection from before this amendment keeps its token and its
  scopes. It gets the new ones with one reconnect; until then a
  transcript export fails 403, and the connector says to reconnect.

Not measured: the Meet API itself. It is disabled in the Cloud project
of the bundled client, and a call answers 403 until its owner enables
it.

**`drafts`** — `gmail.compose` and `calendar.events.owned` ("See,
create, change, and delete events on Google calendars you own").

| Rule | Why |
|---|---|
| `POST gmail.googleapis.com /gmail/v1/users/me/drafts` | Create a draft. |
| `POST www.googleapis.com /calendar/v3/calendars/*/events`, `json_forbid: ["attendees"]` | Create an event with no guests. |
| `PATCH`, `DELETE` `www.googleapis.com /calendar/v3/calendars/*/events/baodraft*`, `json_forbid: ["attendees"]` on PATCH | Change or remove an event that bao made. |

Not admitted, so no token is injected (ADR-036 §2):

- `/drafts/send`, `/messages/send`, and every `/upload/gmail/...` URI.
  `gmail.compose` permits them: Google has no scope for drafts
  without send.
- `PUT` and `DELETE` on a Gmail draft. Gmail assigns the draft id, so
  the host cannot tell a draft of bao from a draft of the user.
  **Gmail drafts are create-only in v1.** To revise, bao creates a new
  draft.
- Calendar `PUT`, `move`, `import`, `quickAdd`, and `PATCH`/`DELETE`
  on an event id without the prefix.

The Calendar prefix works because Google accepts a client-supplied
event id: "lowercase letters a-v and digits 0-9", "between 5 and 1024
characters". The connector creates ids as `baodraft` plus random
characters of that alphabet. The host does not check the id on create.
An event created without the prefix simply cannot be changed later.

What stays possible for code that reaches the `drafts` grant: it can
fill the Drafts folder and the calendar with entries. The user can
remove them, and nothing leaves the account. The text of a draft can
come from an injected instruction; the user reads the draft before
sending. That review is the design.

#### 12.2 Per account, and opt-in

- A grant belongs to one account. Its keys carry the slot of §11.2
  between the handle and the grant:
  `connector.oauth.google[:<slot>].drafts.refresh` and
  `.drafts.granted_scopes`. `meta.credential` is
  `{ref, account, grant}`.
- `oauth.status` lists the grants of each account:
  `accounts: [{account, default, grants: [{name, scopes}]}]`.
- The consent of the `read` grant never asks for a write scope. The
  user allows drafts for one account at a time.
- The address in the token response decides the slot, as for `read`.
  When the user picks another account than the hint, the grant lands
  on the account the user approved, and the result says so
  (`requested`, §11.4). That account must be connected: if it is not,
  the host revokes the token and fails `account_mismatch` (ADR-036 §4).

#### 12.3 Disconnect

Google's revoke endpoint "removes all OAuth 2.0 scopes previously
granted to a project". It cannot revoke one grant of two, so the
Google descriptor keeps `revoke_is_per_token` false (ADR-036 §4).

| Call | What the host does |
|---|---|
| `oauth.disconnect {provider, account}` | One revoke call, then delete both grants of the account. |
| `oauth.disconnect {provider, account, grant: "drafts"}` | Delete the `drafts` token. No revoke call; `revoked: false`. The consent stays at Google until the account is disconnected. |

#### 12.4 Guest surface (amends §7)

- `googleAuth@v1`: `connect(account=None, grant=None)` and
  `disable(grant, account=None)`. `connect` loses `scopes` (ADR-036
  §4). `_friendly` maps `grant_required` to: ask the user, then
  `connect(account=…, grant="drafts")`.
- `gmail@v1`: `create_draft(to, subject=None, body="", cc=None,
  bcc=None, reply_to=None, account=None)` → `{ok, id, message: {id,
  threadId, labelIds}}`, Gmail's own names (the connectors' rule
  "trim, don't rename"). The connector builds the message in the
  guest and refuses a header value with a line break. `reply_to` is a
  Gmail message id: the connector reads its `Message-ID`, `References`,
  `Subject` and `threadId`, sets the reply headers, and defaults the
  subject to "Re: …". v1 sends plain text and no attachments.
- `googleCalendar@v1`: `create_tentative_event(summary, start, end,
  description=None, location=None, calendar_id=None, account=None)`
  with `status: "tentative"` → `{ok, calendarId, event}`;
  `update_tentative_event(event_id, …)` and
  `delete_tentative_event(event_id, calendar_id=None)` for the events
  bao made. The connector refuses another event id before any request.
  A calendar id goes into the path as it is, and one that needs a
  percent-escape is refused: the host admits none in a write
  (ADR-036 §3).
- The module docstrings change from "read-only" to name the write
  methods and the grant they need.

#### 12.5 Corrections to earlier sections

- §2: `include_granted_scopes` leaves the Google descriptor.
  "Incremental authorization is not supported for installed apps or
  devices"
  ([native apps](https://developers.google.com/identity/protocols/oauth2/native-app)),
  and the bundled client is a Desktop app client (§3).
- §7: "incremental re-consent when a new one needs more" does not
  hold for that reason. A grant that needs more scopes asks for its
  complete list again.
- §7: "the default union stays ... out of the *restricted* tier (full
  `drive.readonly`)" no longer holds: the `read` grant holds
  `drive.readonly` (§12.1, amended 2026-12-09).
- §7: the tier statement is wrong for Gmail. Google lists
  `gmail.readonly` and `gmail.compose` as **restricted**, not
  sensitive
  ([scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)).

#### 12.6 Phasing

After the three commits of ADR-036 §5, one topic per commit:

1. `googleAuth@v1` declares the two grants; `connect` by grant;
   `disable`. From this commit the Google family runs on grants,
   read-only as before.
2. `gmail.create_draft`.
3. The three Calendar methods.

Accounts (§11) and this section ship separately; neither needs the
other. The any-ui work (a switch "Allow drafts" per account) has its
own spec in any-ui.

#### 12.7 Open

1. **Google verification of the bundled client.** `gmail.compose` is a
   restricted scope. The consent screen of the bundled client must
   list the scopes of the `drafts` grant. The state of that client in
   the Cloud Console was not checked. This is a release prerequisite,
   not a design question.
2. **How Google Calendar shows `status: "tentative"`.** Google says
   only "The event is tentatively confirmed." If the UI does not mark
   it, the connector also marks the title or the description.
3. **The link to a draft.** The form of a Gmail link that opens one
   draft for a given account was not verified.
4. **Draft updates.** Create-only is a v1 limit (§12.1). A later
   answer needs a way for the host to know a draft is bao's.
5. **Refresh token limits.** Google limits refresh tokens "per
   client/user combination"; past the limit "older refresh tokens
   will stop working". One account holds two. The number is not
   published.
6. **Two consents.** A user who wants drafts sees a second Google
   consent (§12.2). The UX side was asked on 2026-12-08 and has not
   answered. This section assumes the answer is yes. If one screen is
   required, §12.1 becomes one grant with all scopes, and the host
   rules alone hold the line.
7. **Drive file content.** Resolved 2026-12-09: the `read` grant holds
   `drive.readonly` and `meetings.space.readonly` (§12.1, amended).

### 13. Per-account OAuth client binding (accepted 2026-12-09)

Closes the gap from the §3 amendment (2026-12-09). OAuth refresh tokens
are bound to the client that minted them; swapping a connectors space to
a new OAuth client (e.g., a new Google Cloud project) breaks existing
accounts if the host keeps one global pair and writes it at consent
start.

Previously, three actions broke existing accounts after a space client
change: a cancelled consent, adding a non-base grant to an existing
account, or connecting a second account on the new client.

*Verified on staging, 2026-12-09* (direct calls to Google's token
endpoint with a live refresh token):

| Refresh with | Google answers |
|---|---|
| Another client's pair | 401 `unauthorized_client` |
| The right `client_id`, a wrong secret | 401 `invalid_client` |
| The right pair, after both failures | 200 — the token is unharmed |

So a wrong pair is not `invalid_grant` and the host does not drop the
grant (§6). The account fails `token_exchange_failed` on every refresh
while `oauth.status` still lists it as connected, until the right pair
is back or the user reconnects.

#### 13.1 Client sources & precedence

Identity is `client_id` (same `client_id` + different `client_secret` =
rotated secret for the same client).

- **Space client:** passed by connector in `oauth.connect` (from the
  space's `oauth_client` object, §3a).
- **Seeded client:** self-hosted override in secret rows
  `connector.oauth.<provider>.client_id` / `.client_secret` (§3).
- **Account client:** stored in the account's slot (§13.3); if absent,
  defaults to the seeded client.

Resolution for a consent: `oauth.connect` argument → seeded client →
fail `not_configured`. No fallback to previously stored connect pairs.

#### 13.2 Consent flow

- The wire form does not change: `oauth.connect` takes `client_id` /
  `client_secret` in its payload, as today.
- The client pair is kept in memory for the pending flow and used for
  code exchange. **No client rows are written before exchange succeeds.**
  Cancelled, denied, or timed-out consents leave storage untouched.
- Joining an existing pending flow (§5, §11.4) does not alter that
  flow's client.

#### 13.3 Storage schema (written on successful exchange)

| Row | Key | Stored value / condition |
|---|---|---|
| Refresh token | `<handle>[:<slot>][.<grant>].refresh` | Unchanged. |
| Client pair | `<handle>[:<slot>].client_id`, `.client_secret` (metadata) | Written only when consent client ≠ seeded client. |

- First-slot keys match existing rows; no migration needed. (Ships with
  §11, so no released runtime has written a non-first slot without a
  pair.)
- Seeded client is never copied into slot rows; edits in Credentials
  take effect on the next refresh (ADR-021 §4).
- Same `client_id` with a new `client_secret` overwrites the stored
  secret.

#### 13.4 Refresh

- Every grant of an account refreshes with that account's client.
- Both token row and client pair are read from the store on each refresh
  (never cached from boot), because another device may reconnect the
  account on a new client (§13.5) while this one runs.
- Token and pair rows sync independently, so a device can briefly hold
  the new token with the old pair. That refresh fails
  `token_exchange_failed` and loses nothing (see the table above); the
  next one, after the sync, works. No extra check is needed.
- `invalid_grant` still drops the grant (§6).

#### 13.5 Non-base grants & reconnect on a new client

**Non-base grants never change an account's client:**
- If consent client ≠ account client, `oauth.connect` fails typed
  `client_changed` before opening consent (naming the address: reconnect
  account first, then re-enable the grant).
- If the user approves as a different connected account whose client
  differs, revoke the new token and fail `client_changed` (same pattern
  as `account_mismatch`, §12.2).
- An account with no known client (no pair in its slot and no seeded
  client) is not refused: there is nothing to compare, and the consent
  stores its pair.
- *Rejected alternative:* silently running the grant consent on the
  account's old client keeps the account pinned to a deprecated client.

**Base-grant reconnect on a different client replaces the account's
client**, in the slot the account already has:
1. Write the new base token and the new pair.
2. Best-effort revoke the old base token (single call) and delete the
   token rows of the account's other grants: they belong to the old
   client.
3. Return `ended: [<grant>, ...]` listing grants that must be
   re-authorized. The field is absent when no grant ended.

Address-keyed state (default row §11.3, sync state ADR-012 §2) is
unchanged. Base reconnect on the *same* client behaves as before (other
grants preserved).

#### 13.6 Disconnect, status & UI signal

- `oauth.disconnect` also deletes the account's `.client_id` /
  `.client_secret` rows.
- `oauth.status` adds `client` (`client_id`, already public in consent
  URLs) to each `accounts` entry.
- `googleAuth@v1` sets `reconnect: true` on accounts where
  `client != space_client`. Accounts remain usable on their old client
  until reconnected. (UI prompt specified in any-ui.)

#### 13.7 Failure matrix (space switches A → B; account on A)

| Action | Before | After |
|---|---|---|
| Start connect, then cancel | Writes B; A token fails every refresh | No store writes |
| Enable `drafts` on account | Writes B; base token fails every refresh | Fails `client_changed` before consent |
| Connect second account | Writes B; first account fails every refresh | Each account uses its own pair |
| Reconnect account (base) | Works only by write-order luck | Account is on B; `drafts` returned in `ended` |
| Peer device refreshes during the reconnect | Refreshes B token with boot-cached A until restart | Reads the store; one refresh can fail, nothing is lost |

#### 13.8 Rollout & commits

Ships with §11 and §12 in one release, one commit per step:

1. **Runtime (storage & refresh):** in-memory consent client; pair
   stored per slot on exchange; per-refresh store read of the pair.
2. **Runtime (grants & API):** `client_changed`; reconnect on a new
   client (§13.5); pair cleanup on disconnect; `client` in
   `oauth.status`.
3. **Connector (`googleAuth@v1`):** message for `client_changed`;
   `reconnect` flag in `accounts()`.

App and programs are assumed to update together. A runtime from before
this section still writes the pair at consent start, so on it one case
remains: a connected user starts a consent and does not finish it. A
finished consent, on either runtime, repairs the account.

#### 13.9 Decided & open

- **Decided — client secret in trace:** `oauth.connect` records its
  payload, the pair included. Accepted: the pair is not confidential
  (§3), and every member of the connectors space can read it there.
- **Decided — old client deletion:** accounts still on a client that its
  owner deletes stop working, and the user reconnects. The `reconnect`
  flag (§13.6) is the only warning beforehand.
- **Open — Google's answer for a deleted client:** not tested. If it is
  not `invalid_grant`, such an account fails every refresh and stays
  listed as connected until the user reconnects.

### 14. The provider machine (accepted 2026-12-17)

Status: **Accepted** (2026-12-17) and implemented, with ADR-038 §5.1.
PR #212 is closed: this section replaces it.

#### 14.1 Why

ADR-038 found two orders of steps in which a late answer of the
provider undoes an act of the user. A small fix (PR #212) added one
lock of the process. Its review (2026-12-17) forced 24 orders of steps
with tests, on the fix and on the code before it. Thirteen faults were
confirmed: five in the fix, eight older. They have five causes:

| # | Cause | Example |
|---|---|---|
| 1 | The code reads, waits for the provider, then writes. It does not test again what it read. | A disconnect waits for its revoke, then deletes the token of a reconnect that happened in between. |
| 2 | Two sources of truth. `secret()` answers from memory when a store read fails. | A failed read looks like "the token is gone". A good refresh is dropped, or a live grant is revoked. |
| 3 | The accounts, the default and "connected" come from different rows, read at different times. | The default account lost its token. A new account is connected, and requests still resolve the dead one. |
| 4 | A revoke is decided on an old view, and Google's revoke reaches the whole project (§12.3). | A reconnect on a new client in the same Cloud project revokes the old token, and that ends the new one. |
| 5 | The cancel of a consent is a flag that the code tests at one point. | A disconnect sets the flag after the test. `connect` fails, `disconnect` says ok, and the account is connected. |

The tests of the fix do not hold its rules. Two changed copies of the
fix pass all 43 `oauth::` tests: one where each use of the lock is a
lock of its own, and one where a cancelled consent always revokes.

A lock of the process also cannot cover this state: the token rows
reach every device of the account (§3, amended 2026-09-27).

#### 14.2 The shape

One machine for each **provider**, not for each grant. A revoke, the
pending consent and the default account all cross the grants and the
accounts of one provider.

```
  guest program                       user (any-ui, the browser)
       | http with a managed ref            | oauth.connect, .disconnect,
       v                                    v .status, .set_default
 +- broker: the effect boundary ------------------------------------------+
 +----------------------------------+-------------------------------------+
                                    | a call
                                    v
 +- shell: runtime/src/oauth.rs ------------------------------------------+
 | Does I/O. Decides nothing.                                             |
 | loop: step(event) -> effects -> perform them -> answers -> step ...    |
 | One mutex around the machine: held for `step`, never during I/O.       |
 +---------+--------------------------------------------------^-----------+
           | Event                                            | Effect
           v                                                  |
 +- machine: runtime/crates/oauth (pure) ---------------------------------+
 | Provider::step(now, Event) -> Vec<Effect>                              |
 | state: the rows it last read, the access tokens,                       |
 |        the operations in flight, the phase of the consent              |
 | pure functions: accounts, default, revoke plan, cancel rule            |
 | No I/O, no clock, no lock, no thread (ADR-038 §2).                     |
 +------------------------------------------------------------------------+

 The shell performs the effects against three things:

   store                    provider               browser
   the secrets rows,        token endpoint,        the consent URL and
   synced (ADR-021 §4)      revoke endpoint        the loopback receiver
```

| Event (the shell reports) | Meaning |
|---|---|
| `Call` | A request needs an access token; or `connect`, `disconnect`, `set_default`, `status`. |
| `Rows` | Every row of the provider, from one query. Or `Unreadable`. |
| `Token` | The answer of the token endpoint: granted, `invalid_grant`, or failed. |
| `Revoked` | The answer of the revoke endpoint. |
| `Wrote` | A write is done, or it failed, or its condition was false. |
| `Redirect` | The browser came back: a code, a denial, or a wrong `state`. |
| `Tick` | Time passed. The time is an argument of every step. |

| Effect (the machine asks) | Meaning |
|---|---|
| `Read` | Read every row of the provider. |
| `Exchange` | Send a refresh token or a code to the token endpoint. |
| `Revoke` | Send one token to the revoke endpoint. |
| `Write` | Write and delete rows, in the order given. It can carry a condition: "only while row K holds token T". |
| `Open`, `Close` | Start the receiver and show the consent URL; stop the receiver. |
| `Reply` | The result of a call. |

The access tokens and the single flight of §6 are state of the machine.
They are not effects, and the shell keeps no copy.

One store operation of a provider is in flight at a time. A call that
needs the rows waits for its turn. A decision that writes is the last
one that uses its read: the calls behind it read again. So no decision
uses rows from before a write of this process.

Each slow effect has a thread of its own. A caller waits for its reply
only, never for work that its step started for another call.

One request that needs a refresh, with a disconnect in between:

```
 request            shell              machine                    world
    |-- token? ------>|-- Call ---------->|
    |                 |<-- Read ----------|
    |                 |------------------------------------------> store
    |                 |-- Rows ---------->|   the row holds T1
    |                 |<-- Exchange(T1) --|
    |                 |------------------------------------------> provider
    |                 |                   |      (the provider waits)
 user: disconnect --->|-- Call ---------->|   the grant ends; its token
    |                 |<-- Write ---------|   rows go first; the refresh
    |                 |-- Wrote --------->|   in flight is now late
    |                 |<-- Revoke, Read --|
    |                 |-- Rows ---------->|   the request looks again:
    |<- not_connected-|<-- Reply ---------|   no token
    |                 |<----------------------------------------- answer
    |                 |-- Token(ok) ----->|   late: nothing is stored,
    |                 |                   |   nothing is cached
```

#### 14.3 The rules

Each rule removes one cause of §14.1.

1. **An answer counts only for the grant it was asked for.** Every act
   of this process that changes a grant (a stored consent, a
   disconnect, a dropped token) makes the requests in flight for that
   grant late. The machine knows this from its own state. A late answer
   stores nothing, caches nothing and deletes nothing. A request that
   waits for it does not wait any longer: the machine looks at the grant
   as it is now. It replies with the cached access token when a
   reconnect left one, it fails `not_connected` or `grant_required` when
   the grant is gone, else it asks the provider again with the stored
   token, after the late answer is in (one exchange for one grant).
2. **A write after a wait carries its condition.** The delete of a
   dead token says "only while the row holds this token". The shell
   reads and writes in one step. The machine never has two writes of
   one account in flight, so the shell needs no lock of its own. A
   rotated refresh token that the store does not take is used from
   memory while the row still holds the token it replaced, and the next
   refresh stores it.
3. **Unreadable is not absent.** When the store does not answer, the
   call fails typed `store_unavailable`. The host deletes nothing and
   revokes no stored token. A cached access token is still used. The copy of
   the tokens in memory that answered for a store that was down goes.
   A runtime with no store (`anyrt run`) uses a store in memory behind
   the same interface: one path, not two.
4. **A consent is stored, or it failed.** `connect` says ok only when
   the token row is written. A token that could not be written is a
   token that was never stored (§14.4).
5. **One read for one decision.** The accounts, the default and
   "connected" come from one `Rows` answer, by pure functions (§14.5).
6. **One function decides every revoke** (§14.4).
7. **The consent has phases, and a cancel is an event** (§14.6).

The order inside one `Write`, so that each step in between is a legal
state:

| Act | Order | A failure in between leaves |
|---|---|---|
| A consent is stored | the client pair, the scopes, the account row, the default row, **the token row last** | a known account that is not connected; on a reconnect, the old connection |
| A consent that replaces the client (§13.5) | **the token rows of the old client first**, then as above | a known account that is not connected: no old token stands beside the new pair |
| A disconnect | **the token rows first**, then the scopes, the pair, the default row, **the account row last** | a known account that is not connected; a second disconnect finds it and removes the rest |

A disconnect deletes the rows **before** it waits for the revoke. So
no delete happens after a wait (corrects §8). The revoke is sent also
when a delete failed: it is the part that ends the access.

With Google, the exchange of a code waits while a revoke is in flight.
The revoke would end the token that the provider mints in that moment.

#### 14.4 The revoke plan

One pure function gives the tokens to revoke. It reads the descriptor
(`revoke_is_per_token`, ADR-036 §4) and the rows.

| Case | The revoke ends one token | The revoke reaches the project (Google) |
|---|---|---|
| The user disconnects an account | every token of the account; each one is sent, also after one failed | one call, with one token of the account |
| The user disconnects one grant that is not the base grant | that token | none (§12.3) |
| A reconnect replaced the client of the account (§13.5) | every token of the old client | **none** |
| The token was never stored: a cancelled consent, `account_mismatch`, `client_changed` at the exchange, a failed write | that token | **none** |
| `invalid_grant` | none: the token is dead | none |

Why "none" in the two cells in bold: with Google the host cannot end
one token. A revoke ends every grant that the user gave the project,
the connection the user wants to keep included. A token that was never
stored is held by nobody, so it gives nobody access. The cost: the
grant stays listed in the user's Google account until the account is
disconnected, or for about six months unused.

So with Google the host sends a revoke in one case only: the user
disconnects the account.

#### 14.5 Accounts and the default

- An account is **known** when it has an account row or a token row.
- An account is **connected** when the row of its base grant holds a
  token.
- §11.3 reads "connected" in each of its rules, as its rule 1 already
  says. A default row that names an account with no token resolves
  nothing, and neither does a first slot with no token.
- `oauth.connect` writes the default row when no account is
  **connected** before it.
- `oauth.disconnect` with no `account` ends the only account that
  holds a token of any grant. With none, it removes the rows that are
  left of the only known account. With more than one, it fails
  `account_required`.
- Every call that waits for the provider starts with a `Read`. So does
  a request whose account does not resolve or has no token. An account
  that another device connected is then found without a restart. A
  request with a cached access token reads nothing, as today.

#### 14.6 The consent

Phases: **waiting** for the browser, **exchanging** the code,
**storing**, done.

One rule decides what a disconnect does to a consent: a consent is not
stored when, while it was pending, the user disconnected the account
that the consent turns out to be for.

| The consent | The disconnect | Result |
|---|---|---|
| names account X | of X, or with no `account` | Cancelled at once: `consent_denied`. |
| names no account | with no `account` | Cancelled at once. |
| names no account | of X | The consent goes on. When the token answer names X, the token is not stored and `connect` fails `consent_denied`. When it names another account, it is stored. |
| names account X | of Y | The consent goes on. It is not stored when the user approves it as Y. |
| any, in the phase **storing** | any that covers it | The disconnect waits for the write, then ends what was stored. |

A disconnect of one grant covers only a consent for that grant.

"Is this account X" compares the address, not only the slot: after a
disconnect, the account of the first slot gets the slot of its address
(§11.2). The property test found this.

A consent that was cancelled while it exchanged its code ends when the
answer comes. Its token was never stored (§14.4). It does not hold the
one pending consent of the provider (§11.4): the user can connect again
at once.

#### 14.7 Tests

ADR-038 §3 applies. The tests are in `runtime/crates/oauth/src/world.rs`:
`every_order_keeps_the_rules` (the property test; `PROPTEST_CASES` sets
the number of orders), `a_machine_without_one_of_the_rules_fails`, and
the named orders. The world of the property test:

- the store: reads that fail, writes that fail, and a write that
  another device made;
- the provider: answers in any order and after any delay, errors,
  `invalid_grant`, and a revoke with the reach of its descriptor;
- the user: connect, approve as any account, deny, disconnect, set the
  default; and requests;
- the clock.

Safety:

1. After `disconnect` said ok for an account, no row holds a token of
   that account, until a consent that the user approved **after** the
   disconnect is stored. A request that starts after that ok gets no
   access token of the ended grant.
2. A good stored token is deleted only by a disconnect, or by a consent
   that replaces its client.
3. When `connect` says ok, the row holds its token, and no act of the
   host has ended that token at the provider.
4. While the store is unreadable, every call that needs it fails
   `store_unavailable`, and no stored token is revoked.
5. A request with no `account` never resolves an account with no token
   while exactly one other account holds one.
6. At most one exchange is in flight for one grant.

Progress:

7. Every call gets exactly one reply.
8. A grant that nobody ended, with a store and a provider that answer,
   gives an access token.

A faulty design must fail (ADR-038 §3.3). The search runs on eight
machines, each without one rule: a late answer counts; a write has no
guard; unreadable is empty; a failed write is ok; the default ignores
tokens; every ended token is revoked; a cancel works only before the
code; a code is exchanged during a revoke. Each one fails, and with the
message of its own rule. The orders of
the review are named tests, with their review numbers (RV).

A token has a type of its own, and its debug form prints no value. The
output of a failed property test is then safe to keep (§9).

#### 14.8 Limits

- **Two devices share no machine.** A device that has not yet synced
  the reconnect of another one can still delete its token after
  `invalid_grant`. Decided 2026-12-17: this case is not modelled now
  (no Quint model, ADR-038 §4). A later design must remove the case,
  not test it. The machine is a crate with one event for each action,
  so that design does not need a rewrite.
- **Two devices can write one account at the same moment.** The
  property test shows two results: one address in two slots (the first
  slot and its own), and the token of one device beside the client pair
  of the other. An address in two slots means the connected one; a
  disconnect ends one slot, and a second one ends the other.
- **The rows are not one transaction.** §14.3 orders the writes; it
  does not make them atomic.
- **A revoke that times out** can still reach the provider later. The
  host does not wait longer than its own timeout (30 s).
- **The reach of Google's revoke** is taken from Google's text (§12.3).
  It was not tested on a Google project.

#### 14.9 Corrections to earlier sections

| Section | Was | Is |
|---|---|---|
| §6, single flight | a gate for each ref | state of the machine |
| §6, `invalid_grant` | drops the dead refresh token | drops it only while the row still holds the token that was sent |
| §8 | revoke, then delete | delete, then revoke (§14.3) |
| §11.3 | "the account of the first slot" | the first slot when it is connected (§14.5) |
| §8 (the rule was in the code only) | a disconnect cancels the pending consent of its account, and any consent that names no account | the table of §14.6 |
| §12.2, §13.5 | a token that is not kept is revoked | not with Google (§14.4) |
| §13.5, step 2 | best-effort revoke of the old base token | no revoke with Google (§14.4) |
| §13.7, last row | "nothing is lost" | true on one device; §14.8 for two |
| §5 (the rule was in the code only) | a token that the store refuses lives until the process ends | the consent fails `store_unavailable` (§14.3) |
| §5, `oauth.status` | state only | one read of the store; it can fail `store_unavailable` |
| the broker | a refresh that said ok, then no cached token: `RuntimeError` | the reply of the machine carries the access token to the broker |

#### 14.10 What landed

One pull request (#218), in place of the five steps that were proposed:
the old `oauth.rs` had no seam at which half a machine could run.

- `runtime/crates/oauth` (`anyrt-oauth`): `rows` (the accounts, the
  default, the clients), `revoke_plan`, `machine::Provider::step`, and
  the world of the tests. No I/O dependency may enter it.
- `runtime/src/oauth.rs`: the shell. `OauthStore` replaces
  `SecretPersist` and the read through `SecretSource`; `MemoryStore` is
  the one of a runtime with no store. The copy of the tokens in memory,
  the flight gates and the boot load of the metadata are gone.
- The shell tests of before pass, with two kinds of changes. Where the
  revoke plan (§14.4) says "none", they assert that nothing is revoked.
  Where they looked into the old state, they look at the store.

#### 14.11 Decided and open

- **Decided 2026-12-17 — no Quint model now** (§14.8).
- **Open — a revoke when a reconnect replaces the client.** §14.4 says
  none, and that is what runs. The old token was stored, so it is not
  "held by nobody" as surely as a token that never was. The alternative: revoke it when
  the two clients are in different Cloud projects. That needs the
  project of a client id (with Google, the number before the first
  `-`), and a check that Google keeps that format.
- **Open — Google's revoke on a real project.** Two clients in one
  project, two tokens, one revoke: does the other token die? §12.3 and
  §14.4 assume yes.
- **Decided 2026-12-17 — `oauth.status` reads the store.** A `Read` is
  a call to the local server, not to the network.

## Consequences

- OAuth-class providers become reachable with tokens held to a
  *higher* standard than today's static keys: acquisition, renewal,
  and revocation are all recorded effects, and no token is expressible
  in guest code.
- The credential surface stays uniform: guest code sends the same
  `{ref, header, prefix}` shape for every ref and cannot tell a
  static key from a managed OAuth grant — the difference is entirely
  in host-side resolution. Every future auth scheme (mTLS, signed
  requests, AWS SigV4) plugs in at the same seam.
- The filed exfiltration gap stays open — deliberately, per §4 — and
  its closure moves to the secret-entry-flow design. OAuth narrows
  its blast radius anyway: the refresh token is structurally outside
  the injection path; only ~1h access tokens transit it.
- Remote authorization stops being a redesign and becomes a transport
  implementation.
- Cost accepted: a new host-side listener with a real security
  contract (state, PKCE, single-use, timeout) to maintain; refresh
  latency lands inside the first http call after expiry (mitigated by
  the 120s margin); provider descriptors are a table that will drift
  from providers' actual behavior and needs live-verification per
  provider; `connect` blocks a run thread for up to 120s.
- Deliberately not solved here: a shared published anybao OAuth client
  (needs Google verification, and for restricted scopes a CASA
  assessment) — BYO Desktop client is the shipping path; token-level capability scoping
  (which cell may use which ref).

## Resolved questions (review, 2026-07-31)

1. **Ref naming** — dotted sub-refs
   (`connector.oauth.<provider>.refresh` / `.client_id` /
   `.client_secret` / `.granted_scopes` / `.account`), as §3
   describes. Plain strings in the store, individually seedable; no
   JSON blob.
2. **`.client_secret` provenance** — BYO Desktop client is the
   shipping path; a published anybao client stays out of scope until
   it's a roadmap item.
3. **Blocking** — blocking with a 120s default plus `oauth.status`
   polling (§5). A non-blocking mailbox/trigger completion is a
   dev-space exploration task.
4. **Host binding / `allowed_hosts`** — deferred wholesale to the
   secret-entry-flow design (§4); raw secrets, no host checks, until
   it lands.
5. **Multi-account** — a later ref-suffix convention
   (`connector.oauth.google#work`); one account per install for now.
   **Superseded by §11 (proposed 2026-12-08):** the account is a field
   of the credential and the ref does not change.
