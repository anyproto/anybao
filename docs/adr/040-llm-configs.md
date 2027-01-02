# ADR-040: LLM configs — named model endpoints as records, and the roles that point at them

Status: **Proposed** (2027-01-02)
Date: 2027-01-02
Builds on: ADR-005 §1 (tier rows, traits, backends), ADR-006 §3 (the
`agent_config` store, seeds, `config.*` effects), ADR-017 §0 (derived
store types, the config anchor), ADR-021 (credential refs)
Amends: ADR-005 §1.1 (a tier row can point at a config), ADR-006 §3
(`config.set` takes several rows), ADR-017 §0 (the config store type has
a second dataset; how a store type gains a dataset)

The owner ordered the implementation in the same pull request, so this
text and the code are reviewed together.

## Context

A model endpoint exists only as the value of a role key
(`llm.tier.codegen`). It has no name, no label and no list, so Settings
cannot offer the user's own endpoint, a program cannot reuse one or pass
one of its own, and the catalog of offered models lives in the client.

## Decision

### 1. One config = one record

A **config** is one named model endpoint: one record of the dataset
`llm_configs`. The record id is the config id, `[a-z][a-z0-9_.-]*`, at
most 64 characters.

| field | kind | meaning |
|---|---|---|
| `name` | string | the label a client shows |
| `kind` | string | `system` (shipped, written by the runtime only) or `user` |
| `owner` | string | who wrote a user record: `settings`, `bao`, or a program spec |
| `group` | string | the provider label a client groups by |
| `provider`, `model`, `base_url`, `backend`, `profile` | string | as in ADR-005 §1.1 |
| `api_key_ref` | string | a credential REF (`<namespace>.key.<name>`); absent = a keyless server |
| `traits`, `options` | object | as in ADR-005 §1.1 |
| `stream` | boolean | as in ADR-005 §1.2 |
| `timeout` | not declared | a number or `{idle, total}`, as in ADR-005 §1.2 |
| `pairs` | object | `{classify?, vision?}`: the config ids that serve these roles when this config becomes the default; an absent key = this config serves the role itself |
| `listed` | boolean | `false` = a companion or a former catalog model; absent = `true` |
| `pos` | number | the order in a list; a record without it sorts after, by `name` |
| `note` | string | one caveat line |
| `archived` | boolean | `true` = deleted |
| `catalogVersion` | number | system records: the catalog version that wrote the record |
| `updatedAt` | datetime | user records: a label; no logic compares or sorts on it |

- The **endpoint fields** are `provider`, `model`, `base_url`,
  `api_key_ref`, `backend`, `profile`, `traits`, `options`, `stream`,
  `timeout`.
- A record never holds key material. The key is a credential row
  (ADR-021); the record names its ref. Two things count as key material:
  text with the shape of a key in any string or field name (a known key
  prefix, a JWT, a bearer value, a user or a key parameter in a URL), and
  a field named like a key at any depth. In the id, `name`, `owner` and
  `api_key_ref` a run of 32 letters and digits counts too. The host
  refuses such a write (§5) and `llm@v1` refuses it before any call (§6),
  by the same patterns; no message quotes the value.
- Delete is `archived: true` (`deleteBy: none`, so no id burns). Readers
  skip an archived record. A later save under the same id writes
  `archived: false`.
- The dataset holds chat-model endpoints only. A search provider
  (ADR-008 §3) and a judge wire (ADR-030) stay rows of `agent_config`.

### 2. Storage

`llm_configs` is a dataset of the config store type `bao/type/config/v1`,
as its own part (part key = dataset key), and its records live on the
config anchor `bao/config/v1`: `idRule: user`, `deleteBy: none`,
`skipHistory`, `dynamic: true`, every declared field `mutableBy: any`.
Two devices that edit different fields of one record keep both edits.

The draft is part of the constant install request of the type (ADR-017
§0). The server declares a part that the root lacks when it adopts the
bundle, under ids derived from the root and the part key, so devices
that do this while apart write the same records. That needs an `any`
server of v0.8.0 or later.

The dataset is optional at boot. When the server does not list it after
the install, the runtime logs one warning and starts: reads answer from
the embedded catalog (§3), a role row answers with its copy (§4), and
`llmconfig.set` is refused.

### 3. The catalog

`runtime/src/llm_catalog.json` (embedded, like `config_defaults.json`) is
`{version, configs: [record]}`: the models bao ships with, each a record
of `kind: system`. Its ids are `<provider id>.<model>`; a companion that
is offered nowhere on its own is `<main id>.classify` or
`<main id>.vision`.

The runtime writes each catalog entry whose stored record is missing or
carries a lower `catalogVersion`. One write names every field of §1: the
value where the entry has one, an unset for each other field. The store
merges per field, so when two devices write two catalog versions apart,
one version wins whole, and the newer runtime rewrites an older winner at
its next try. Equal or higher is left alone, so an older runtime does not
take the catalog back. The write carries no time, so
every device writes the same record. A user record that holds the id of a
catalog entry is never touched.

A serve writes the catalog when it is the active device (ADR-015) and the
space reports `synced` or `plan_required` (an account without a sync
plan). It tries at boot and every 10 seconds until that holds, then
hourly. The bootstrap of a new agent space (ADR-006 §0) writes the catalog
beside the soft seeds in any state.

- Accepted risk: a device that has not received a user record can write a
  system record over it when the id of that record joins the catalog.
- A catalog entry with no record reads from the embedded catalog, as a
  config key with no row reads its default (ADR-006 §3).
- An entry that leaves the catalog keeps its record. The runtime archives
  it once no role points to it.
- Any change of the file raises `version`.

### 4. Roles

A **role** is a job that needs a model. It is a row `llm.tier.<role>` of
`agent_config`: `codegen` (chat), `classify` (background judgments),
`vision` (file reads), and any name a program defines. Its value is a
**pointer with a copy**:

```json
{"config": "claude.sonnet-5-6",
 "provider": "anthropic", "model": "claude-sonnet-5-6",
 "base_url": "https://api.anthropic.com",
 "api_key_ref": "llm.key.anthropic"}
```

- The reader follows `config` to the live record, so an edit of the
  record reaches every role that points to it. The copy (every endpoint
  field the record holds; `api_key_ref: null` for a keyless one) answers
  when the record is missing, archived or incomplete (no known `provider`,
  no `model` or no `base_url`): a broken pointer never stops a chat turn.
  A runtime that does not know `config` or the effects of §5 uses the copy.
- An edit of the copy beside `config` would change nothing, so
  `config@v1.set` refuses a value whose endpoint fields differ from the
  record's. `null` equals absent, and a slash at the end of `base_url`
  does not count. The stored row written back as it is passes.
- A row without `config` is a complete endpoint and is used as it is
  (ADR-005 §1.1).
- `default` is an alias of `codegen`. The default config is the one
  `llm.tier.codegen` points to; there is no second marker.
- **Use as default** writes three rows in one `modify`: `codegen` → the
  config, `classify` → `pairs.classify` or the config, `vision` →
  `pairs.vision` or the config. Any other role is one row. Each config
  it points at must be complete.
- The `thinking: off` default of `classify` (ADR-005 §1.3) belongs to the
  role and applies to a pointer too. It is never part of a config: no
  resolved, derived or saved config holds it. One config can therefore
  serve chat with reasoning and background jobs without it.
- Roles and config ids share one namespace (§6), and a name has one
  meaning. `default`, `codegen`, `classify`, `vision`, `judge` and the
  role of any live `llm.tier.<role>` row are refused as the id of a saved
  config. `use_config` refuses a role name that is the id of a live
  config.
- `judge` takes no pointer: it is another wire (ADR-030).

**Seed.** The role rows of `config_defaults.json` are pointers at catalog
entries.

**Linking.** The runtime adds `config` to a `codegen` / `classify` /
`vision` row without one when a catalog entry has the same endpoint
fields, all of them: a row with its own `options`, `traits` or `backend`
stays as it is. `classify` and `vision` prefer the `pairs` of the config
that `codegen` names. It skips a key that the config file hard-seeds. The
value of a row is one field, so a stale device could undo a newer choice;
therefore only the active device links, and only while the space reports
`synced`, or `plan_required` on an account with one device. It starts a
minute after boot and then runs hourly. A row that is not linked works as
it is.

### 5. Effects

| effect | class | result |
|---|---|---|
| `llmconfig.get {id}` | read | `{value: record \| null}`, archived records included |
| `llmconfig.list {kind?}` | read | `{records: [record]}`, archived records included |
| `llmconfig.set {id, fields}` | mutate | writes the named fields of a user record; `null` unsets one; stamps `kind: user` and `updatedAt` |
| `config.set {values: {key: value, …}}` | mutate | several `agent_config` rows in one `modify`; the rules of `config.set {key, value}` hold for each key |

- Without a store (`anyrt run`) the reads answer from the catalog and the
  write is refused, as with `config.get` / `config.set`.
- A read returns the fields of §1 and no other. Whole numbers come back
  as integers.
- `llmconfig.set` refuses with `ConfigError`: a malformed id, a `system`
  record or catalog id, a field outside §1, key material (§1), an
  `api_key_ref` that is not a ref, and `archived: true` while a role row
  points to the id.

### 6. `llm@v1`

A **config ref** is a role name, `"default"`, a config id, or a dict of
endpoint fields that is used as given and never saved. A string is looked
up as a role row first, then as a config id.

| call | does |
|---|---|
| `chat(…, config=ref)`, `read(…, config=ref)`, `profile(ref)` | run on the ref; `tier=` alone is an alias that takes any ref |
| the same with `config=ref` and `tier="<role>"` | `config` names the endpoint, `tier` the role whose default traits (§4) apply; a trait of the config wins |
| `config(ref="default")` | the resolved endpoint as a dict, with `id`, `name`, `kind`, `pairs` when it has them; a key appears as its ref only |
| `configs(kind=None)` | `[{id, name, kind, group, provider, model}]` in list order, without archived records |
| `derive(ref="default", **changes)` | a new dict: the endpoint with `changes` over it; `None` drops a field; saves nothing |
| `save_config(id, config, name=None, owner="bao")` | creates or replaces a user record; `config` is a ref, and a string also gives its `pairs`, `group` and `note`. A replace keeps the old `name` and no other old field; a save over an archived record keeps none |
| `remove_config(id)` | archives a user record that no role points to |
| `use_config(id, role="default")` | points a role at a config (§4) |

An ad-hoc dict and a config to save pass the same checks before any call:
known fields only, a known `provider`, `model` and `base_url` present, the
traits, backend and profile rules of ADR-005, and no text that looks like
a key. A failure is a `ConfigError`.

Host binding is unchanged (ADR-021 §7, §8): a config that names a
declared ref with another host fails with `secret_host_mismatch`.

### 7. Programs and triggers

A program takes its model from `args.llm`, a config ref, and from
`args.tier` when `llm` is absent. A trigger record therefore selects a
model with `args: {"llm": "<id or role>"}` or with an inline dict. The
chat loop, `subagent@v1` and the background jobs follow this rule.

A background job has a role of its own (`classify`). It passes `args.llm`
as `config=` and its role (`args.tier`, or its own) as `tier=` (§6), so it
runs without reasoning on any endpoint, and chat on the same config keeps
its reasoning.

Bao may create, change and switch configs on its own, the authority
`config.set` gives it over role rows.

## Consequences

- The client renders its model list from records and keeps no catalog.
- A catalog change ships with the runtime, next to the parity fixtures and
  the price table (ADR-006 §8).
- Each model call on a pointer row reads one more record.
- A local endpoint (`http://127.0.0.1:…`) is a synced record like any
  other, though its address means something on one device only.
