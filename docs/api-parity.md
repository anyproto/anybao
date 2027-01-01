# Full API parity — standing plan

The coverage manifest (`api/coverage.json`) tracks every `any` endpoint;
`make api-drift` keeps it honest. This doc is the standing plan for what
each uncovered endpoint needs and WHEN — so nothing is lost as the port
proceeds. Timing principle: **cutover only requires parity with
bobrik-watch (category B).** New capabilities (C) are demand-driven —
implemented when a use case or the owning milestone pulls them, not
speculatively.

## A. Harness-internal — `excluded` (never an agent facade)

The agent never calls these; harness plumbing does. Marked excluded in
the manifest with a reason (they must not count as agent-facing gaps):
health, shutdown, auth (GET/POST), account (GET) + account/metadata,
sync, sync-status (+ per-object + subscribe), debug (+ objects),
datasets + spaces/datasets, files/cache (+ free/sweep), delete-records,
raw spaces/modify (helper wraps it internally).

## B. Parity — old anyHelper had these; port before cutover (M4)

- **chat messages** — send / edit / delete / react / read + read-all.
  The agent posts to and manages chat. → chat facade (next).
- **editor blocks** — create / patch / delete + markdown/append.
  Atomic doc editing; append is how history/debug grow O(N). → editor
  facade (next).
- **types + properties creation** — POST types, POST types/:id/
  properties. The agent builds collections/schemas. → schema facade.
- **aggregate** — objects/aggregate + per-object aggregate. Grouping /
  counting. → aggregate facade.
- **query/subscribe + objects/query/subscribe** — live reads; mostly
  the HARNESS (watcher) not an agent facade → harness, not helper.
- **spaces**: PATCH (metadata), DELETE, POST (create), sync,
  properties/get, query, spaces/query — space management; partial agent
  need (create/rename), rest harness.

## C. New capabilities — old harness lacked; demand-driven (M5/M6)

- **ui/commands** (POST + subscribe) — agent drives the connected UI
  (open_space / open_object). Real agent capability (old bobrik `ui`
  tool). → **implementing now** (M4, cheap + good UX).
- **files v2** (attach / download / list / status / pin / retry /
  offload / query / stats) — shipped AFTER the old harness. High future
  value (uploaded docs, images, generated files). **When:** first real
  file use case, or M6 "capabilities the rewrite pays for."
- **identities** (list / get / subscribe) — contacts directory. The
  entity-canonicalization anchor for memory/graph (§4c). **When:** M5.
- **unread/read-tracking** — read-all, messages/:id/read; unread COUNTS
  are already readable as chat-object fields via query. Messenger-aware
  agent. **When:** with the chat facade if cheap, else M6.
- **members / acl / invites / one-to-one / register-incoming** —
  collaboration/sharing; mostly human/UI ops. Thin agent exposure ever.
  **When:** M6 or on-demand. Drift 2026-08-01 added to this group:
  invite accept/decline, guest-key mint/revoke (owner-side overlay op —
  today done via the `any` CLI, `docs/repo-overlay-e2e.md`).

## C13. Drift refresh 2027-01-01 (pin → any main `f1ee006f`, 8 commits after v0.9.0, a running server on that build, `/v1/openapi.json`)

169 paths, 213 endpoint keys: 16 added, 0 removed, 35 re-fingerprinted.
`anyrt drift` is clean. The pin covers any v0.7.3 to v0.9.0 and #403.
No route, response field or parameter is gone. The comparison covers
the specs, the server docs and the anybao code; the `any@v1` helpers
were not run against the new server.

**Added (16), all excluded**

- **Keys and app tokens (any #395), 10** — `GET` / `POST /keys`,
  `GET /keys/me`, `PUT` / `DELETE /keys/:id`, `GET` / `POST
  /key-requests`, `PUT /key-requests/:id`, `POST
  /key-requests/:id/collect`, `POST /tokens`. Access control of the
  local API: the user approves a key in a client, never the agent.
- **Child spaces (any #356), 6** — `GET /spaces/:id/children`, `POST
  /spaces/:id/retry-push`, `DELETE /children/:childId`, `GET
  …/members`, `POST …/acl/ownership`, `POST …/acl/remove`. No agent
  use case yet.

**Re-fingerprinted (35)**

- **Space rows** — `parentSpaceId` and `refusal` on list, get, create,
  join, invite accept and one-to-one; `parentSpaceId` on the create
  body.
- **Sync plan** — `plan_required` in the login state (`/health`,
  `/auth`), the space sync state and the file state; `planRequired` in
  the file stats. The `file_info` and `file_stats` docstrings name them.
- **Local API auth** — `tokensRequired` on `GET /health`; `sig` and
  `401` on the file content and icon reads.
- **ACL bodies** — `oldOwnerPerm` and `newOwner` are required on
  ownership, `identities` on remove. The helpers send them already.
- **Small additions** — `childSpaces` on the account limits,
  `rotationPending` on the members reply, `Retry-After` on the `409` of
  invite create, guest key and direct add.
- **New documented statuses** — `403`, `404`, `409`, `500` or `503` on
  the space, ACL, invite, guest-key and access-code routes.

**Open** — each is its own change, none is done here:

1. `no_space_state` (`serve.rs`) maps only `synced` and `offline`. An
   account with no agent space and no sync plan stays in `checking`.
2. `anyrt` sends no token. A server with `auth.requireTokens` on (off
   by default) refuses its calls with `401 token.invalid`.
3. `_trim_space_row` (`any@v1`) drops `refusal` and `parentSpaceId`: bao
   cannot see why the network refused a space.

## C12. Drift refresh 2026-12-11 (pin → any v0.7.2 `8c16517f`, scratch server on that build, `/v1/openapi.json`)

156 paths: 2 added, 2 removed. 197 endpoint keys: 3 added, 2 removed,
37 re-fingerprinted. `anyrt drift` is clean. The pin covers any
v0.5.0 to v0.7.2. Every change to a kept route adds something; no
field and no route that anybao calls is gone. One client change comes
with this pin: a normalized read of `any@v1` drops
`any.directCollections` (below).

**Removed (2)** — `GET /spaces/derived`, `POST /spaces/derived/{name}`
(any #369). The manifest entries are deleted; the agent space is the
row marked `anySpaceType` (ADR-006 §0).

**Added (3), all excluded**

- `DELETE /auth/login` — discards a login that waits for its first
  sync. Harness auth/boot.
- `POST` / `DELETE /account/deletion` — request and cancel the deletion
  of the account from the network. A client flow, never an agent call.

**Re-fingerprinted (37)**

- **Nested collections (any #377)** — `parentId` on the collection
  create and `PATCH` bodies and on the rows of `GET …/collections` and
  `GET …/collections/:c`. Create also documents `404` and `410` (the
  parent), `PATCH` documents `409 collection.cycle`. Membership is
  split: `any.directCollections` is the synced field, `any.collections`
  is derived (the direct collections and their ancestors). `any@v1`
  writes membership only through the membership routes and the
  `collections` key of an object create, so the split changes no write.
  A filter on `any.collections` matches the members of child
  collections too.
  **Held back on purpose:** `create_collection` and `patch_collection`
  do not send `parentId`, and no docstring names it. A normalized read
  drops `any.directCollections` (ADR-029 §2). The UI has no nesting
  yet (the user's call, 2026-12-11); bao learns it when the UI does.
  Checked on a scratch v0.7.2 server: the `any@v1` collection calls
  pass, also against a nested collection made with a raw request.
- **Space upgrade gate (any #381)** — `upgradeRequired` on `SpaceInfo`
  (list, get, create, join, invite accept, one-to-one). `anySpaceType`
  shows on the same rows; the runtime reads it since any #369.
  `POST /spaces` documents `409 space.derived_exists`.
- **Store epoch (any #376)** — `storeEpoch` on every query reply
  (space, objects, datasets, files, devices, local).
- **Login state (any #374)** — `login` on `GET /health`, `GET /auth`
  and `POST /auth`; `GET /auth` takes `?wait`. `GET /account` carries
  `deletion`.
- **Chat (any #362)** — the edit body takes `attachments`; an edit
  replaces the attachments of the message.
- **Search** — `scoreScale` on the reply (`recall@v1` and
  `autorecall@v1` read it already).
- **Debug (any #376)** — `health` on the space debug reply; parked
  changes and upgrade marks on the object debug reply.
- **Processes** — `embedding` on a process row.
- **New documented statuses, no shape change** — `409` on
  `GET …/files/:f/content` (any #358: content that is not there
  answers `409`, not an empty `2xx`), `409` on the two bundle reads,
  `404` and `409` on `POST …/modify`, `404` on
  `POST …/properties/:o/set/:t` and on acl accept / decline, `403` on
  the guest-key routes and on `DELETE …/objects/:o`.

**Not in the spec, open** — each is its own change, none is done here:

1. A newer release that writes into a shared space makes the space
   read-only on older servers: `upgradeRequired: true`, and a synced
   write answers `409 sdk.crdt_version_newer` with `details.scope:
   "space"`. The server docs tell a client to stop its background
   writes there. The runtime has no handling for either. It does not
   block v0.7.2, the newest CRDT version; it must land before the next
   CRDT wire or format bump.
2. A subscriber must drop its cached rows when `storeEpoch` changes.
   The runtime does not read `storeEpoch`.
3. `edit_message` and the new `attachments` key: not checked.
4. The blob read path and the `409` of file content: not checked.
5. `parentId` in `any@v1`: waits for the UI (above). That change
   also owns two things. `remove_from_collection` on a parent does
   nothing and reports success when the object is filed only under a
   child. `list_collections` and `get_collection` show `parentId` as a
   raw id.

## C11. Drift refresh 2026-11-17 (pin → any 35c15512, scratch server on that build, `/v1/openapi.json`)

156 paths, none added, none removed; 33 endpoint keys
re-fingerprinted. `anyrt drift` is clean.

**Re-fingerprinted (33)** — one change on each: the route documents
`410 object.deleted`. An id of a deleted object, type or collection
answers `410`; an id that the device does not know, or does not have
yet, answers `404`.

- types: `GET/PATCH/DELETE …/types/:t`, their properties, parts and
  datasets (fields, indexes);
- collections: `GET/PATCH/DELETE …/collections/:c` and their
  properties;
- objects: `DELETE …/objects/:o`, `POST …/properties/:o/type/:t`,
  `…/set/:t`, `…/collections/:c`;
- bundles: `POST …/bundles` and `…/bundles/:b/children`, for a
  deleted `rootType`, `rootCollections` entry or child type.

`any@v1` uses the split on a read: an object that names an unlisted
type or collection asks `GET …/types/:id` or `…/collections/:id` once
for each id, and offers deletion only on `410` (ADR-010 §8).

## C10. Manifest audit 2026-11-16 (the manifest against the call sites)

`anyrt drift` compares fingerprints. It does not check that a helper
name is true, and it accepts a route with neither a helper nor an
exclusion. This audit compared every route with the HTTP call sites of
`any@v1` and of the host client (`anyapi.rs`). 196 routes: 81 mapped,
61 excluded, 54 with neither.

**Corrected**

- 11 routes had a call site and no helper name: `delete_file`,
  `delete_property`, `find_identities`, `get_identity`, `list_files`,
  `patch_property`, `create_space`, `aggregate` (records), and the
  host's `delete_space`, `get_properties`, `subscribe_dataset`.
- 4 routes were excluded and called all the same: `me`,
  `list_search_scopes`, `delete_records`, `modify`.
- 6 routes named a helper that no code carries (chat edit / delete /
  react, editor block create / patch / delete). They have no helper
  now.
- 2 names were wrong (`get_object`, `register_device`).

**The worklist** — the target is a helper for every route below; one
row is one change, each with its ADR line and a rig test. The order
goes from reads to the writes that cannot be undone.

Rows 1 to 10 are done (✓), one commit for each row; ADR-010 §8 lists
the helpers. Row 9 has no guest call that deletes a space. After
them every route has a helper or an exclusion: none has neither.

| # | Row | Routes | Kind |
|---|---|---|---|
| 1 ✓ | Object history | `GET …/history`, `/history/:v`, `/history/:v/datasets/:d/records/:r`, `/history/diff` | read |
| 2 ✓ | Single reads | `GET …/objects/:o`, `…/types/:t`, `…/collections/:c`, `…/members/me`, `…/members/:i` | read |
| 3 ✓ | Account | `GET /account/limits`, `GET …/read-state/unread`, `GET /identities/:i/icon`, `GET/PUT/DELETE /account/icon`, `GET/PUT /local-discovery`, `PATCH …/settings` | read + write |
| 4 ✓ | Chat messages | edit, delete, react; `…/read`, `…/reactions-read`, `…/chat/read-all` | write |
| 5 ✓ | Editor blocks | `POST …/blocks`, `PATCH` / `DELETE …/blocks/:b` | write |
| 6 ✓ | Datasets | space-level `…/datasets/query`, `/aggregate`; declared indexes (create, delete); `PATCH …/fields/:f` | read + write |
| 7 ✓ | Files | `GET …/files/stats`, `…/files/:f/status`; `pin`, `offload`, `retry`; `POST …/objects/:o/files/query` | read + write |
| 8 ✓ | Definitions | `PATCH …/collections/:c`, `DELETE …/bundles/:b` | write |
| 9 ✓ | Spaces | `PATCH …/spaces/:s`, `POST /spaces/query`, one-to-one (create, register-incoming, accept, decline), a guest `delete_space` | write, one that cannot be undone |
| 10 ✓ | Sharing | acl (add, remove, permissions, ownership, self-remove, stop-sharing, decline, cancel-join), invites (list, get, delete one, delete all, accept, decline), guest key (create, delete) | write, ask first |
| 11 — | Streams (excluded for now) | the seven `…/subscribe` routes (identities, spaces, members, files ×2, objects, datasets) | needs a design: a guest program has no stream primitive |

Not on the worklist: the 46 routes excluded as host or operator
plumbing (the local trace store, auth, health, shutdown, debug,
sync-status, push, the file cache, device management, the part
routes that ADR-027 §2 replaces).

## C9. Drift refresh 2026-11-16 (pin → any 1dd612cb, v0.4.1 + 29, a running server on that build, `/v1/openapi.json`)

156 paths, 10 added, none removed; 16 endpoint keys added, 30
re-fingerprinted. `anyrt drift` is clean.

**Mapped (2)** — `DELETE …/types/:t` (`delete_type`) and `DELETE
…/collections/:c` (`delete_collection`), ADR-029 §4. Both delete the
definition only: the objects keep the dead id in `any.type` /
`any.collections` and their values under it.

**Excluded, each pending a helper (14)** — none is excluded for
good; the guest surface is to cover every one:

- account avatar `GET/PUT/DELETE /account/icon` and `GET
  /identities/:i/icon`, `GET /account/limits`, `GET/PUT
  /local-discovery`, `GET …/read-state/unread`;
- `DELETE …/bundles/:b` (uninstall);
- declared dataset indexes `POST …/datasets/:d/indexes`, `DELETE
  …/indexes/:i` — program plumbing, pending a `_`-private helper
  beside `create_dataset`;
- `POST …/datasets/query[/subscribe]`, `POST …/datasets/aggregate` —
  the space-level read of a shared dataset across its objects,
  pending a helper.

**Re-fingerprinted (30)** — every change adds to a contract, none
removes a field or a route:

- markdown versions: `GET/PUT/PATCH …/markdown` and `…/markdown/append`
  answer `version`; `PUT` takes the version it edited from and answers
  `409 markdown.conflict`. The version is for human editors. The
  guest surface writes without it by design: a page is a CRDT, so
  writes merge, and the version history keeps every state;
- declared indexes on every dataset listing and draft (`GET /datasets`,
  `GET …/datasets`, `GET …/types/:t/datasets`, `GET/POST …/parts`,
  `POST …/parts/:p/datasets`, `POST …/bundles`, `GET /catalog[/:u]`);
  the catalog bundles also gain `supersedes` / `superseded` and
  `collection.meta`;
- `POST …/search` hits carry `match`; `GET …/sync-status` carries
  `globalPeers`; `GET /devices` claims carry `target`; `GET
  /debug/p2p` carries the global (account) transport; `GET
  /local/collections` takes `count`;
- new documented error replies: `409` on object create, property set,
  delete-records, guest-key and three acl routes; `410` on object
  create, file attach and space join; `403` on invites; `404` on
  device activate; `500` / `507` on auth.

**Not in the spec.** The pin describes routes and bodies, never the
keys of a returned row: the root `chat` group (a chat's unread
counters) and the row-root instants are invisible to `anyrt drift`.
`any@v1` names them by hand (`_SERVER_GROUPS`, `_ROW_ROOT_KEYS`).

## C8. Drift refresh 2026-09-17 (pin → any b5be51c, scratch server on that build, `/v1/openapi.json`)

any PR #247 "types and collections" (ADR-029): an object has ONE type
(`any.type`) and any number of collections (`any.collections`);
attach / detach are gone. 146 paths, 6 added, 2 removed; 11 endpoint
keys added, all mapped to the guest surface of ADR-029 §4 —
`GET/POST …/collections` (`list_collections` / `create_collection`),
`…/collections/:c/properties*` (the one property surface, routed by
the owner kind: `list_properties`, `add_property`, `patch_property`,
`delete_property`), `POST …/properties/:o/type/:t` (`set_type`),
`POST/DELETE …/properties/:o/collections/:c` (`add_to_collection` /
`remove_from_collection`; the bin = `trash` / `restore`);
`GET`/`PATCH …/collections/:c` pending (patch only if `patch_type`
is on the surface, ADR-029 open question 1). 2 keys removed with
their helpers (`attach_type` / `detach_type`). 11 pre-existing routes
re-fingerprinted for the reshaped bodies: object create (`type` /
`collections`), bundles ensure (`rootType` / `rootCollections`) and
children (`type`), type create / list / get / patch (no `weight`),
type property add, catalog list / get / setup (`collectionId`).

## C7. Drift refresh 2026-09-16 (pin → any feat/syn-252-local-export, scratch server on that build, `/v1/openapi.json`)

any SYN-252: the local store exports named collections as one file
and imports them (`GET /v1/local/export`, `POST /v1/local/import`) —
the trace store's way off a reporter's machine (BOB-80). 142 paths, 3
added: the two export routes (excluded — host `anyapi::local_export`
for the desktop's diagnostics zip + `any local import`; no guest
route) and `POST /account/access-code` (client onboarding, excluded).
5 pre-existing routes refreshed with the same reshaping class as C6
(catalog, health, bundles, search — spec-only, no client change).

## C6. Drift refresh 2026-09-10 (pin → any ffd2147, scratch server on that build, `/v1/openapi.json`)

any SYN-234 (PR #230): swag rendered every `json.RawMessage` as its
underlying `[]byte`, so the spec described descriptors, raw records and
record arrays as integer arrays; the server now describes them as
objects (a root `.swaggo` override + `swaggertype:"object"` on the
PATCH `set` maps, pinned by `TestSwaggerShapes`). 139 paths, none
added or removed; 38 routes changed and every one of the 50 changed
sites is that reshaping. Spec-only: the Go types and the wire did not
move, the any client always read these as JSON values. Fingerprints
refreshed, no mapping or exclusion touched.

- **Descriptor / record fields** `[]integer` → `object` (34 sites):
  `xFormat` (property create/list/get, dataset field add/list/patch),
  `layout` (type list/get/create/patch, bundles ensure, catalog),
  part `ui` (parts add/list/patch), `record` (object get, properties
  get, local get/update, history record), dataset `schema`, event
  `data`, history diff `before`/`after`. The free-form ones (event
  data, diff leaves) now carry the SearchText-style note: the schema
  shows the object form, the wire takes any JSON value.
- **Record arrays** `[][]integer` → `[]object` (10 sites): every
  `records` array on the query / aggregate responses (spaces, objects,
  datasets, devices, the local store).
- **PATCH `set` maps** drop the `[]integer` value schema (5 sites:
  blocks, datasets, dataset fields, parts, properties); `PATCH
  …/types/:typeId` `meta` becomes the same free bag as on create.

## C5. Drift refresh 2026-09-08 (pin → any 5d709c8, rig :7142 `/v1/openapi.json`)

The parts / modules / catalog break (ADR-027; the port plan
`any-parts-catalog-port-plan.md`). 139 paths. `anyrt drift` is clean
and `make api-drift` now runs in CI (the `runtime` job).

- **Removed** (routes gone from the server, mappings dropped): the
  eight pre-collection editor routes (`…/editor/markdown[/append]`,
  `…/editor/blocks[/:id]`) and `POST …/types/:typeId/datasets`.
- **Mapped**: the editor routes under `…/editor/{collection}/…` →
  the same helpers as before (`anyclient.get_markdown` /
  `put_markdown`, `helper.get_markdown` / `put_markdown` /
  `edit_markdown` / `append_markdown` / `create_block` /
  `patch_block` / `delete_block`); `POST …/types/:typeId/parts` →
  `anyclient.add_part` / `helper._create_dataset` (one part per
  store); `PATCH …/types/:typeId` → `anyclient.patch_type` (hidden
  harness types); `POST /catalog/:usecaseId/setup` →
  `anyclient.catalog_setup` / `helper.setup_app`; `GET /catalog` →
  `helper.list_available_apps`; `GET …/objects/:o/links` →
  `helper.links`; `GET /backlinks` → `helper.backlinks_everywhere`.
- **Excluded**: `GET /catalog/:usecaseId` (the list carries every
  usecase), `GET …/types/:typeId/parts` (the flat datasets listing is
  the read), `PATCH` / `DELETE …/parts/:partId` and
  `POST …/parts/:partId/datasets` (stores are declared inline and
  additive), `PATCH …/datasets/:defId/fields/:fieldId` (pending a
  helper).
- **Changed contract, fingerprint refreshed**: 15 routes — object
  delete (`object.derived_undeletable`), health (`crdtVersion`),
  dataset discovery (`owners`/`module`/`shared` for `typeId`),
  backlinks (`{object, parts}` edges), type list/get/create
  (`hidden`, `weight`, `layout`, `includeHidden`), the datasets
  listing (`key`, `collection`, `module`, `partId`), dataset field
  add, property create (`xFormat`, no `format`/`xKind`/`meta.pos`),
  bundles ensure (`parts`/`properties`/`xKey`/…), object create (no
  `nav`), cancel-join.

## C4. Drift refresh 2026-09-04 (pin → any a176029, staging-clean :7141 `/v1/openapi.json`)

Closes BOB-66 (the 30 routes C3 left untriaged) plus 13 routes new
since the C3 pin. `anyrt drift` is clean.

- **Changed contract, fingerprint refreshed only**: 14 routes. Chat
  message send carries `agent.outcome`, `context`, `control` (ours:
  ADR-005 §5, the outcome/hard-break work); search gains optional
  `passages` / `maxData` and per-hit passages in the reply (additive —
  a capability `helper.search` can expose on demand); every query route
  types `projection` values as integers and the space query adds
  optional `includeDeleted` (no wire change); type property creation
  gains `xKind` (adopted); auth + shutdown carry mode, capabilities and
  the `X-Any-Control-Token` header (SYN-169 — harness routes, see the
  open item below).
- **Mapped** (existing callers, recorded): processes ×5 →
  `list_processes` / `cancel_process` / the `_process_*` wrappers
  behind progress@v1; bundles ×5 → `ensure_bundle` / `list_bundles` /
  `get_bundle` / `bundle_child` / `resolve_loser`; datasets GET/POST/
  PATCH/DELETE → `list_datasets` / `create_dataset` (POST + in-place
  PATCH) / `remove_dataset` — program plumbing, `_`-private on the
  flat surface (ADR-010 §1, ADR-017 §1): the chat agent never sees a
  dataset DECLARATION, only records through query / upsert_records /
  delete_records; `POST /spaces/:id/upsert` →
  `upsert_records`; properties attach/detach → `attach_type` /
  `detach_type` (the C2 mapping, lost in C3 when the path parameter
  was renamed); `POST /events` → `open_in_ui` (+ serve); derived
  spaces GET / POST-by-name → host `list_derived_spaces` /
  `create_derived_space`; devices GET / PUT me / activate → the host's
  ADR-015 election client.
- **Excluded**: `/local/*` ×13 (the ADR-023 trace store — host anyapi
  only, no guest route); `DELETE /auth` (harness auth/boot); devices
  DELETE / query / query-subscribe (client device management);
  `GET /events/subscribe` (client push plumbing).
- **Present, pending a helper** (the history-routes form): dataset
  field POST/DELETE (bao should be able to add/remove a field — today
  `create_dataset` replaces the whole list; a helper is wanted) and
  `GET /spaces/:id/objects/:objectId` (`get_object` reads through the
  query route; the plain GET has no consumer).
- **Open items from this pass**: (1) a guest `list_devices` so bao can
  tell the user which devices exist, which is active and how to
  switch (needs a UI settings page or the chat trigger to surface it);
  (2) dataset field helpers (above). `POST /shutdown` needing the
  control token on a managed server touches nothing here: anyrt never
  calls it.

## C3. Drift refresh 2026-08-27 (pin → any 20708cd, staging :7134 `/v1/openapi.json`)

- **Removed** (stale mappings, routes gone from the server): agent/brain,
  agent/memory (+ item PATCH/DELETE), objects/:id/agent/chunks,
  objects/:id/agent/turns, ui/commands (+ subscribe). Their consumers
  moved to userspace datasets (ADR-017) — `append_turn` /
  `create_chunk` write through `modify`, not a dedicated route.
- **Changed contract, fingerprint refreshed only**: 21 routes (ACL
  family, spaces create/join/get/list/delete/settings, one-to-one,
  account, `GET /datasets`, push/token). Diffed the helper-mapped ones
  (`GET /spaces`, `GET /spaces/:id`, `POST /spaces/join`, `acl/accept`,
  `POST /spaces`, `DELETE /spaces/:id`): operation bodies identical
  except `DELETE /spaces/:id` gaining a documented 409 — description /
  component churn, no wire change.
- **push/token** (POST/DELETE): excluded as *not exposed yet* — client
  push plumbing, no agent use case so far.
- **Uncovered, untriaged**: 30 new routes (bundles, datasets, devices,
  processes, events, derived spaces, attach/detach, upsert, object GET)
  — tracked in BOB-66.

## C2. Drift refresh 2026-08-01 (pin → any@main afa3ed4)

21 new endpoints triaged; `POST /spaces/join` contract change (documented
400 envelope + 409 guest-token-already-tracked) was already handled in
`serve.rs probe_or_join_overlay` — fingerprint refreshed only.

- **Mapped**: objects/:id/backlinks → `anyclient.backlinks` (any@v1
  `any.backlinks` — shipped ahead of the pin); enrich/apply → enrich@v1
  (guest http, the one direct-URL call); `PATCH`/`DELETE`
  types/:id/properties/:propId + properties/:id/attach|detach/:typeId
  → any@v1 `patch_property`/`set_option`/`remove_option`/
  `archive_property`/`delete_property`/`attach_type`/`detach_type`
  (ADR-022 §4; guest-direct, no host passthrough — the host client
  has no consumer).
- **Excluded**: debug/p2p (diagnostic); push/token GET/POST/DELETE +
  push/subscriptions (client push plumbing, UI-side).
- **Unmapped, demand-driven** (C): object **history** ×4 (version
  history/diff — future "what changed" capability); `PATCH
  spaces/:id/settings` (space management); chat
  **reactions-read** (read-tracking group); `DELETE files/:fileId`
  (files v2 group).

## D. M5-owned (not generic helper facades)

- **agent/memory** (POST/PATCH/DELETE) + **agent/brain** — the recall/
  write tools, wrapped by the recall tool in M5.
- **agent/turns + agent/chunks** — anyclient methods already added;
  consumed by the M4 history writer, not an agent facade.

## Future: ephemeral pub/sub for the thinking badge (note, 2026-07-08)

The "bao is thinking" badge and live progress narration currently ride
chat messages with `done:false` (progress bubbles, ADR-005). A
forthcoming **any-sync pub/sub** primitive (send events WITHOUT storing
a CRDT change) is the right long-term home: transient "thinking" /
progress signals should be ephemeral events, not persisted chat writes
that accumulate and sync. **Keep as-is for now** (progress bubbles);
revisit the thinking-badge + interim narration on top of pub/sub when it
lands. Same shape as the UI-command channel's at-most-once ephemerality
(plan §18) — a natural fit.
