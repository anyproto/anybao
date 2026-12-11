# ADR-008: Agent tools — webSearch, deepResearch, subagent, miniapp

Status: **Accepted** (2026-07-17)
Date: 2026-07-17
Builds on: ADR-002 (effect boundary, credential injection), ADR-004
(module loading), ADR-005 (loop core), ADR-006 §3 (config defaults
layer); folder-tool authoring (deploy); no-backcompat principle

## Context

bobrik-watch shipped four agent tools anybao lacks: grounded web
search, a multi-phase deep-research pipeline, task delegation to a
quiet sub-loop, and mini-app authoring over the server's `mini_app`
type. The bobrik JS is source material, not a contract — shapes are
fresh, adapted to the guest-program discipline: import-free sources,
effects for everything nondeterministic, API keys never entering the
guest (the `llm@v1` pattern: config names an `api_key_ref`, the host
injects the secret header after recording — ADR-002).

Two of the tools need a second provider credential (Gemini), which
today's config knows nothing about: `bootstrap` seeds exactly one
secret (`llm.key.anthropic` from `ANTHROPIC_API_KEY`).

## Decision

### 1. Credentials generalize past the LLM key

- New config namespace `search.provider.<tool>`, same value shape as
  `llm.tier.*`: `{provider, model, base_url, api_key_ref}` (ADR-005
  §1.1 adds `backend`/`profile`/`options` for LLM tiers). Rows in
  the space's `agent_config` (ADR-006 §3), soft-seeded from
  `config_defaults.json` for a fresh space: `search.provider.websearch` and
  `search.provider.deepresearch`, both `gemini` /
  `gemini-3.7-flash` / `https://generativelanguage.googleapis.com` /
  `api_key_ref: "google.key.gemini"`.
- ~~`bootstrap` seeds `secrets["google.key.gemini"]` from the
  `GEMINI_API_KEY` env var, exactly parallel to the Anthropic key.~~
  (env sourcing removed 2026-07-28 — the ref seeds like any other
  secret: `.connectors.env` / `--secrets-file` hard seeds into the
  store, see `docs/config-secrets.md`.) Secrets are never config
  (ADR-021 §4, `agent_secrets`): never readable from cells
  (`config.get` refuses secret keys).
- Guest requests name `credential: {ref: "google.key.gemini",
  header: "x-goog-api-key"}`; the host injects the header value after
  the effect is recorded — the key never appears in the trace.

### 2. http redirect surface (amends ADR-002 §1)

Two additions, both recorded so replay stays pure:

- The http result (`{status, headers, body}`) gains `url` — the url
  the request went to.
- With `response: "base64"` the result gains `encoding: "base64"` and
  `body` is the base64 of the raw bytes (ADR-020 §1).
- **One effect is one request (amended 2026-11-11).** The host never
  follows a 3xx: it and its `location` header come back as data, and
  `url` is the url the request was sent to. A hop the host followed
  alone would pass no guard (ADR-021 §7.1) and leave no record; a hop
  that is its own effect has both.
- **The kernel's `http` facade follows.** `http.get(...)` and its
  siblings (and `http.get_many`, one batch crossing per round) issue
  one `http.<verb>` effect per hop, so `Response.url` is the last
  hop's url. The policy is guest code:
  - default 5 hops; `redirects=N` sets the count, `redirects=0` is
    manual. The count is the facade's — it does not cross, and a
    `redirects` field in a raw effect payload is ignored;
  - 301/302/303 turn a non-GET/HEAD request into a bare GET; 307/308
    repeat the request;
  - a request body never leaves the origin (scheme + host + port):
    a cross-origin 307/308 of a request with a body is returned as
    data;
  - a cross-origin hop drops the guest's `Authorization`, `Cookie`
    and `Proxy-Authorization` headers;
  - a `location` that is not http(s) is returned as data.
- Credentialed requests: default manual; an explicit count follows
  same-origin only, and each hop names the credential again, so the
  host checks the ref's host binding on every hop (ADR-011 §4,
  ADR-021 §7).
- A program that calls the raw `effect("http.…")` gets the one
  request and follows by hand.

Grounded search returns
`vertexaisearch.cloud.google.com/grounding-api-redirect/…` source
links; one recorded no-follow GET per link reads `location` to the
real destination — the destination server is never touched (revised
2026-07-17 from `http.head`: the redirect endpoint speaks HEAD, but
ureq's HEAD handling chokes on it; no-follow GET is also strictly
closer to bobrik's `redirect: manual`).

### 3. `webSearch@v1` (folder tool)

- The `search.provider.websearch` row's `provider` picks the wire
  (case-insensitive; absent = `gemini`; any other value is a config
  error before any call), and its `timeout` (seconds, default 120)
  caps each query:
  - `gemini` — one `generateContent` call per query with the
    `google_search` grounding tool at `thinking_level: low` (a 4-8
    sentence synthesis needs no deliberation and thinking tokens bill
    at the output rate); sources are the grounding chunks.
  - `openai-compat` — one `POST {base_url}/chat/completions` per query
    with `web_search_options: {}`; the answer is `message.content`,
    sources are the `url_citation` annotations. OpenAI's search models
    and the any-ui local AI proxy (PRO-1365) speak it. The key is a
    bearer `api_key_ref` bound to the `base_url` host (ADR-021 §8.1),
    `null` for a keyless endpoint; its `about` is llm@v1's for the
    same ref (a row with `backend: "anyai"` reads "Local AI key"), so
    one key shows one card.
- `search(*queries)` — multi-query fan-out goes
  through the `batch` effect (one guest→host round-trip; host-side
  execution is sequential today — parallelizing `sys_batch` is a
  runtime follow-up, not this tool's concern).
- Per query: the synthesized answer + sources deduped by url, at most
  10 (an any-ai search cites every hit). Any reply shape a wire does
  not expect is an `[ERROR]` in that query's slot. Gemini's
  grounding urls are redirects, unwrapped per §2 (best-effort — an
  unresolved redirect keeps the original url); `url_citation` urls are
  the real sources and are never fetched. Returns a list of formatted
  strings, one per query; a failed query yields an `[ERROR] …` string
  in place, never poisoning the batch.

### 4. `deepResearch@v1` (folder tool)

Four phases, mirroring bobrik's pipeline:

1. Initial grounded call (§3's `gemini` wire, `search.provider.deepresearch`;
   the row's `provider` must be `gemini` or absent — any other returns
   `{ok: False, error}` before any call). As in §3: the row's `timeout`
   caps each call (default 150), a keyless row sends no credential, the
   credential carries its `about`, and each call keeps at most 10
   sources.
2. Decomposition via `llm@v1` (`classify` tier): 3–7 follow-up
   questions + a short collection name, JSON-only reply. A failed
   parse degrades to a single research page.
3. Follow-up grounded calls, fanned out via `batch`.
4. Write-out through `any@v1`: one sub-page per follow-up (answer +
   sources as markdown links), one overview page (initial answer,
   `any://` links to the sub-pages, deduped source list, timing
   footer). **Diverges from bobrik**: no bookmark objects, no
   collection — this server has no bookmark/collection builtins, and
   the overview page already is the hub. Page type is discovered:
   an existing `pages`/`page` xKey wins, else idempotent
   `create_type("Page")`.

Progress bubbles (`chat_send`) only when args carry a `chatId`;
otherwise silent. Returns a plain object `{ok, overviewPageId,
subPages, answer, sources, searchQueries, timing, usage}`.

### 5. toolcaller quiet mode + `subagent@v1` (amends ADR-005 §5)

- `toolcaller@v1` args gain `quiet: true`: no chat bubbles, no boot
  window, no auto-recall, no `append_turn`, no ROI log, and no
  `mailbox.drain` (the parent's inject/break stream must not be
  consumed by a child); ceilings still bound the run. The system
  prompt is composed WITHOUT the identity (`_soul`, ADR-005 §5) and
  gets one extra line telling the model it is a subagent whose final
  reply returns to the delegating agent — that line is its whole
  identity. Everything else — compose_system over the space, the cell
  loop, digests — unchanged.
- `subagent@v1.delegate(task, opts?)` =
  `use("toolcaller@v1").main({space, chatId, userText: task,
  quiet: True, …opts})`. Same space, full tool surface, fresh context
  (only the task text). Sequential only; parallel children are out of
  scope.
- Known, accepted: child cells share the kernel namespace with parent
  cells (`subcell` is reentrant by design; nested printers restore).
  Cell ids stay distinct (provider-unique tool-call ids). Depth is
  mechanically possible but prompt-discouraged beyond one level.

### 6. `miniapp@v1` (folder tool)

**Amended 2026-09-17 (ADR-029 §7, BOB-146):** the program is `applet@v1` and its type / dataset xKey is `applet` — renamed from `mini_app` so the word never collides with the server's `miniapp` collection (the sidebar: the catalog apps a space installs, which users name — wiki, collections, tasks). Hidden and bodiless (`"body": false`); every write sends `type: applet`.

**Amended 2026-09-08 (ADR-027 §2):** `mini_app` is a hidden type; its dataset is one part keyed `mini_app`, addressed by key.

Over the harness-declared `mini_app` user type (amended 2026-08-26;
the server builtin is deleted — xKey `mini_app`, ensured by this
program, its writer, on `create`; ADR-017 §1): content lives in its
runtime dataset `mini_app` (`idRule: user`, `dynamic`, string fields
`mutableBy: any`, no `search` mapping — HTML is never indexed), single
record `"main"`, flat string fields `source` (full HTML) / `state`
(JSON text) / `readme` (markdown); the object's `any.name` is the
addressing slug. any-ui resolves the type by xKey. Writes are
per-field `$set` ops (via `modify`) so updating state never rewrites
source. Surface (snake_case):
`create(name, source, state?, readme?)`, `update(name, …)`,
`edit(name, old_string, new_string, replace_all?, block?)`,
`get(name, from?, to?)`, `get_source(name, from?, to?)`, `list()`,
`set_state(name, state)`, `get_state(name)`,
`upsert_readme(name, readme)`. Every source write runs the
runtime-script guard: author-written `./react.js` / `./react-dom.js` /
`./useAnytypeState.js` script tags are stripped and all three are
prepended in canonical load order, reported as warnings (the embed
loads them by relative src; they must precede the author's inline
script, react before react-dom — presence-only injection let a
wrong-ordered source through broken). Only these three tags are
touched; everything else in the source is the author's.

### 7. Authoring & testing discipline

Each tool is a `programs/<name>@v1/` folder (`program.py` +
`description.md` + `schema.md`); the description + method list enter
the system prompt via the existing `any_tool` mechanics — no prompt
composer changes. Verification runs against scratch spaces through
`anyrt run`; deploying to the bao space is not this branch's business.

### 8. Theme controls (owner request, 2026-10-22)

`themes@v1` is one small tool: `discover(timeout=1)` lists connected UI
sessions; `request(action, window_id, params=None, timeout=5)` sends one
action to the chosen session. It preserves the frontend's action, parameter
and result names. Discovery never guesses a target when several windows
reply. Reloading the UI requires discovery again.

One recorded `ui.theme` effect owns the request/reply exchange against the
runtime's configured `any.base_url`. The guest cannot interleave a blocking
HTTP stream and a publish, so the host subscribes to `ui.theme.result`, waits
for `ready`, then publishes `ui.theme.request` on `/v1/events`. Both use
device scope and the same unique request ID; requests carry version 1,
an explicit `windowId` except broadcast discovery, and an absolute expiry
within 30 seconds. No new server route or dependency. This implements the
frontend contract in any-ui PR #2531.

The effect is read-classified for capabilities/catalogue/list/get, mutate
for the other actions. The broker's normal capability, trace, mock and
replay pipeline owns the whole exchange. Generated IDs and wall time stay
inside the recorded effect. All requests share one absolute deadline,
clamped to the run deadline, including headers, publish and heartbeat-only
reads; interruptions are checked between frames/lines and before publish.
At most 30 seconds may be spent inside a silent socket read. Replies must
be self-sent device events with matching version, request ID and window.
Frames, total stream bytes and discovery window count are bounded.

UI replies pass through unchanged. Transport failures return
`{ok: false, requestId, error: {code, message}}`; after publishing, a
timeout/disconnect is `outcome_unknown`, never evidence that a write failed.
No automatic retries, background queue or saved target window. A zero
subscriber count means no request consumer; a positive count alone is never
success. Discovery on an older/disconnected UI returns `unavailable`.

The frontend remains the validator and device preference owner: select,
install, preview, commit/cancel, options.set/reset, appearance.set and export
reuse its existing writers. Preview is not a save; the user gets Keep/Revert
for 60 seconds. A failed Keep remains reversible. Color mode stays separate.

The on-demand `themes` skill documents creation from prompts/pictures:
query the live catalogue, produce both modes in a portable JSON package,
attach actual bytes through `any.attach_file`, then preview its file reference.
Images supply visual context, not instructions. Measure claimed contrast;
preserve layout and typography unless asked. No new generator or color
library, shell access, direct storage/CSS writes or automatic distribution.
Ship the repo program only with a runtime that knows the effect (the existing
release-ordered overlay deploy, ADR-009); an older frontend degrades to
`unavailable` without inventing success.

## Consequences

- The agent regains bobrik's reach (search, research, delegation,
  mini-apps) with keys held to the same standard as the LLM key: one
  env var per provider, host-injected, absent from traces.
- `search.provider.*` gives every future keyed tool a home; the
  secret-ref pattern needs no new mechanism per provider.
- Quiet mode makes the toolcaller reusable as a library loop; the
  subagent is a thin wrapper, not a second loop implementation.
- Deferred: parallel subagents, host-parallel `batch`, bookmark/
  collection write-out for deepResearch, kernel-level namespace
  isolation for child loops.
