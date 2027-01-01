# ADR-010: Native introspection — docstrings as the single doc surface

Status: **Accepted** (2026-07-28), amended 2026-07-28 (§1 hard caps;
§4 toolhood is declared, not derived — the shape heuristic misfired
on loop plumbing; §5 summary not indexed), amended 2026-09-24 (§1
listed marker, §3 one line per tool + `__any_listing__`, §8 generated
any@v1 surface — BOB-160), 2026-08-04 (§8
flat tool surface — `any@v1` drops the `client()` binder for
module-level functions with a `spaceConfig` first arg + bound space
globals; handle methods were invisible to §3's inventory and the
skill hand-copy drifted); §4a added 2026-12-30 (program collections
replace the `category` property)
Date: 2026-07-28
Builds on: ADR-001 §4d (kind vocabulary), ADR-002 (kernel namespace —
amends §3/§4), ADR-004 (module loading), ADR-005 §5 (prompt assembly —
supersedes the 2026-07-18 tool-discovery amendment), ADR-006 (data
contracts), ADR-008 (connector programs), ADR-009 (deploy, folder
programs). Evidence: dev-space task E4.

## Context

The agent discovers a program's API the way any Python programmer
does: `help(obj)`, `inspect.signature`, `dir()`. Traces show it
reaching for all three across many independent conversations (prod:
`import inspect` in 10, `inspect.signature` in 9, `help(` in 4,
`dir(` in 8; e.g. `run_9384fde7beef4734` burned 4 of 8 turns on
signature discovery alone). The kernel blocks everything except
`dir()` — the one that returns names without signatures — so each
blocked attempt is a wasted turn, and with no cross-conversation
memory the cost repeats forever.

Meanwhile every fact introspection would reveal is already in the
code: `use()` executes program source into a real `ModuleType`
(ADR-004), the kernel's CPython 3.13 evaluates typed signatures
(PEP 604 unions need no import), and `@span` preserves signature and
docstring through `functools.wraps`. Documenting the same facts a
second time in per-program markdown and server-side doc datasets is
duplication, and duplication drifts. One surface must own the docs;
the code is the only one that cannot drift from itself.

## Decision

### 1. A module documents itself

Docstrings are the ONLY authored program documentation.

- **Module docstring** = the program description, and it is SHORT:
  first line = the one-liner (hard cap 80 chars), whole docstring
  ~6 lines by convention, hard cap 12 lines / 800 chars. It enters
  the standing prompt for every tool (§3), so the caps are a
  contract, not a style hint — deploy rejects an overlong one
  (ADR-005 §5 prompt-tax doctrine, with teeth).
- **Function docstring** = the method doc: first line = the summary
  (the only line inventories show), the body states what the
  signature cannot — return shape, field trims, rate budgets,
  capability cliffs. Connector convention (ADR-008): return shape is
  mandatory.
- **Signature** = the schema. Typed where types help
  (`state: str | None = None`); annotations render through
  `inspect.signature` and `describe()` (§2).
- **Kind**: `@span(name, kind=...)` stamps `__span_kind__` on the
  wrapped function. The vocabulary is unchanged — `getter` (read),
  `mutator` (write / side-effecting), `setup` (binder) — one meaning
  across discovery and trace (ADR-001 §4d); narrative only, never a
  capability gate (ADR-002).
- **Visibility**: public `def` = visible; leading underscore =
  hidden. `main` is the run entry point, not a method — method
  listings exclude it. A public function carrying `__any_listed__ =
  False` stays callable (and `help(fn)` still renders it) but is left
  out of module listings, `## Tools` included: harness plumbing other
  programs call, which the model never should (amendment 2026-09-24,
  BOB-160).
- **Credentials** (ADR-021 §8.1, 2026-09-14): a module that
  sends a `connector.key.*` / `llm.key.*` ref declares it in a
  module-level `__any_credentials__ = [{"ref", "about"}]`; deploy
  validates the list and publishes it in the overlay manifest, which
  is where the host learns a ref's label and hosts.

### 2. Kernel introspection surface

- `inspect` joins the tier-1 import allowlist (ADR-002 §4):
  deterministic, effect-free, already interpreter-resident
  (`dataclasses` loads it).
- `describe(obj) -> str` — a kernel global, THE doc renderer:
  - module → module docstring, then one line per visible method:
    `name(sig) [kind]` + first docstring line;
  - function → `name(sig) [kind]` + full docstring.
  Deterministic given source; signatures render annotations and
  defaults; `[kind]` read from `__span_kind__` (absent = no tag).
- `help(obj)` joins the curated builtins (ADR-002 §3) as
  `print(describe(obj))` — the traced output channel, not pydoc's
  pager (stock `help` stays excluded).
- `inferSchema(value) -> str` (added 2026-08-04, with §8): the
  digest's stub descriptor exposed as a cell global — the DATA-shape
  counterpart of `describe()` (`{id:str, any:{name:str, types:…}}`).
  Filters and nested writes are grounded in an observed shape, never
  a guessed one — the `any.id` induction (dev task A19,
  run_56fa3f8b78794f70) is the failure it exists to prevent.

One renderer, two callers: what `help()` shows the agent
mid-conversation and what the prompt carries (§3) are the same bytes.

### 3. Prompt composition is introspective

- The toolcaller's `## Tools` block: query the program objects
  (`any_tool`, two-tier space merge unchanged), `use()` each, emit
  ONE line per tool: name, import spec, and the module docstring's
  summary line (amendment 2026-09-24, BOB-160). The methods are
  help(mod)'s: the model calls it in the cell that imports a tool,
  before its first call. A module declaring `__any_listing__ =
  "names"` keeps a section instead — `Import:` line, its whole
  docstring and its listed method names (no signatures; help on the
  method gives those). Only a tool used nearly every turn whose
  help() output would exceed one digest earns it: `any@v1`. Both
  forms are cut from `describe(module)`, still the one renderer.
  Ordering stays oldest-first (sections, then the one-line list) —
  output is deterministic given sources, sources change only on
  deploy, so the cached prompt prefix holds.
- **Hard convention, now load-bearing**: program module top level is
  defs + constants ONLY — no effects, no I/O at import time. Compose
  executes every tool module each run; the fuel budget bounds a
  violation, the convention forbids it.
- `## Repos` is unchanged (name + first README line; contents stay
  out of context, ADR-009 §2). Repo programs are covered by
  `help(mod)` after import — signatures never enter the standing
  prompt for the long tail.
- Method visibility in the prompt = §1 visibility. There is no
  hide-by-documentation and no hide-by-kind: underscore is the only
  hiding mechanism.

### 4. Toolhood is declared; the one-liner is derived, then cached

(Amended 2026-07-28: pure shape-derivation misfired — loop plumbing
that spans its internals, e.g. autorecall, is shaped exactly like a
tool. Toolhood is a claim about intended audience, so it is
DECLARED.)

- `any_tool`: the source declares `__any_tool__ = True` at module
  top level. Deploy VALIDATES the declared shape — module docstring
  within §1's caps AND ≥1 public `@span`-tagged function (any
  nesting: class methods count) — and rejects a marked program that
  lacks it. `getTools` and prompt-compose filter on the property
  before exec'ing anything.
- `summary` (new string property): the module docstring's first
  line, derived for every program that has one. This is what listing
  surfaces show WITHOUT exec'ing source — `list_programs` returns
  `{name, version, anyTool, summary, collections}`, so browsing a connectors repo
  reads as an annotated inventory; the flow stays list → `use()` →
  `help(mod)` for depth.
- What a program is for a client (a connector, a part of a plugin)
  is not a property: the program is filed under collections (§4a).

Derivation is a static source scan (first statement string literal;
the marker line; `@span(` above a `def`) — a convention check, not a
parser; a program that defeats the scan is breaking §3's top-level
convention anyway.

### 4a. Program collections

A program object has one type, `program`, and is filed under
collections (ADR-029). Three collections carry what a program is and
how a client shows it. Their members hold the values as properties of
the collection.

| xKey | Name | A member is | Member properties |
|---|---|---|---|
| `connector` | Connector | an integration with one external service or API, for the user's use | none |
| `plugin` | Plugin | a program of a product feature that ships in a repo | `name` (string): the plugin, `brain` for the AI brain |
| `any_ui` | any-ui | a program with display values for any-ui | `hidden` (boolean): any-ui leaves the program out of each list that would show it |

**The declaration.** A source states its collections in one
assignment at module top level:

```python
__any_collections__ = {"plugin": {"name": "brain"}}
__any_collections__ = {"connector": {}, "any_ui": {"hidden": True}}   # another program
```

- The literal is one JSON object: collection xKey → `{property xKey:
  value}`. It may span lines, as `__any_credentials__` does (ADR-021
  §8.1). `True` and `False` are read as the JSON booleans. A value is
  a string, a number or a boolean. An empty inner object files the
  program with no values. A `#` comment may follow.
- The assignment is optional. A program without it is filed under
  none of the three.
- `connector` and `plugin` say what the program is, so a program names
  at most one of them. `any_ui` is independent of both.

**The set is closed.** The three collections and their properties are
declared by the harness, in the same place as the `program` type (§5).
A new collection or a new property is an amendment of this section.

**The writers.** `anyrt deploy` and `programs@v1` (§7, ADR-013) do the
same work on every program write:

1. Refuse the write, and write nothing, when the literal is not valid,
   names a collection or a property outside the set, gives a value of
   the wrong kind, names both `connector` and `plugin`, or when the
   source has the marker `__any_category__`, which this section
   replaced. The error names the fix.
2. Ensure each named collection and its properties in the target
   space, before the program is written. Nothing is ensured for a
   collection that no program names.
3. File the program under each named collection, and unfile it from
   each of the three that the source does not name.
4. Write the stated values under the collection. A property that the
   source does not state is cleared.

The source is the truth. A change made by hand to the membership or to
a value in one of the three collections lasts until the next write of
that program. A writer never changes the membership of a program in a
collection outside the set.

The xKeys are plain words, and a space has one handle namespace
(ADR-029). Where a type or another definition of the space holds one
of them, the writer refuses the write at step 2 and names that
definition.

**Agent-made programs.** The agent states the same line in a program
that it writes for the user in the working space; `programs@v1` files
the program from it. The agent does not create the collections and does
not file a program by hand. The docstring of `create_program` (§7)
teaches the line in these terms:

- A program that is an integration with an external service or API,
  made for the user's use, names `connector`. The app then lists it
  with the user's connectors.
- Most programs are not connectors: a job, a helper, a tool that
  works on the user's own data. Such a program names nothing and is
  not listed.
- `connector` and `__any_tool__` are independent. `__any_tool__` puts
  the program in the agent's prompt; `connector` puts it in the user's
  list. A connector that the agent calls sets both.
- A connector that the user must not see as a row, such as the helper
  of another connector, also sets `any_ui.hidden`.
- The connectors repo is the example: `list_programs` of that repo
  shows the `collections` of each program.

`plugin` is for a program that ships in a repo; the docstring does not
teach it.

**The fingerprint** (§6) covers the membership in the three
collections and the values. A change of the assignment redeploys the
program; a row that differs from its source is written again. A
program that is filed under none of the three keeps the fingerprint it
had before this section.

**The readers.**

- `list_programs` returns `{name, version, anyTool, summary,
  collections}`. `collections` is the object form of the declaration,
  `{}` when the program is in none of the three.
- any-ui's Connectors list shows a program when the program is filed
  under `connector` and `any_ui.hidden` is not true. The rule is the
  same in a connectors repo space and in the working space, where the
  members are the connectors that the agent made for the user. A space
  without the `connector` collection has no connectors. A tool is not
  a connector because it is a tool: `any_tool` does not put a program
  in the list.
- How a client shows the other programs of the working space is not
  decided here. No client lists them from this section.
- A client resolves each collection and each property by xKey; the ids
  are per-space (§5).

**A collection is never a behavior switch.** The module resolver,
`getTools` and prompt compose read no collection. `any_tool` alone
decides toolhood. A program that is hidden in any-ui resolves, runs and
lists for the agent as before.

**The connectors repo.** Every program in `repos/_connectors` names
`connector` or `plugin`; a test of the repo checks it. The service
programs name `connector`. The `brain*` programs name `plugin` with
`name: "brain"` (ADR-033 §1.1), so the Connectors list does not show
them.

### 5. Program objects carry source, nothing else

**Amended 2026-09-17 (ADR-029 §7):** `program` is a LISTED type — minted without `hidden`, and `hidden: false` healed onto a row an older writer minted hidden — so a client's picker offers it like any class with a body. A hand-made Program object is inert: deploy's hash gate and the resolver read only well-formed rows.

- `program` is a **harness-declared user type** (amended 2026-08-26;
  the server builtin `internal/program/` is deleted — the server has
  no reason to know what a program is, ADR-017's stance): xKey
  `program`, display name "Program", properties
  `name`/`version`/`any_tool`/`summary` plus the optional
  `credentials` (ADR-021 §8.1) — all `meta.index:
  none`,
  runtime datasets `program_source` (`{code}`) and `program_manifest`
  (`{manifest}`) — `idRule: user` (record `"main"`), `deleteBy:
  anyone`, `dynamic`, fields `mutableBy: any`, and **no `search`
  mapping** so the schema chunker never indexes them. Normative
  declaration: `runtime/src/program_schema.rs`; `programs@v1` carries
  the same declaration for the working space (ADR-013 §1).
- **Ensured by its writers** (ADR-017 §1): `anyrt deploy` ensures the
  store in every target space before the first program write;
  `programs@v1` ensures it in the working space on every write
  (`create_program`, `update_program`, `edit_program`), so a type
  declared before a property existed gains it on the next edit.
  Readers (the module resolver, `list_programs`, toolcaller's compose)
  only look it up — a space without the type simply has no programs.
- Type id is a per-space CID: every filter path / property group /
  `types` entry goes through the resolved schema (`ProgramSchema`
  host-side, `any@v1`'s xKey catalog guest-side; any-ui resolves
  `program` by xKey like `agent_skill`). No client may assume the
  literal `"program"` as an id.
- **Rollout is fleet-wide, not per-space** (rig-verified 2026-08-26).
  A server that still registers the builtin keeps answering `GET
  /types` with its own `{id: "program", xKey: "program", builtIn:
  true}` row — and, once it joins a space published by the new stack,
  ALSO the synced user row under the same xKey. Host `find_type` and
  guest `_catalog` both take the first xKey match, i.e. the builtin, so
  such a peer resolves the OLD literal shape and finds **zero**
  programs in a space deployed the new way — silently, not as an error.
  any-ui is the exception (`typeIdByXKey` skips `builtIn: true`).
  Therefore: upgrade every `any` server in a fleet together with
  `anyrt`; a half-upgraded fleet is not a supported state. The two
  wrong orders fail loudly and write nothing — an old `anyrt` against a
  new server gets `400 dataset.validation` on the first property write,
  a new `anyrt` against an old server `400 type.registered` at the
  ensure.
- **Accepted loss**: method docs leave the search index (source is
  code, never indexed). Discovery = prompt inventory + `help()`.
  `summary` is NOT indexed either; revisit only if evidence demands
  program recall.
- any-ui's ProgramView renders from `program_source` (docstring +
  source); tracked in any-ui, the contract here is: the doc datasets
  are gone.

### 6. Deploy publishes source

A program is `<name>@vN.py` or `<name>@vN/program.py` — no
`description.md`, no `schema.md`, no markdown splitting anywhere in
the pipeline (`toolmd` deleted, with its parity tests). Deploy
ensures the target space's `program` schema (§5, once per run), writes
`program_source`, sets `name`/`version`/`any_tool`/`summary`
(§4), files the program under its collections (§4a), and enforces §1's
docstring budget; the fingerprint hashes the source, the derived
properties and the collections.

### 7. The convention is taught where programs are authored

The agent authors programs too — the convention must reach it
through the same prompt that carries everything else:

- The injected skill text that teaches program authoring states §1
  outright: short module docstring (first line = one-liner), method
  docstrings with a first-line summary + return shape, typed
  signatures, `@span(name, kind=...)` on every tool method. The
  `## Tools` block itself teaches by example — it is `describe()`
  output, the exact shape the agent should produce.
- Every prompt-injected surface (skills `_*.md`, tool docstrings) is
  audited in the migration: references to the removed doc surfaces
  go away; discovery guidance points at `help()` and
  `list_programs` summaries.
- Any agent-facing program write path (`create_program`, when it
  lands) validates the same convention at write time — the same
  checks deploy runs (§4/§6), so agent-created and deployed programs
  are indistinguishable to every consumer.

### 8. Flat tool surface — spaceConfig (2026-08-04)

**Amended 2026-12-30 (mini apps in every space, applets in the lists, `describe_app`):** the UI manages Mini apps in every space, so `list_available_apps`, `setup_app` and `remove_app` take any space; `space=None` stays the home space (what "my tasks" means), and the refusal of another space is gone. `list_apps` rows carry `kind`: `builtin` (the row has a `miniapp.bundle`), `applet` (a bundle-less row whose object has the type `applet`, ADR-008 §6) or `pinned` (any other bundle-less row); `pinned` keeps its meaning. `describe_app(space, app)` answers "what is this mini app and how does the user use it" for one app — `app` is a sidebar root id, a usecase id or a name — and returns `{name, kind, rootId?, usecase?, description, guide, dataModel?, descriptionStale?}`: `guide` is the usecase's `guide` from the server's catalog (markdown, `""` when the catalog has none; any `docs/28-well-known-bundles.md`), `dataModel` is what the usecase's bundles declare (each type or collection xKey with its property xKeys), and for an applet `description` / `descriptionStale` are the applet's own (ADR-008 §6). The listings carry no `guide`: a guide is long, and one call returns the one that is needed. The toolcaller's runtime-context apps lines (ADR-027 §5) include the applets in the sidebar.

**Amended 2026-11-18 (the whole search request):** `search` sends every field of the server's search request: `require` / `exclude` (term lists; a term may be a phrase, a prefix, a phrase prefix or an anchored clause), `filter` (the `query_objects` grammar, resolved to server ids by the same code, applied while ranking), `passages` (0 to 10) and `max_data` (the `maxData` window, -1 = the whole chunk) join `scopes`, `limit` and `mode`; all are keyword arguments after `enrich`. An unset or empty option stays off the wire. A bad option raises before the call. The reply is the server's envelope as it is, so `truncated`, `vectorStatus`, a hit's `match`, `passages`, `dataOffset` and `dataTotal` reach the model. The docstring teaches the query syntax (`"phrase"`, `prefix*`) and the limit of the analyzer: no stemming, no fuzzy match. The unknown-keyword error names the options and the `filter` for a type or a collection.

**Amended 2026-11-16 (API parity, `docs/api-parity.md` §C10):** every agent-facing route of the any server has a helper; one line for each group. A write that cannot be undone, or that changes who can read a space, says "ask the user first" in its docstring.

- **Object history** (read only): `list_changes(space, object_id, limit=, cursor=, author=, dataset=, record_id=, grouped=)`, `get_version(space, object_id, version, dataset=)`, `get_record_version(space, object_id, version, dataset, record_id)`, `diff_versions(space, object_id, version, base=, dataset=, record_ids=)`. A version is a ChangeId. A row of the `objects` dataset reads like a `query_objects` row, and a diff path of it reads `[owner, property]` in the keys writes take. There is no revert call: a restore is a read of the old state and a normal write.
- **Single reads**: `get_object(space, object_id, normalize=)` (one row, shaped like a `query_objects` row, `None` when gone), `get_type(space, type_key)`, `get_collection(space, collection_key)` (read fresh, past the run's catalog cache), `get_member(space, identity=)` (without an identity: this account, so `permission` says what the agent may do in the space).
- **Account, device, private space settings**: `account_limits()`, `account_icon()`, `identity_icon(identity)` (an avatar is a Blob handle, `None` when there is none), `set_account_icon(data, name=, mime=)` (`None` removes it), `local_discovery()`, `set_local_discovery(enabled)`, `list_unread(space, cursor=, limit=)`, `set_space_settings(space, set=, unset=)` (the user's private settings of a space, `notifyMode` among them). The avatar write and the discovery switch ask the user first.
- **Chats and discussions**: a discussion is the chat part of a page, task or bookmark, so every chat call takes the object's id as `chat_id`. `unread_chats(space=)` → one row per chat or discussion with something unread (`{uri, id, space, spaceName, name, type, unread, mentions, reactions}`), over every active space when no space is given; it reads the `chat.*` counters, which `query_objects` also takes in `filter` and `sort`. Reading never marks read.
- **Chat messages**: `chat_edit(space, chat_id, message_id, text)`, `chat_delete(space, chat_id, message_id)`, `chat_react(space, chat_id, message_id, emoji)` (a toggle), `chat_mark_read(space, chat_id, message_id=, reactions=)` (no message: the whole chat). The agent runs as the user's account, so an own message is also one the user typed, and a reaction or a read mark is the user's own; the docstrings say when to ask. `chat_mark_read` runs only on the user's request.
- **Editor blocks**: `create_block(space, object_id, block)`, `patch_block(space, object_id, block_id, set=, unset=)`, `delete_block(space, object_id, block_id)`: one block of the body, for an exact structural edit (tick a checkbox, retype or move a block). The markdown calls stay the ordinary way to write a body.
- **Datasets**: `query_dataset(space, type_key, dataset, **opts)` and `aggregate_dataset(space, type_key, dataset, pipeline)` read a SHARED dataset across every object of its type in one call (a dataset that is not shared raises, with the per-object read). The declaration plumbing stays `_`-private (§1): `_patch_dataset_field`, `_add_dataset_index`, `_remove_dataset_index`.
- **Files**: `file_info(link)` (the facts and the backup state in one row, no bytes), `file_stats(space)`, `query_files(space, object_id, **opts)`, `pin_file(link)`, `offload_file(link)`, `retry_file(link)`. The file forms are those of `file_content`: a link, or a space and a file id.
- **Definitions**: `patch_type(space, type_key, body)` and `patch_collection(space, collection_key, body)` take the body of `create_type` / `create_collection` for a definition that exists (`name`, `description`, `hidden`, `icon`, `meta`, `properties`; a type also `layout`), and answer with the same keys (`typeId` / `collectionId`, `xKey`) plus `changed`, `addedProps`, `patchedProps`, `kindChanges`. The xKey never changes, so writes and filters keep working; this answers ADR-029 open question 1. The two halves have one body and two roles: `create_*` makes a definition or adds what is missing, is safe to repeat, and never reshapes what exists — a draft that differs is named in `unchangedFields` / `unchangedProps`; `patch_*` applies it. `create_*` also takes `meta`. The `icon` of a type and of a collection is `{"glyph": <Lucide name>}` and nothing else: no emoji and no raw `iconCid` on any of the four calls. A collection's icon is optional, and `create_collection` sets it on an existing collection only when it has none, as `create_type` does. `properties` takes the drafts of `create_type` and is composed in the client, as there: a missing property is added, an existing one gets its changed name, description and slug, and nothing is removed; every draft is checked before the first write. A draft of another kind moves the property to that kind in the same call (`kindChanges` in the result); `change_property_kind(space, type_key, prop_key, kind, xFormat=)` does it for one property. A kind is pinned (every device checks values against it), so the move frees the xKey, adds a new property, copies each value converted, and removes the old property. The composite calls are not atomic, and cannot be in a local-first store; a kind change is one more step of the same sort, so it is not a separate act. A value with no honest reading in the new kind is not guessed: it is reported, and the old property then stays as `<xKey>_old`. The move is not atomic. `uninstall_bundle(space, bundle_id)` is unlisted: it deletes an install with its content, and `remove_app` stays the answer when a user wants an app gone.
- **Spaces**: `list_spaces(status=)` (`all`, or one status: the pending rows that the answer calls take), `query_spaces(**opts)` (the raw rows, for a filter or a sort; key material trimmed), `patch_space(space, name=, description=, icon_cid=)` (every member sees it: ask first in a shared space), `open_direct_space(identity)`, `answer_direct_space(space_id, accept)`; `register_incoming_direct(identity, display_hint=)` is unlisted. No guest call deletes a space.
- **Sharing**: invites `list_invites(space, record_id=)`, `create_invite(space)`, `revoke_invite(space, record_id=)`; the public read key `create_guest_key(space)`, `revoke_guest_key(space)`; joining `join_space(invite_token, name=)`, `cancel_join(space_id)`, `answer_space_invite(space_id, accept)`; requests `list_join_requests(space)`, `answer_join_request(space, identity, permission=)` (a role accepts, `None` declines); members `add_members(space, accounts)`, `set_member_permissions(space, changes)`, `remove_members(space, identities)`, `transfer_ownership(space, new_owner, old_owner_permission=)`, `leave_space(space)`, `stop_sharing(space)`. Every one of these writes changes who can read or write a space, and its docstring says to ask the user first; a test holds that line.

**Amended 2026-11-16 (one route per body write):** `update_object` writes the name, the icon and the properties, and no editor body: a `markdown` / `body` key raises with the three body calls. `edit_markdown` changes a part and `append_markdown` adds to the end, both matched on the server against the current state, so they merge with what other clients write. `put_markdown` replaces the whole body and is the one call that overwrites a concurrent edit. `create_object` keeps `markdown`: a new object has no other writer. The body calls send no markdown `version`: a body is a CRDT and the object history keeps every state, so the version check is for interactive editors.

**Amended 2026-11-16 (undefined owners on a read):** a deleted type or collection leaves its id and its values on its objects, and a row can sync before its definition. The server tells the two apart: a deleted definition's id answers `410 object.deleted`, an id it does not know or does not have yet answers `404`. A normalized read (`query_objects`) whose rows name such a type or collection asks the server once for each such id in a run, and prints one `note:` line of each sort through the cell printer, once for a space in a run. For DELETED definitions: the count of such rows on the page, the question for the user (delete them for good?) and the code that does it. For definitions that are not on the device yet: the count, and that these objects are not to be deleted. A note carries no id. `undefined_objects(space)` is unlisted (§1) and returns the ids of the objects of deleted definitions for the whole space: one aggregate for the ids that objects name and no definition carries, the same check for each, then the object query.

**Amended 2026-10-29 (apps, the UI's Mini apps):** `list_available_apps` reports `kind` (app / building-block), `installed` (an older generation counts), `on` (installed and its sidebar root not `miniapp.hidden`), `rootId`, `hidden`; the three app verbs take `space=None` = the home space, for now the only place the UI manages Mini apps (the root of the user's sidebar, which they never call a space) — `setup_app` / `remove_app` refuse another space; `setup_app(usecase, space=None, show=True)` does what any-ui's Add does after the catalog setup — a `miniapp.pos` after the last sidebar entry on every new root, `hidden: false` on the app and its direct requirements (`show=False` installs the definitions only); `remove_app(usecase, space=None)` writes nothing and returns the steps for the user — removal is the UI's hide (any `docs/03-api.md` § Built-in collections), never the agent's.

**Amended 2026-10-28 (favourites):** `list_favorites()`, `add_favorite(space, object_id, folder=, name=)`, `remove_favorite(space, object_id)` — the account's `favorites/v1` bundle on the tech space (any `docs/25-favorites.md`): the entry id is the target's canonical link, removal is soft, and the install request is any-ui's declaration verbatim (the declaration is pinned at first install, so the two clients must converge). Favourites are never a collection or a property.

**Amended 2026-10-21 (ADR-029 §3):** `create_type` takes `icon` (`{"glyph"}`, a Lucide glyph, no colour, required on a listed mint, healed onto an iconless row); `set_type_icon(space, type_key, icon)`; `create_object` / `update_object` take `icon` (`{"emoji"}` or `{"picture"}`, the object's own mark).

**Amended 2026-09-17 (ADR-029 §3/§4):** `create_object` takes `type` (default `page`) and `collections`; the membership verbs `set_type`, `add_to_collection`, `remove_from_collection`, `trash`, `restore`; `list_collections` and `create_collection` (the tag composite); `list_types` hides the meta rows; the property surface (`list_properties`, `add_property`, `patch_property`, `set_option`, `remove_option`, `reorder_property`, `delete_property`) takes a type OR a collection; `attach_type` / `detach_type` are gone; `ensure_bundle(root_type=, root_collections=)`, `bundle_child(type_key=, collections=)`.

**Amended 2026-09-08 (ADR-027 §3/§5):** `create_object(…, parent=, folder=)`, `move_object`, `list_children` (the wiki tree); `list_apps`, `list_available_apps`, `setup_app` (the catalog); `links`, `backlinks_everywhere`; `collection`; `list_properties` loses `include_archived`, `archive_property` is gone. The toolcaller's runtime context carries the installed apps of the agent space and of `currentUserSpace`.

Evidence: `run_87d61b0379144eed`. `any@v1`'s API lived on a `[setup]`
handle, so §3's inventory showed one line — `client()` — and the real
surface reached the model only through a hand-maintained skill copy,
which drifted (the search envelope was omitted; the model iterated the
envelope's keys). Exactly the duplication failure this ADR exists to
prevent, caused by the one place the renderer couldn't see.

- **Agent-facing tool modules expose a flat function surface.** The
  primary API is public module-level functions — every one of them
  renders into `## Tools` by §3 with no renderer change. In `any@v1`
  the surface is GENERATED (amendment 2026-09-24, BOB-160): each
  `_Client` method marked `@_public(kind, scoped=True, listed=True)`
  becomes a module function carrying the method's docstring and
  signature (`self` dropped, the first parameter renamed `spaceConfig`
  when scoped), spanned with the parameter-keyed input the hand-written
  wrappers recorded. One definition per method, the doc on the code;
  internal `self.` calls stay unspanned. The `setup`
  kind stays legal for genuinely stateful handles (e.g. `memory@v1`),
  but an API meant for the standing prompt must not hide behind one.
- **`spaceConfig` is the explicit per-call context.** Every
  space-scoped `any@v1` function takes it as the FIRST argument: a
  space id string, or a mapping carrying `spaceId` (the view shape)
  or `id` (a `list_spaces()` row) — both pass through unchanged, so
  query results and bound globals are directly usable. Account-level
  functions (`list_spaces`, `create_space`) take none.
  **Amended 2026-08-04 (dev task A20)**: the string form is a space
  id or NAME — spaces resolve by name the way types resolve by xKey:
  a memoized per-run `list_spaces` catalog, exact then casefold-unique
  match over active spaces, refresh-once-on-miss; an unknown name
  errors listing every space, an ambiguous one lists the collisions.
  Id-shaped strings skip the catalog; an empty catalog (degenerate
  envs) passes the string through. `get_space("dev")` doubles as the
  explicit resolver. Space rows are TRIMMED to model-usable fields —
  push-notification key material, `settings`, index pointers, icon,
  author hash never enter model context (`raw=True` returns wire
  rows). **Amended 2026-09-09**: name resolution is an ARGUMENT
  convenience only — inside an `any://` URI the space segment is the
  id. The text writers (`put_markdown`, `append_markdown`,
  `edit_markdown` newText, `chat_send` text + attachment links) judge
  every typed link (`o/`, `f/`, `m/`, `s/`) they ship: a missing or
  non-id space segment is reported under `warnings` (naming the id
  when the segment is a known space name) and as a printed
  `warning:` line. They never rewrite or refuse the body — the
  content is the caller's verbatim, and a refusal in `chat_send`
  would drop the toolcaller's own reply, which rides the same call.
  Legacy bare forms (`any://<oid>`, `any://<sid>/<oid>`) pass.
- **Omission errors transparently.** A first argument that cannot be a
  space ref (empty or whitespace-bearing string — prose that landed in
  the spaceConfig slot — or a non-string non-mapping) raises a
  `TypeError` naming the accepted forms and the bound globals — no
  implicit defaulting; "space always explicit" stands. Id SHAPE is
  server policy: a wrong single token still errors, server-side.
- **Bound space globals.** The toolcaller binds, per run, cell globals
  `currentUserSpace` (the view stamped on the user's message —
  `{spaceId, objectId?, view?}`, or `None` when the message carried
  none; rebound when a mid-run message brings a new one, ADR-005 §5)
  and `baoSpaceConfig` (`{spaceId, chatId}` of the agent's home
  space), plus `c` = `use("agent:any@v1")` so a copied recipe runs in
  a first cell. The same prelude marks `(spaceId, chatId)` as the chat
  the run answers in: `chat_send` there refuses anything but a progress
  bubble (`agent.done: false`) — the loop posts the reply itself
  through a private path, and a model-sent final duplicates it. "Here"/"this page" resolve against `currentUserSpace` in
  code the same way the prompt's view line resolves them in prose.
- **Internals**: connection (base url) and per-space catalog caches
  move to a module-private singleton; `client()` is removed. Callers
  that passed the client object now pass the module — same attribute
  surface, duck-type compatible for `(c, space)` binder params.

## Amendments

| ADR | Change |
|-----|--------|
| 002 §3 | `help` added to curated builtins as the `describe()` printer; stock pydoc help remains out |
| 002 §4 | `inspect` added to tier 1 |
| 004 | deploy format note: program objects carry source only |
| 005 §5 | tool-discovery amendment (2026-07-18) superseded by §1–§3; kind-at-point-of-choice and hide-by-underscore survive, hide-by-omission does not |
| 005 §5 | the view rides the message (2026-08-29): `currentUserSpace` is the message's `context`, `{spaceId, objectId?, view?}`, no `updatedAt` |
| 006 | program data contract = `program_source` + `name`/`version`/`any_tool`/`summary` |
| 008 | connector doc convention = docstrings (§1); folder layout loses `description.md`/`schema.md` |
| 009 | deploy pipeline per §6; `## Repos` contract reaffirmed unchanged |

## Consequences

- Zero-turn discovery for prompt-listed tools, one `help()` turn for
  repo connectors; the failure class in E4's traces (blocked
  `help`/`inspect`, guessed kwargs) cannot recur.
- Docs cannot drift from code — there is no second copy.
- Typed signatures become documentation the moment they are written.
- Compose runs every tool module's top level each run: small fuel
  cost, and the defs-and-constants convention becomes a contract
  (§3).
- Search no longer surfaces tool docs (§5, accepted).
- Migration order: kernel (§2) → toolcaller/`any@v1` (§3) → deploy
  (§4/§6) → server (§5) → connectors (github@v1 first: fold
  `schema.md` return-shape prose into docstrings under §1's budget —
  the pattern for the rest) → skills audit (§7) → any-ui.
