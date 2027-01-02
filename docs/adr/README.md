# ADR index

Working rule: no code lands ahead of its accepted ADR. One ADR in
review at a time; user accepts explicitly.

**Documentation tiers** (agreed 2026-07-07): ADRs own the why and the
contract — the single canonical home; a review question revealing
missing rationale is fixed by an ADR amendment, never a code essay.
Code gets **one-line constraint pointers** (`ADR-00N §M`) that route
the reader without duplicating (duplication drifts). Point-in-time
learnings (perf numbers, stage caveats) go to milestone notes. Sole
long-comment exception: a non-obvious cross-system hazard at the exact
line a future reader would "fix" (e.g. the NUL separator note).

| #   | Title                          | Status    |
|-----|--------------------------------|-----------|
| 001 | Trace format v2                | Accepted  |
| 002 | Effect boundary & isolation    | Accepted  |
| 003 | Executor & kernel API          | Accepted  |
| 004 | Module loading & resolution    | Accepted  |
| 005 | Loop core                      | Accepted  |
| 006 | Data contracts                 | Accepted  |
| 007 | Memory & graph write policy    | Accepted  |
| 008 | Agent tools & credentials      | Accepted  |
| 009 | Space-resident assets, host config, overlays, lib mode | Accepted |
| 010 | Native introspection — docstrings as the single doc surface | Accepted |
| 011 | OAuth credentials — host-held tokens, `oauth.*` effects | Accepted |
| 012 | Gmail mailbox sync — space objects, email cleanup, contact graph | Accepted |
| 013 | Agent-authored programs — `create_program` in the working space | Accepted |
| 014 | Program progress — `progress@v1` over agent-progress objects | Accepted |
| 015 | Active-instance election — devices registry consumer | Accepted |
| 016 | Email corpus on runtime dataset schemas | Accepted |
| 017 | Agent data on userspace datasets — bundle-child stores | Accepted |
| 018 | Event triggers — chat sources, chat watcher as a trigger | Accepted |
| 019 | Instants — native dates in agent data and queries | Accepted  |
| 020 | File input — `any` files as model input, by reference | Accepted  |
| 021 | Credential entry — request-in-chat, store-read secrets, Credentials dashboard | Accepted  |
| 022 | Property formats — value resolution, hydration, option CRUD in `any@v1` | Accepted  |
| 023 | Trace records in the `any` local store — bodies local, summaries synced, `effects.query` | Accepted  |
| 024 | Shell effects — `sh.*`/`fs.*` syscalls + `bash` tool behind the `shell` feature, no restrictions yet | Withdrawn (2026-12-09) |
| 025 | Bao presence & status line over the event bus | Accepted |
| 026 | Blobs — bytes as handles, a host-owned content-addressed store beside the trace | Accepted |
| 027 | any parts, modules and the usecase catalog — stores as parts, the chat from the catalog, bodies on `page`, descriptors in `xFormat` | Accepted |
| 028 | Mock mode surfaced — the mock spec on `anyrt run` and `run_cell`, strict replay as a verb, traceDiff views | Accepted |
| 029 | One type per object, collections — classes and tags, the default type, membership verbs, the fleet cut | Accepted |
| 030 | The judge tier — typed questions over a state (`llm.judge`, TypeSafe Jev first) | Accepted |
| 031 | toMarkdown — one conversion program for HTML and PDF, pypdf in the kernel, fuel budget 250 G | Accepted |
| 032 | MCP client — `mcp@v1` over streamable HTTP, `mcp.server.*` rows, `mcp.key.*` refs | Accepted |
| 033 | The AI brain — a plugin in the connectors overlay: setup, people, promises, facts, cards and drafts, the reply hand-off, the caretaker, chats (Parts 1–7; code points at `§<part>.<section>`) | Accepted |
| 034 | Run activity stream — self-describing `bao.run.*` events for the chat UI (plain line + extended mode) | Accepted |
| 035 | Semantic refs — names for the ids a conversation touched, derived from the trace at run start; short handles on the wire to the model | Accepted |
| 036 | Credential grants and `admit` rules — a managed credential declares what its tokens may do | Accepted |
| 037 | The trigger state machine — a pure crate (`anyrt-triggers`), a Quint model, and a replay that binds them | Proposed |
| 038 | Pure machines — where the order of steps is decided, and how it is tested | Accepted |
| 039 | Organizing principles and the Main Context page — collection by default, the ladder, what needs a yes, a context page for each space | Accepted |
| 040 | LLM configs — named model endpoints as records, the shipped catalog, and the roles that point at them | Proposed |

Accepted 2026-12-31: ADR-039 (organizing principles; the Main Context
page, a derived `bao.context/v1` bundle root; flat
and atomic collections, no nesting by bao), with its amendments of
ADR-029 §2 and ADR-017 §0.

Accepted 2026-12-30: ADR-010 §4a (program collections: `connector`,
`plugin` and `any_ui` replace the `category` property; the source
states them, deploy and `programs@v1` file the program).

Accepted 2026-12-31: ADR-008 §6 (Miniapps v2: a mini app reaches the
data of its space through the client, `any.js`, the private `data`
dataset, `layout`, the network guard).

Accepted 2026-12-30: the Miniapps v2 amendments — ADR-008 §6 (an applet
has a description for agents, a title, an icon and a place in the
sidebar), ADR-010 §8 (`describe_app`, `kind` on `list_apps`, the app
verbs in every space) and ADR-027 §5 (applets as sidebar carriers, the
catalog `guide`).

Accepted 2026-12-23: ADR-006 §8 (run cost: recorded with the call, price
rows as data, a visible drift check), and ADR-005 §1.9 (a third model
wire: the OpenAI Responses API).

Accepted 2026-12-17: ADR-038 (pure machines), and ADR-011 §14 (the
provider machine: one pure machine for each OAuth provider).

Accepted 2026-12-09: ADR-011 §11 (several accounts per provider),
ADR-011 §12 (the Google `drafts` grant, on ADR-036), ADR-011 §13 (the
OAuth client of each account) and the ADR-012 §2 paragraph "Several
mailboxes in one space".

Accepted 2026-12-09: ADR-011 §3a (the OAuth client of a connectors
space is an `oauth_client` object, written by `anyrt deploy` from
`oauth-clients/`, not a program).

**Design phase complete (2026-07-07): ADRs 001–007 accepted; 008
accepted 2026-07-17.** Implementation followed the
[milestone plan](../01-implementation-plan.md): M0–M6 all landed by
2026-07-08 (Rust `anyrt` runtime, wasm CPython guest kernel); ADR-008's
tool surface landed 2026-07-17. ADRs now evolve by amendment alongside
the code they govern — open work is tracked as Task objects in the
dev space, not here.
