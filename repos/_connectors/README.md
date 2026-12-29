# connectors — external-service connectors for the any agent: Linear (issues, read/write), GitHub (issues/PRs/commits/repos/notifications/files + raw API), Granola (meeting notes), Attio (CRM), Figma (design files), Intercom (support), GitLab (gitlab.com), Google via googleAuth OAuth (Gmail, Calendar, Drive/Meet transcripts, Sheets) — all read-only except Linear and GitHub's raw request()

An overlay repo (anybao ADR-009): guest programs that connect the
agent to external services. The repo tree is published to an `any`
space with `anyrt deploy`; a runtime consumes it read-only through an
`[overlays]` entry. The agent discovers it from the `## Repos` prompt
section and imports tools on demand — nothing here is injected into
its context.

## Use (from the agent / a guest program)

```python
linear = use("connectors:linear@v1")   # alias comes from [overlays]
linear.whoami()                        # -> {"ok": True, "user": {...}}
```

Discovery: `c.list_programs("<connectors space id>")` lists what the
repo offers; per-tool docs live in the space (`program_description` /
`program_methods` datasets).

## Layout

- `programs/<name>@vN/` — one folder per connector tool:
  `program.py` (import-free guest source — `use()`, `effect()`,
  `span()` are host-provided globals) + `description.md` (Tool
  Description) + `schema.md` (`### method(sig) [kind]` docs).
- `README.md` — this file. Its **first line is the repo's one-line
  description** shown to the agent in `## Repos`; keep it meaningful.
- `skills/` — on-demand skills that ship beside their programs
  (`brain-core`, ADR-033 §1.1). They list in the agent's `## Skills`
  index by name and one line and load with `get_skill`; `_`-system
  skills still live only in the agent overlay (ADR-009 §3).
- `programs/brain*@v1` — the AI brain, a plugin of this repo
  (`__any_category__ = "plugin"`, ADR-033 §1.1), not a service
  connector.

## Deploy

```sh
# from the anybao checkout (anyrt + config live there):
anyrt deploy --source repos/_connectors --target connectors \
    --config-file configs/anybao.staging.toml
```

Hash-gated: only changed assets re-upload; a running serve picks
changes up on its next conversation — no restart. `--target` is the
overlay alias from the config's `[overlays]`, or a raw space id.

## Test

Unit tests run each program through anybao's kernel-fidelity harness
(`tests/kernelenv.py` in the sibling checkout — the real guest kernel,
http served from fixtures recorded off the live APIs):

```sh
cd ~/any/anybao && uv run pytest ../anybao-connectors/tests
```

Against the persistent test rig (`anybao/docs/testing-agent-changes.md`):
deploy as above, message bao in the rig chat to exercise the tool,
then read the run: `anyrt trace ls --addr http://127.0.0.1:7134
--program toolcaller`, `anyrt trace show --addr … <run>`.

## Auth

Every connector names an http-effect credential ref (anybao ADR-008):

| ref | header |
|---|---|
| `connector.key.linear` | Authorization, RAW (no Bearer) |
| `connector.key.github` | Authorization, Bearer |
| `connector.key.granola` | Authorization, Bearer |
| `connector.key.attio` | Authorization, Bearer |
| `connector.key.figma` | X-Figma-Token |
| `connector.key.intercom` | Authorization, Bearer |
| `connector.key.gitlab` | Authorization, Bearer |
| `connector.oauth.google` | Authorization, Bearer (managed — see below) |

The host injects the header after recording — secrets never enter
guest code or the trace. In the app, a key is entered in Agent ▸
Credentials, or when bao asks for it in chat (ADR-021). A serve also
reads a dotenv-style `.connectors.env` beside `anybao.toml`, keyed by
the ref itself (`connector.key.linear=…`; rotation and revoke work the
same way — see anybao docs/config-secrets.md; env vars are no longer
read). A missing key
surfaces as an actionable `{ok: false, error}` from every method, not
a traceback.

`connector.oauth.google` is a **managed OAuth ref** (anybao ADR-011):
no stored key — the host runs consent (`googleAuth.connect()`), holds
the refresh token device-local, and refreshes/injects access tokens
at request time. One consent covers gmail/googleCalendar/googleDrive/
googleSheets. The OAuth client is not in this repo: it is an
`oauth_client` object of the connectors space, written by the owner of
the space (ADR-011 §3a; the steps are below). A self-hosted override is
the same .env path as before (`connector.oauth.google.client_id` /
`.client_secret`); a missing grant surfaces as a typed
`not_connected` error pointing at `googleAuth.connect()`. The client of
a space can change (ADR-011 §13): each account stays on the client it
connected with until the user reconnects it, `accounts()` marks it
`reconnect`, and a grant for it fails `client_changed` until then.

### A Google app of your own

A connectors space with no client answers `not_configured` on
`googleAuth.connect()`, with these steps in short form. This is the
full form.

1. Create a project in the Google Cloud console.
2. Enable the APIs that bao calls: the Gmail API, the Google Calendar
   API, the Google Drive API, the Google Sheets API and the Google Meet
   REST API. A disabled API fails only the calls to it.
3. Set up the OAuth consent screen. Add the scopes that the grants in
   `googleAuth@v1` declare (`__any_credentials__`), plus `openid` and
   `email`. The `not_configured` message prints the current list.
4. While the app is in "Testing", add each Google account as a test
   user. Only a test user can finish the consent.
5. Create an OAuth client of the type "Desktop app". Download its JSON
   file. bao's consent ends on a loopback redirect, which a "Web
   application" client does not have: deploy refuses its file.

Then give bao the client, in one of two ways:

- **The owner of a connectors space**, for every user of the space.
  Save the downloaded file as `oauth-clients/google.json` in a folder
  outside git. The file name is the provider. Run the deploy through
  the server of the account that owns the space:

  ```
  anyrt deploy --source <that folder> --target connectors [--config-file …] [--addr …]
  ```

  It prints `oauth clients → {"google": "created"}`. A second run with
  the same file prints `unchanged`; another file updates the same
  object. The repo deploy from this folder never touches the object. A
  flat `{"client_id": …, "client_secret": …}` file works too.
- **Someone who runs their own `anyrt serve`**, for that device. Add
  two lines to the `.connectors.env` beside the config file:

  ```
  connector.oauth.google.client_id=<id>
  connector.oauth.google.client_secret=<secret>
  ```

Then call `googleAuth.connect()` again. An account that is connected
through another client stays on it until the user reconnects it.

The ref declares **grants** (ADR-036, ADR-011 §12): `read` (the base
grant: GET, HEAD and the Gmail batch read) and `drafts` (create a Gmail
draft; create, change or delete a tentative Calendar event with no
guests). Each grant is its own consent and token, and the host sends a
token only on a request its `admit` rules list. `gmail.compose` can
also send, so the rules are what keeps bao from sending. A new write
endpoint needs a new rule in `googleAuth@v1`. `connect()` takes a grant
name, not scopes: `googleAuth.connect(grant="drafts")`.

## Status

All six pattern-1 token connectors ported from bobrik-watch (any PR
#75): linear@v1 (read/write), github@v1, granola@v1, attio@v1,
figma@v1, intercom@v1 (read-only). Live-verified: linear, github.
Unverified against live APIs (no test keys yet): granola (young API,
endpoint-shape caveat in its docstring), attio, figma, intercom.
gitlab@v1 (read-only, gitlab.com): live-verified 2026-12-29 on public
projects without a token. Not verified: what needs one (whoami, the
user's own lists, todos, comments, search).
Google family landed with ADR-011 (host-held OAuth): googleAuth@v1 +
gmail@v1, googleCalendar@v1, googleDrive@v1 (Meet transcripts),
googleSheets@v1 — endpoint shapes ported from the bobrik branch, all
awaiting live hardening (testing-flow.md) behind a BYO Google client.

## License

MIT License

Copyright (c) 2026 Any Association

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
