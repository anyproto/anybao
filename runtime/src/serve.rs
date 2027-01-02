//! `anyrt serve` — the outer loop: ensure space/chat/anchor, resolve
//! overlays from the space (space-only, ADR-009 §5 — `anyrt deploy`
//! is the publish step; the kernel is embedded), then watch the chat
//! (SSE; the snapshot seeds the unanswered-message backlog, ADR-009
//! §8), tick triggers, and answer the localhost control API.
//! Conversations and trigger runs are guest programs through the
//! shared cage.

use crate::anyapi::{AnyError, Client};
use crate::broker::{
    Broker, DeclaredCredentials, PresenceState, SecretSource, SharedMailbox, SharedPresence,
};
use crate::config::Config;
use crate::resolver::{AnyModuleResolver, ModuleResolver};
use crate::routes::Classifier;
use crate::runner::{run_program, Cage, RunOutcome};
use crate::trace::TraceWriter;
use crate::tracestore::TraceStore;
use crate::triggers::machine::{Device, Event, Why, Write};
use crate::triggers::{
    chat_watch_trigger, desired_event_sources, event_args, event_source, event_space,
    is_chat_watch, owned_chat_watch, rollup, standing_triggers, trigger_to_record, ChatInput,
    EventSource, LiveRun, RunResult, Scheduler, Trigger, WatchAction, Watcher, CHAT_MESSAGES,
    CHAT_WATCH_ID,
};
use anyhow::{Context, Result};
use anyrt_oauth::rows::{Change, Rows};
use anyrt_oauth::Token;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tracing::{debug, error, info, warn};

/// The chat loop's program spec — the "conversation" class for
/// retention (ADR-023 §6).
pub const CHAT_PROGRAM: &str = "agent:toolcaller@v1";

fn now_s() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs_f64()
}

/// The value of `anySpaceType` that marks the account's agent space
/// (ADR-006 §0).
pub const AGENT_SPACE_TYPE: &str = "bao";
/// The name `bootstrap` gives the agent space it creates.
pub const AGENT_SPACE_NAME: &str = "Bao";

fn space_active(sp: &Value) -> bool {
    sp.get("status").map(|s| s == "active").unwrap_or(true)
}

/// The mark of a space row: `anySpaceType` on a `SpaceInfo`, or
/// `settings.anySpaceType` on a raw row of the space-list query.
fn space_mark(sp: &Value) -> Option<&str> {
    sp["anySpaceType"]
        .as_str()
        .or_else(|| sp.pointer("/settings/anySpaceType").and_then(Value::as_str))
}

/// A `createdAt` value in milliseconds since the epoch: an RFC 3339
/// instant (the server renders it in the device's zone, so the text
/// does not sort by time across a clock change), a number of seconds,
/// or a `{"$date": …}` wrapper. A row with none sorts last.
fn created_ms(v: &Value) -> i64 {
    match v {
        Value::String(s) => chrono::DateTime::parse_from_rfc3339(s)
            .map(|t| t.timestamp_millis())
            .unwrap_or(i64::MAX),
        Value::Number(n) => n.as_f64().map(|s| (s * 1000.0) as i64).unwrap_or(i64::MAX),
        Value::Object(o) => o.get("$date").map(created_ms).unwrap_or(i64::MAX),
        _ => i64::MAX,
    }
}

/// The agent space of an account, from its space list (ADR-006 §0):
/// the active row marked `anySpaceType: "bao"`. With more than one, a
/// regular space comes before a derived one, then the earliest
/// `createdAt`, then the lower `id`. Pure, so an embedder applies the
/// same rule to the list it holds.
pub fn pick_agent_space(rows: &[Value]) -> Option<String> {
    rows.iter()
        .filter(|sp| space_active(sp) && space_mark(sp) == Some(AGENT_SPACE_TYPE))
        .filter_map(|sp| {
            let id = sp["id"].as_str().filter(|s| !s.is_empty())?;
            Some((
                sp["derived"] == json!(true),
                created_ms(&sp["createdAt"]),
                id.to_string(),
            ))
        })
        .min()
        .map(|(_, _, id)| id)
}

/// Find the agent space; never create one (ADR-006 §0). `redefined`
/// is `Config::agent_space`: a name or an id that replaces the mark
/// with a strict lookup. `None` = this device holds no such space.
pub fn resolve_agent_space(c: &Client, redefined: Option<&str>) -> Result<Option<String>> {
    let rows = c.list_spaces(None)?;
    Ok(match redefined {
        Some(want) => rows
            .iter()
            .find(|sp| (sp["name"] == want || sp["id"] == want) && space_active(sp))
            .and_then(|sp| sp["id"].as_str().map(str::to_string)),
        None => pick_agent_space(&rows),
    })
}

/// Where `anyrt run` files its trace when it names no space (ADR-023
/// §1): the agent space, resolved only.
pub fn agent_trace_space(c: &Client, cfg: &Config) -> Result<String> {
    warn_redefined(cfg);
    resolve_agent_space(c, cfg.agent_space.as_deref())?.context(
        "run: the trace lands in a space's local store (ADR-023 §1) and this account has \
         no agent space — pass --from-space or bao.space in --config, or run \
         `anyrt bootstrap` first",
    )
}

/// The warning for a config that names the agent space itself
/// (ADR-006 §0). Every path that reads `Config::agent_space` logs it
/// once: the setting is for tests, and a line left over from an older
/// config silently replaces the lookup by the mark.
pub fn warn_redefined(cfg: &Config) {
    if let Some(name) = &cfg.agent_space {
        warn!(
            "[agent] space = {name:?} REDEFINES the agent space: the runtime looks this name \
             or id up and ignores the space that the account marks as its agent space. This \
             is for tests. Remove the line unless you need another space on purpose."
        );
    }
}

/// What a redefined lookup did, against the space the account marks —
/// `None` when the two agree (or the read failed: it says nothing).
fn redefined_note(c: &Client, want: &str, found: Option<&str>) -> Option<String> {
    let marked = pick_agent_space(&c.list_spaces(None).ok()?);
    match (found, marked.as_deref()) {
        (Some(f), Some(m)) if f != m => Some(format!(
            "the redefined agent space {want:?} is {f}; the account's marked agent space \
             {m} is NOT used"
        )),
        (None, Some(m)) => Some(format!(
            "no active space answers the redefined name {want:?}, and the account's marked \
             agent space {m} is ignored — remove `[agent] space` from the config to use it"
        )),
        (None, None) => Some(format!(
            "no active space answers the redefined name {want:?}"
        )),
        _ => None,
    }
}

/// Strict lookup by name or id — `run --from-space` and `trace` must
/// not mint a space on a typo. The name `bao` names the agent space:
/// the marked row answers first (a bootstrapped space is named `Bao`,
/// an old derived one `bao`), then the name scan.
pub fn find_space(c: &Client, name_or_id: &str) -> Result<String> {
    let rows = c.list_spaces(None)?;
    if name_or_id == AGENT_SPACE_TYPE {
        if let Some(id) = pick_agent_space(&rows) {
            return Ok(id);
        }
    }
    for sp in &rows {
        if (sp["name"] == name_or_id || sp["id"] == name_or_id) && space_active(sp) {
            return Ok(sp["id"].as_str().unwrap_or_default().to_string());
        }
    }
    anyhow::bail!("space not found: {name_or_id:?} (nothing here creates one)")
}

/// The space's general chat — the catalog's `general-chat` usecase
/// (ADR-027 §1): `POST /v1/catalog/general-chat/setup` adopts or
/// installs the one chat, on a root DERIVED from the bundle id —
/// identical on every device and member, computed offline, so the
/// chat can never fork (chat content cannot be merged across objects,
/// so a fork must be impossible rather than resolvable). The server
/// answers `409 bundle.not_ready` until the space's registry has
/// reached this device; that is retried briefly here, and for as long
/// as it takes by the supervisor (ADR-006 §0).
/// A non-derived root is a server this runtime does not support:
/// serve stops naming the object. The catalog route is REQUIRED — a
/// server without it is unsupported (no-backcompat).
fn general_chat(c: &Client, space: &str) -> Result<String> {
    let mut last_err = None;
    for _ in 0..5 {
        match c.catalog_setup("general-chat", space) {
            Ok(reply) => {
                let bundle = &reply["bundles"][0]["bundle"];
                let root = bundle["rootId"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .context("general-chat setup reply carries no rootId")?;
                if bundle["derived"] != json!(true) {
                    anyhow::bail!(
                        "derived general chat not found in space {space}: the catalog's \
                         general-chat is bound to non-derived chat object {root}"
                    );
                }
                return Ok(root.to_string());
            }
            Err(e) if e.status == 409 => {
                info!("boot: general chat not ready ({e}) — retrying in 2s");
                last_err = Some(e);
                std::thread::sleep(Duration::from_secs(2));
            }
            Err(e) => return Err(e).context("general-chat catalog setup"),
        }
    }
    Err(last_err.unwrap()).context("general chat never became ready")
}

/// The host-written agent stores (ADR-017 §0/§1, ADR-027 §2): anyrt
/// registers the `bao/v1` bundle and derives + declares ONLY what it
/// writes before guest code can run — config, secrets, triggers,
/// runs. Brain and chat logs are guest-owned (any@v1 ensures them
/// lazily). Every store is a part of its type; the collection each
/// one lives in is read back from the declaration, never composed.
pub struct AgentStores {
    pub config: String,
    pub secrets: String,
    pub triggers: String,
    /// `bao/runs/v1` — the synced per-run summaries (ADR-023 §1)
    pub runs: String,
    /// the collections (`<typeId>_<key>`) the four stores' records live in
    pub config_ds: String,
    /// the LLM config records, beside the rows; `None` = this server
    /// does not list the dataset (ADR-040 §2)
    pub llm_ds: Option<String>,
    pub secrets_ds: String,
    pub triggers_ds: String,
    pub runs_ds: String,
}

/// The collection a type's dataset lives in, read off the datasets
/// listing (`None` = the type declares no such key).
pub fn dataset_collection(
    c: &Client,
    space: &str,
    type_id: &str,
    key: &str,
) -> Result<Option<String>> {
    Ok(c.list_datasets(space, type_id)?
        .iter()
        .find(|d| d["key"] == key)
        .and_then(|d| d["collection"].as_str())
        .map(str::to_string))
}

/// The collection of a harness store addressed by type xKey + dataset
/// key — for stores another writer declares (the guest's `agent_log`).
/// `None` when the type or the key is not there yet.
pub fn store_collection(
    c: &Client,
    space: &str,
    type_xkey: &str,
    key: &str,
) -> Result<Option<String>> {
    let Some(tid) = c
        .list_types(space)?
        .into_iter()
        .find(|t| t["xKey"] == type_xkey)
        .and_then(|t| t["id"].as_str().map(str::to_string))
    else {
        return Ok(None);
    };
    dataset_collection(c, space, &tid, key)
}

/// Additive field reconcile of a declared (non-dynamic) store (ADR-021
/// §2): a field the draft declares that the existing definition lacks
/// is added; nothing is removed or retyped. Best-effort — a failure
/// only means the newest stamps are rejected until the server catches
/// up, and is logged as such.
fn reconcile_fields(c: &Client, space: &str, type_id: &str, existing: &Value, draft: &Value) {
    let Some(def_id) = existing["id"].as_str() else {
        return;
    };
    let have: Vec<&str> = existing["fields"]
        .as_array()
        .map(|fs| fs.iter().filter_map(|f| f["key"].as_str()).collect())
        .unwrap_or_default();
    let key = draft["key"].as_str().unwrap_or("?");
    for field in draft["fields"].as_array().into_iter().flatten() {
        let Some(k) = field["key"].as_str() else {
            continue;
        };
        if have.contains(&k) {
            continue;
        }
        match c.add_dataset_field(space, type_id, def_id, field) {
            Ok(_) => info!("store {key}: declared field {k} added"),
            Err(e) => warn!("store {key}: could not add declared field {k} ({e})"),
        }
    }
}

/// bundle_child with the same brief `bundle.not_ready` retry policy as
/// the chat ensure (winner's tree still syncing to this device).
fn bundle_child_retry(
    c: &Client,
    space: &str,
    bundle: &str,
    seed: &str,
    type_id: &str,
) -> Result<String> {
    let mut last_err = None;
    for _ in 0..5 {
        match c.bundle_child(space, bundle, seed, type_id, &[]) {
            Ok(reply) => {
                return reply["objectId"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .map(str::to_string)
                    .context("bundle child returned no objectId");
            }
            Err(e) if e.status == 409 => {
                last_err = Some(e);
                std::thread::sleep(Duration::from_secs(2));
            }
            Err(e) => return Err(e).context(format!("bundle child {seed}")),
        }
    }
    Err(last_err.unwrap()).context(format!("bundle child {seed} never became ready"))
}

/// The `bao/v1` bundle: adopt-or-install, brief `bundle.not_ready`
/// retry (same class as the chat ensure). A created root on purpose:
/// the server's registry gate keeps a downloaded space from minting a
/// second one, and a derived root could never be uninstalled. The
/// root is a plain document: type `page` (ADR-029 §7), filed nowhere.
fn ensure_harness_bundle(c: &Client, space: &str) -> Result<()> {
    let mut last_err = None;
    for _ in 0..5 {
        match c.ensure_bundle(space, "bao/v1", "bao", "page", &[], false) {
            Ok(_) => return Ok(()),
            Err(e) if e.status == 409 => {
                info!("boot: bao/v1 bundle not ready ({e}) — retrying in 2s");
                last_err = Some(e);
                std::thread::sleep(Duration::from_secs(2));
            }
            Err(e) => return Err(e).context("bao/v1 bundle ensure"),
        }
    }
    Err(last_err.unwrap()).context("bao/v1 bundle never became ready")
}

/// The device-local collection of the bao space that holds one
/// pending row per anchor between its set-type and the end of its
/// copy (ADR-017 §0, "The rewire"): `{id: <anchor>, from, key}`.
const REWIRE_COLL: &str = "anyrt_rewire";

/// The one type an object carries.
fn object_type(c: &Client, space: &str, object_id: &str) -> Result<String> {
    c.get_properties(space, object_id)
        .with_context(|| format!("read the type of {object_id}"))?
        .pointer("/record/any/type")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .with_context(|| format!("{object_id} carries no type"))
}

/// Every live record a store object holds in one collection, paged.
fn query_all(c: &Client, space: &str, object_id: &str, collection: &str) -> Result<Vec<Value>> {
    const PAGE: usize = 500;
    let mut out: Vec<Value> = Vec::new();
    let mut seen: BTreeSet<String> = BTreeSet::new();
    loop {
        let page = c.query(
            space,
            object_id,
            collection,
            &json!({"sort": ["id"], "limit": PAGE, "offset": out.len()}),
        )?;
        let got = page.len();
        let mut fresh = 0;
        for rec in page {
            let Some(id) = rec["id"].as_str() else {
                continue;
            };
            if seen.insert(id.to_string()) {
                out.push(rec);
                fresh += 1;
            }
        }
        if got < PAGE || fresh == 0 {
            return Ok(out);
        }
    }
}

/// A record as a copy sends it: the id and the server's `_…` meta are
/// dropped, every other value goes as read — no conversion of dates
/// or numbers. With `declared`, only those fields (a declared dataset
/// refuses a whole call for one undeclared field).
fn copy_value(rec: &Value, declared: Option<&[String]>) -> Value {
    let mut out = Map::new();
    for (k, v) in rec.as_object().into_iter().flatten() {
        if k == "id" || k.starts_with('_') {
            continue;
        }
        if declared.is_some_and(|d| !d.iter().any(|f| f == k)) {
            continue;
        }
        out.insert(k.clone(), v.clone());
    }
    Value::Object(out)
}

/// Copy the records an anchor holds under its old type into the store
/// type's collection (ADR-017 §0, "The copy"): only ids the new
/// collection does not hold, one call per record, rejections logged.
fn copy_store(
    c: &Client,
    space: &str,
    anchor: &str,
    from_type: &str,
    to_type: &str,
    key: &str,
) -> Result<()> {
    let Some(src) = dataset_collection(c, space, from_type, key)? else {
        info!("rewire {key}: the old type {from_type} declares no such dataset; nothing to copy");
        return Ok(());
    };
    let to_defs = c.list_datasets(space, to_type)?;
    let def = to_defs
        .iter()
        .find(|d| d["key"] == key)
        .with_context(|| format!("store type {to_type} declares no {key}"))?;
    let dst = def["collection"]
        .as_str()
        .with_context(|| format!("store {key} lists no collection"))?;
    if src == dst {
        return Ok(());
    }
    let declared: Option<Vec<String>> = (def["dynamic"] != json!(true)).then(|| {
        def["fields"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|f| f["key"].as_str().map(str::to_string))
            .collect()
    });
    let old = query_all(c, space, anchor, &src)?;
    let have: BTreeSet<String> = query_all(c, space, anchor, dst)?
        .iter()
        .filter_map(|r| r["id"].as_str().map(str::to_string))
        .collect();
    let (mut copied, mut refused) = (0, 0);
    for rec in &old {
        let Some(id) = rec["id"].as_str() else {
            continue;
        };
        if have.contains(id) {
            continue;
        }
        let value = copy_value(rec, declared.as_deref());
        let reply = c
            .upsert_record(space, anchor, dst, id, &value)
            .with_context(|| format!("rewire {key}: copying {id}"))?;
        match reply["rejections"].as_array().filter(|r| !r.is_empty()) {
            Some(rejections) => {
                refused += 1;
                warn!("rewire {key}: {id} was refused ({})", json!(rejections));
            }
            None => copied += 1,
        }
    }
    info!(
        "rewire {key}: {copied} of {} record(s) copied from {src} to {dst} \
         ({} already there, {refused} refused)",
        old.len(),
        old.len() - copied - refused
    );
    Ok(())
}

/// Move one anchor to its store type (ADR-017 §0, "The rewire").
/// `copy_key` = the dataset whose records move with it; `None` for
/// the runs anchor, whose history is not copied. The pending row is
/// written before the set-type — the point after which the anchor no
/// longer names its old type — and deleted after the copy, so a stop
/// in between is completed by the next start.
fn rewire_anchor(
    c: &Client,
    space: &str,
    anchor: &str,
    store_type: &str,
    copy_key: Option<&str>,
) -> Result<()> {
    let coll = Client::local_coll(space, REWIRE_COLL);
    let pending = c
        .local_get(&coll, anchor)
        .ok()
        .and_then(|row| row["from"].as_str().map(str::to_string));
    let carried = object_type(c, space, anchor)?;
    if pending.is_none() && carried == store_type {
        return Ok(());
    }
    let from = match pending {
        Some(from) => from,
        None => {
            c.local_ensure(&coll, &[])
                .context("rewire: the pending collection")?;
            c.local_upsert(
                &coll,
                &[json!({"id": anchor, "from": carried, "key": copy_key})],
            )
            .context("rewire: writing the pending row")?;
            carried.clone()
        }
    };
    if carried != store_type {
        c.set_object_type(space, anchor, store_type)
            .with_context(|| format!("rewire: set the type of {anchor}"))?;
        info!("rewire: anchor {anchor} moved from type {from} to {store_type}");
    }
    if let Some(key) = copy_key {
        copy_store(c, space, anchor, &from, store_type, key)?;
    }
    c.local_delete(&coll, Some(&[anchor.to_string()]), None)
        .context("rewire: clearing the pending row")?;
    Ok(())
}

/// A store's collection, read off its type's declaration.
fn store_ds(c: &Client, space: &str, type_id: &str, key: &str) -> Result<String> {
    dataset_collection(c, space, type_id, key)?
        .with_context(|| format!("store {key} declared but not listed"))
}

/// Ensure everything the host writes in an agent space (ADR-017 §0):
/// the `bao/v1` bundle, the three derived store types (old plain
/// types retired), the four anchors (moved to the store types, their
/// records copied) and their display names. Idempotent; serve runs it
/// on every start and the bootstrap once. It writes no seed.
pub fn provision_agent_stores(c: &Client, space: &str) -> Result<AgentStores> {
    ensure_harness_bundle(c, space)?;
    let cfg_t = ensure_store_type(c, space, &CONFIG_TYPE)?;
    let sec_t = ensure_store_type(c, space, &SECRETS_TYPE)?;
    let trg_t = ensure_store_type(c, space, &TRIGGER_TYPE)?;
    let stores = AgentStores {
        config: bundle_child_retry(c, space, "bao/v1", "bao/config/v1", &cfg_t)?,
        secrets: bundle_child_retry(c, space, "bao/v1", "bao/secrets/v1", &sec_t)?,
        triggers: bundle_child_retry(c, space, "bao/v1", "bao/triggers/v1", &trg_t)?,
        runs: bundle_child_retry(c, space, "bao/v1", "bao/runs/v1", &trg_t)?,
        config_ds: store_ds(c, space, &cfg_t, CONFIG_KEY)?,
        llm_ds: dataset_collection(c, space, &cfg_t, LLM_CONFIGS_KEY)?,
        secrets_ds: store_ds(c, space, &sec_t, SECRETS_KEY)?,
        triggers_ds: store_ds(c, space, &trg_t, TRIGGERS_KEY)?,
        runs_ds: store_ds(c, space, &trg_t, RUNS_KEY)?,
    };
    rewire_anchor(c, space, &stores.config, &cfg_t, Some(CONFIG_KEY))?;
    rewire_anchor(c, space, &stores.secrets, &sec_t, Some(SECRETS_KEY))?;
    rewire_anchor(c, space, &stores.triggers, &trg_t, Some(TRIGGERS_KEY))?;
    rewire_anchor(c, space, &stores.runs, &trg_t, None)?;
    // Display names only — every consumer resolves these anchors by
    // bundle seed, never by name (ADR-017 §0), but a derived object
    // materializes nameless and is illegible in the UI (and a nameless
    // triggers anchor has already baited an agent into minting a
    // name-discoverable duplicate the trigger loop never reads).
    for (id, name) in [
        (&stores.config, "agent-config"),
        (&stores.secrets, "agent-secrets"),
        (&stores.triggers, "agent-triggers"),
        (&stores.runs, "agent-runs"),
    ] {
        ensure_child_name(c, space, id, name)?;
    }
    Ok(stores)
}

/// The config store of a space as a one-shot run reads it (ADR-017
/// §0: `run --from-space` resolves only): the `bao/config/v1` anchor
/// and the collection of the type that anchor CARRIES — the store
/// type on a space a current serve has started on, an old plain type
/// before that. Installs, renames and rewires nothing. `None` = no
/// `bao/v1` bundle, or no config store type yet. The last part is the
/// `llm_configs` collection, when the type declares it (ADR-040 §2).
pub fn resolve_config_store(
    c: &Client,
    space: &str,
) -> Result<Option<(String, String, Option<String>)>> {
    let reg = c.list_bundles(space).context("bundles registry")?;
    let root_of = |id: &str| {
        reg["bundles"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|b| b["id"] == json!(id))
            .and_then(|b| b["rootId"].as_str())
            .map(str::to_string)
    };
    if root_of("bao/v1").is_none() {
        return Ok(None);
    }
    // the child route needs a type; it applies only to a child that
    // does not exist yet
    let type_hint = match root_of(CONFIG_TYPE.bundle) {
        Some(t) => Some(t),
        None => c
            .list_types(space)?
            .into_iter()
            .find(|t| t["xKey"] == CONFIG_TYPE.xkey)
            .and_then(|t| t["id"].as_str().map(str::to_string)),
    };
    let Some(type_hint) = type_hint else {
        return Ok(None);
    };
    let anchor = bundle_child_retry(c, space, "bao/v1", "bao/config/v1", &type_hint)?;
    let carried = object_type(c, space, &anchor)?;
    let Some(ds) = dataset_collection(c, space, &carried, CONFIG_KEY)? else {
        return Ok(None);
    };
    let llm_ds = dataset_collection(c, space, &carried, LLM_CONFIGS_KEY)?;
    Ok(Some((anchor, ds, llm_ds)))
}

/// Idempotent display-name stamp: read first so a no-op boot appends
/// no change to the child's tree.
fn ensure_child_name(c: &Client, space: &str, object_id: &str, want: &str) -> Result<()> {
    let current = c
        .get_properties(space, object_id)
        .with_context(|| format!("read child properties {object_id}"))?
        .pointer("/record/any/name")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if current == want {
        return Ok(());
    }
    c.set_properties(space, object_id, "any", &json!({"name": want}))
        .with_context(|| format!("name child {object_id}"))?;
    Ok(())
}

/// The Anthropic API key's config key — the record id/`key` on the config
/// object AND the `secrets` map ref the llm effect resolves (config
/// defaults declare `api_key_ref: "llm.key.anthropic"`).
const ANTHROPIC_SECRET_REF: &str = "llm.key.anthropic";

/// The host stores' dataset KEYS (ADR-027 §2) — the part/dataset key
/// on each store's type. Records live in the collection the
/// declaration reports (`<typeId>_<key>`, `AgentStores::*_ds`); no
/// read or write names a key on the wire.
const CONFIG_KEY: &str = "agent_config";
/// The named model endpoints (ADR-040), a second part of the config type.
const LLM_CONFIGS_KEY: &str = "llm_configs";
/// The secrets store's key + its value field: the dedicated home of
/// account-scoped secrets (ADR-021 §4), split out of `agent_config` so
/// the broker can block guest reads of the secrets object (ADR-021
/// §7.1) while the config object stays guest-readable.
const SECRETS_KEY: &str = "agent_secrets";
const SECRETS_FIELD: &str = "value";
const TRIGGERS_KEY: &str = "agent_triggers";
const RUNS_KEY: &str = "agent_runs";

/// One host store type (ADR-017 §0): the root of a DERIVED type
/// bundle, so every device of the account computes the same type id.
pub struct StoreType {
    /// the bundle id — new with this shape, never installed otherwise
    pub bundle: &'static str,
    pub xkey: &'static str,
    pub name: &'static str,
    /// the dataset drafts, one part each (the part key = the dataset key)
    datasets: fn() -> Vec<Value>,
}

pub const CONFIG_TYPE: StoreType = StoreType {
    bundle: "bao/type/config/v1",
    xkey: "agent_config",
    name: "Agent Config",
    datasets: || vec![config_draft(), llm_configs_draft()],
};
pub const SECRETS_TYPE: StoreType = StoreType {
    bundle: "bao/type/secrets/v1",
    xkey: "agent_secrets",
    name: "Agent Secrets",
    datasets: || vec![secrets_draft()],
};
pub const TRIGGER_TYPE: StoreType = StoreType {
    bundle: "bao/type/trigger/v1",
    xkey: "agent_trigger",
    name: "Agent Trigger",
    datasets: || vec![triggers_draft(), runs_draft()],
};
/// The three host store types, in install order.
pub const STORE_TYPES: [&StoreType; 3] = [&CONFIG_TYPE, &SECRETS_TYPE, &TRIGGER_TYPE];

// Declared fields carry behavior (a declared field needs a kind);
// everything free-form rides the `dynamic` keyspace — undeclared
// fields are any-typed and freely mutable. Every declared field is
// `mutableBy: any`: a write-once field does not converge when two
// devices write one id while apart (ADR-017 §0).

/// `agent_config`: `{key, value}` rows, synced only (ADR-006 §3).
/// `deleteBy: none` — "unset" writes `value: null`, so no id burns.
fn config_draft() -> Value {
    json!({
    "key": CONFIG_KEY, "displayName": "Agent Config",
    "idRule": "user", "deleteBy": "none", "skipHistory": true,
    "dynamic": true,
    "fields": [
        {"key": "key", "kind": "string", "mutableBy": "any"},
    ]})
}

/// `llm_configs`: one record per named model endpoint (ADR-040 §1, §2).
/// The server derives the ids of a declaration from its content, and a
/// pinned value that differs between two devices makes the dataset
/// invalid on both: an existing line here never changes.
fn llm_configs_draft() -> Value {
    let field = |key: &str, kind: &str| json!({"key": key, "kind": kind, "mutableBy": "any"});
    json!({
    "key": LLM_CONFIGS_KEY, "displayName": "LLM Configs",
    "idRule": "user", "deleteBy": "none", "skipHistory": true,
    "dynamic": true,
    "fields": [
        field("name", "string"),
        field("kind", "string"),
        field("owner", "string"),
        field("group", "string"),
        field("provider", "string"),
        field("model", "string"),
        field("base_url", "string"),
        field("api_key_ref", "string"),
        field("backend", "string"),
        field("profile", "string"),
        field("traits", "object"),
        field("options", "object"),
        field("stream", "boolean"),
        // `timeout` is a number or an object: dynamic, not declared
        field("pairs", "object"),
        field("listed", "boolean"),
        field("pos", "number"),
        field("note", "string"),
        field("archived", "boolean"),
        field("catalogVersion", "number"),
        field("updatedAt", "datetime"),
    ]})
}

/// `agent_secrets`: a system dataset — declared, not dynamic. The
/// value is ACCOUNT-scoped (synced — ADR-021 §4: any-sync encrypts
/// every change with the space's ACL read key, so a synced field is
/// end-to-end encrypted and the owner-only bao space is the at-rest
/// guarantee); a key entered on any device reaches the device running
/// the agent. `deleteBy: none` — a removed key is `status: "missing"`.
fn secrets_draft() -> Value {
    json!({
    "key": SECRETS_KEY, "displayName": "Agent Secrets",
    "idRule": "user", "deleteBy": "none", "skipHistory": true,
    "fields": [
        {"key": "key", "kind": "string", "mutableBy": "any"},
        {"key": "secret", "kind": "boolean", "mutableBy": "any"},
        {"key": SECRETS_FIELD, "kind": "string", "mutableBy": "any"},
        {"key": "status", "kind": "string", "mutableBy": "any"},
        {"key": "updatedAt", "kind": "datetime", "mutableBy": "any"},
        {"key": "label", "kind": "string", "mutableBy": "any"},
        {"key": "hosts", "kind": "array", "mutableBy": "any"},
        {"key": "help", "kind": "string", "mutableBy": "any"},
        {"key": "note", "kind": "string", "mutableBy": "any"},
        {"key": "requestedBy", "kind": "string", "mutableBy": "any"},
        {"key": "requestedIn", "kind": "string", "mutableBy": "any"},
        {"key": "requestedAt", "kind": "datetime", "mutableBy": "any"},
        {"key": "rejectedAt", "kind": "datetime", "mutableBy": "any"},
        {"key": "rejectedWith", "kind": "number", "mutableBy": "any"},
        // ADR-021 §8.4: the audit stamp, once per run per ref
        {"key": "lastUsedAt", "kind": "datetime", "mutableBy": "any"},
        // non-secret OAuth metadata rows (`.granted_scopes`, `.account`,
        // the bundled `.client_id`/`.client_secret`): `{value}`
        {"key": "meta", "kind": "object", "mutableBy": "any"},
    ]})
}

fn triggers_draft() -> Value {
    json!({
        "key": TRIGGERS_KEY, "displayName": "Agent Triggers",
        "idRule": "user", "deleteBy": "anyone", "skipHistory": true,
        "dynamic": true, "fields": []})
}

fn runs_draft() -> Value {
    json!({
        "key": RUNS_KEY, "displayName": "Agent Runs",
        "idRule": "user", "deleteBy": "anyone", "skipHistory": true,
        "dynamic": true, "fields": []})
}

impl StoreType {
    /// The install request — ONE constant per bundle: every device and
    /// every version sends the same `name`, xKey and `hidden`, because
    /// a later install can stamp the root again (ADR-017 §0).
    pub fn install_body(&self) -> Value {
        let parts: Vec<Value> = (self.datasets)()
            .into_iter()
            .map(|draft| json!({"key": draft["key"], "datasets": [draft]}))
            .collect();
        json!({"id": self.bundle, "name": self.name, "derived": true,
               "hidden": true, "xKey": self.xkey, "parts": parts})
    }

    /// The xKey an old plain type gets — computed from its id, so
    /// every device picks the same handle and no two collide.
    pub fn retired_xkey(&self, old_type_id: &str) -> String {
        format!("{}_old_{old_type_id}", self.xkey)
    }
}

/// How many holders of one xKey the install renames before it gives
/// up — the `409` names one holder per round.
const XKEY_RENAME_ROUNDS: usize = 16;

/// Install one store type and retire every plain type under its xKey
/// (ADR-017 §0, "The rename"). Returns the type id — the bundle's
/// derived root. Runs on every start: an adopt writes nothing, and a
/// device on an older runtime can mint a plain type at any time.
fn ensure_store_type(c: &Client, space: &str, spec: &StoreType) -> Result<String> {
    let body = spec.install_body();
    let mut root = None;
    for _ in 0..XKEY_RENAME_ROUNDS {
        match c.ensure_bundle_body(space, &body) {
            Ok(reply) => {
                root = reply["bundle"]["rootId"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .map(str::to_string);
                break;
            }
            Err((e, details)) if e.status == 409 && e.code == "type.xkey_conflict" => {
                let holder = details["existingTypeId"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .with_context(|| format!("{}: {e} names no type to rename", spec.bundle))?;
                retire_type(c, space, spec, holder)?;
            }
            Err((e, _)) => return Err(e).context(format!("{} install", spec.bundle)),
        }
    }
    let root = root.with_context(|| {
        format!(
            "{}: the xKey {:?} is still held after {XKEY_RENAME_ROUNDS} renames",
            spec.bundle, spec.xkey
        )
    })?;
    // cleanup: an adopt gets no xKey check, and plain types can arrive
    // (or be minted by an older runtime) after the install
    for t in c.list_types(space)? {
        let Some(tid) = t["id"].as_str() else {
            continue;
        };
        if t["xKey"] == spec.xkey && tid != root {
            retire_type(c, space, spec, tid)?;
        }
    }
    // the install declares every dataset itself; the runtime never
    // posts a part to a store type (a part that lands before the
    // bundle's own would keep them out for good). An adopt heals
    // absent parts, so a missing one fails this start and the next
    // ensure repairs it.
    let declared = c.list_datasets(space, &root)?;
    for draft in (spec.datasets)() {
        let key = draft["key"].as_str().unwrap_or_default();
        match declared.iter().find(|d| d["key"] == key) {
            Some(existing) => reconcile_fields(c, space, &root, existing, &draft),
            // the model answers without it: the catalog is embedded and
            // a role row holds a copy (ADR-040 §2)
            None if key == LLM_CONFIGS_KEY => warn!(
                "llm configs: the type {root} does not list the dataset {key:?} (an `any` \
                 server of v0.8.0 or later adds it); running on the built-in configs"
            ),
            None => anyhow::bail!(
                "{}: the type {root} does not list the dataset {key:?} yet",
                spec.bundle
            ),
        }
    }
    Ok(root)
}

fn retire_type(c: &Client, space: &str, spec: &StoreType, type_id: &str) -> Result<()> {
    let to = spec.retired_xkey(type_id);
    c.rename_type_xkey(space, type_id, &to)
        .with_context(|| format!("renaming the old {} type {type_id}", spec.xkey))?;
    info!(
        "store type: old {} type {type_id} renamed to {to}",
        spec.xkey
    );
    Ok(())
}

/// Config seeding (ADR-006 §3) — the seed passes of
/// [`bootstrap_secrets`], over the `agent_config` store (one `{key,
/// value}` row per dotted key). Nothing is loaded into the host: the
/// store is read through on every `config.get`.
///
/// 1. HARD seeds (`Config::config_overrides` — the config file's
///    `[config]` table / serve's `--config`): write-through — a stored
///    value that differs is overwritten. The per-rig lever. Every
///    start writes them.
/// 2. SOFT seeds (`config_defaults.json`): persisted only for keys with
///    no row. Only the bootstrap writes them (`soft`): a start on a
///    device that has not received the store yet must not write "if
///    missing". A key with no row reads its default at `config.get`.
///
/// Best-effort: a failed query or write warns and serve goes on (a
/// missing row then fails its `config.get` loudly, per key).
fn seed_config(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    hard: &BTreeMap<String, Value>,
    soft: bool,
) {
    let rows = match c.query(space, obj, dataset, &json!({})) {
        Ok(rows) => rows,
        Err(e) => {
            warn!("config store unavailable at seed time ({e})");
            return;
        }
    };
    let stored: BTreeMap<String, Value> = rows
        .iter()
        .filter_map(|r| {
            let k = r.get("key")?.as_str()?.to_string();
            Some((k, r.get("value")?.clone()))
        })
        .collect();
    for (key, value) in hard {
        if stored.get(key) == Some(value) {
            continue;
        }
        match upsert_config_row(c, space, obj, dataset, key, value) {
            Ok(()) if stored.contains_key(key) => info!("config: {key} overwritten (hard seed)"),
            Ok(()) => info!("config: {key} bootstrapped to store (hard seed)"),
            Err(e) => warn!("config: could not persist {key} ({e})"),
        }
    }
    if !soft {
        return;
    }
    for (key, value) in crate::config::config_defaults() {
        if hard.contains_key(&key) || stored.contains_key(&key) {
            continue;
        }
        match upsert_config_row(c, space, obj, dataset, &key, &value) {
            Ok(()) => info!("config: {key} bootstrapped to store (default)"),
            Err(e) => warn!("config: could not persist {key} ({e})"),
        }
    }
}

/// One synced upsert of a config row — per-path ops, no
/// read-merge-write (a concurrent UI save is never clobbered).
fn upsert_config_row(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    key: &str,
    value: &Value,
) -> Result<()> {
    upsert_config_rows(c, space, obj, dataset, &[(key.to_string(), value.clone())])
}

/// Several config rows in one change: a reader sees all or none.
fn upsert_config_rows(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    rows: &[(String, Value)],
) -> Result<()> {
    let records: Vec<Value> = rows
        .iter()
        .map(|(key, value)| {
            json!({"id": key, "upsert": true, "ops": [
                {"type": "$set", "path": "key", "value": key},
                {"type": "$set", "path": "value", "value": value}]})
        })
        .collect();
    c.modify(
        space,
        &json!({"objectId": obj, "dataset": dataset, "records": records}),
    )?;
    Ok(())
}

/// The serve-side agent-config store (ADR-006 §3): the config child's
/// `agent_config` dataset, read through per `config.get`, written per
/// `config.set`. One per serve, threaded into every Broker; no cache.
pub struct ServeConfigStore {
    client: Arc<Client>,
    space: String,
    obj: String,
    /// the `agent_config` collection (resolved at provisioning)
    dataset: String,
    /// the `llm_configs` collection; `None` = a run on a space no
    /// current serve has started on: reads answer from the catalog
    llm_dataset: Option<String>,
}

/// Write changes of config records; a per-record rejection under a 200
/// is a failure.
fn modify_llm_configs(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    records: &[Value],
) -> Result<()> {
    if records.is_empty() {
        return Ok(());
    }
    let reply = c.modify(
        space,
        &json!({"objectId": obj, "dataset": dataset, "records": records}),
    )?;
    if let Some(rej) = reply["rejections"].as_array().and_then(|r| r.first()) {
        anyhow::bail!("the store rejected a config record: {rej}");
    }
    Ok(())
}

/// A query without a limit returns the first 100 records; the server
/// caps a limit at 1000.
fn all_records() -> Value {
    json!({"limit": 1000})
}

impl ServeConfigStore {
    pub fn new(
        client: Arc<Client>,
        space: &str,
        obj: &str,
        dataset: &str,
        llm_dataset: Option<&str>,
    ) -> Self {
        Self {
            client,
            space: space.to_string(),
            obj: obj.to_string(),
            dataset: dataset.to_string(),
            llm_dataset: llm_dataset.map(str::to_string),
        }
    }

    /// Every `agent_config` row as `{key: value}`.
    fn rows(&self) -> Result<BTreeMap<String, Value>> {
        let rows = self
            .client
            .query(&self.space, &self.obj, &self.dataset, &all_records())?;
        Ok(rows
            .iter()
            .filter_map(|r| Some((r["key"].as_str()?.to_string(), r["value"].clone())))
            .collect())
    }

    fn llm_records(&self) -> Result<Vec<Value>> {
        let Some(ds) = &self.llm_dataset else {
            return Ok(Vec::new());
        };
        Ok(self
            .client
            .query(&self.space, &self.obj, ds, &all_records())?)
    }

    fn llm_modify(&self, records: &[Value]) -> Result<()> {
        let ds = self
            .llm_dataset
            .as_ref()
            .context("this space has no LLM config store; a config cannot be saved here")?;
        modify_llm_configs(&self.client, &self.space, &self.obj, ds, records)
    }

    /// Bring the system records to this runtime's catalog (ADR-040 §3).
    fn write_catalog(&self) -> Result<()> {
        let changes = crate::llmconfig::catalog_changes(&self.llm_records()?, &self.rows()?);
        if !changes.is_empty() {
            self.llm_modify(&changes)?;
            info!("llm configs: {} catalog records written", changes.len());
        }
        Ok(())
    }

    /// Link the seeded role rows to their catalog entries (ADR-040 §4).
    fn link_roles(&self, hard: &BTreeSet<String>) -> Result<()> {
        let links = crate::llmconfig::links(&self.rows()?, hard);
        if links.is_empty() {
            return Ok(());
        }
        upsert_config_rows(&self.client, &self.space, &self.obj, &self.dataset, &links)?;
        for (key, row) in &links {
            info!("llm configs: {key} points at {}", row["config"]);
        }
        Ok(())
    }
}

impl crate::broker::ConfigStore for ServeConfigStore {
    fn read(&self, key: &str) -> Result<Option<Value>, String> {
        let rows = self
            .client
            .query(
                &self.space,
                &self.obj,
                &self.dataset,
                &json!({"filter": {"key": key}}),
            )
            .map_err(|e| e.to_string())?;
        // a row decides, `value: null` included (an explicit unset);
        // a key with no row reads its default (ADR-006 §3)
        match rows
            .iter()
            .find(|r| r.get("key").and_then(|v| v.as_str()) == Some(key))
        {
            Some(row) => Ok(row.get("value").cloned()),
            None => Ok(crate::config::config_defaults().remove(key)),
        }
    }

    fn set(&self, key: &str, value: &Value) -> Result<(), String> {
        upsert_config_row(
            &self.client,
            &self.space,
            &self.obj,
            &self.dataset,
            key,
            value,
        )
        .map_err(|e| e.to_string())
    }

    fn set_many(&self, rows: &[(String, Value)]) -> Result<(), String> {
        upsert_config_rows(&self.client, &self.space, &self.obj, &self.dataset, rows)
            .map_err(|e| e.to_string())
    }

    fn llm_configs(&self) -> Result<Vec<Value>, String> {
        let stored = self.llm_records().map_err(|e| e.to_string())?;
        Ok(crate::llmconfig::merged(&stored))
    }

    fn llm_set(&self, id: &str, fields: &serde_json::Map<String, Value>) -> Result<(), String> {
        let stored = self.llm_records().map_err(|e| e.to_string())?;
        let current = crate::llmconfig::find(&stored, id);
        let roles = crate::llmconfig::roles_of(&self.rows().map_err(|e| e.to_string())?, id);
        let ops = crate::llmconfig::set_ops(id, fields, current.as_ref(), &roles, &now_rfc3339())?;
        self.llm_modify(&[json!({"id": id, "upsert": true, "ops": ops})])
            .map_err(|e| format!("{e:#}"))
    }
}

/// The `anyrt run --from-space` store binding (ADR-004 §6 parity):
/// the space's `agent_config` rows read through and written exactly
/// like serve, so a one-shot run reads the tiers the serve reads and
/// `config.set` lands where the serve will see it. The run's own
/// `--config` keys shadow READS only — an explicit per-run override
/// never rewrites the space's rows (a scratch run is not a serve).
///
/// `None` = the space carries no `bao/v1` bundle, or no config store
/// type yet (not a bao space, or one never served) — the broker's
/// seeds map stands in and `config.set` is refused. A run resolves
/// only (`resolve_config_store`): it installs and rewires nothing.
pub fn run_config_store(
    client: &Arc<Client>,
    space: &str,
    overrides: BTreeMap<String, Value>,
) -> Result<Option<Arc<dyn crate::broker::ConfigStore>>> {
    let Some((obj, dataset, llm_dataset)) =
        resolve_config_store(client, space).context("config store (run --from-space)")?
    else {
        return Ok(None);
    };
    Ok(Some(Arc::new(ShadowedConfigStore {
        inner: ServeConfigStore::new(
            client.clone(),
            space,
            &obj,
            &dataset,
            llm_dataset.as_deref(),
        ),
        overrides,
    })))
}

/// A config store with a read-only shadow in front: keys in
/// `overrides` answer from the map, everything else reads through;
/// every write goes to the inner store.
pub struct ShadowedConfigStore {
    inner: ServeConfigStore,
    overrides: BTreeMap<String, Value>,
}

impl crate::broker::ConfigStore for ShadowedConfigStore {
    fn read(&self, key: &str) -> Result<Option<Value>, String> {
        if let Some(v) = self.overrides.get(key) {
            return Ok(Some(v.clone()));
        }
        crate::broker::ConfigStore::read(&self.inner, key)
    }

    fn set(&self, key: &str, value: &Value) -> Result<(), String> {
        crate::broker::ConfigStore::set(&self.inner, key, value)
    }

    fn set_many(&self, rows: &[(String, Value)]) -> Result<(), String> {
        self.inner.set_many(rows)
    }

    fn llm_configs(&self) -> Result<Vec<Value>, String> {
        self.inner.llm_configs()
    }

    fn llm_set(&self, id: &str, fields: &serde_json::Map<String, Value>) -> Result<(), String> {
        self.inner.llm_set(id, fields)
    }
}

/// Secret persistence (ADR-021 §4). Config secrets (the provider API
/// keys and any other ref) live as the account-scoped `value` of their
/// `agent_secrets` row — synced end-to-end encrypted, owner-only space.
/// On serve start, three passes:
///
/// 1. HARD seeds (`Config::secret_overrides` — the `.connectors.env`
///    file or an embedder's in-memory feed; open ref set): persisted
///    write-through — a stored value that differs is ROTATED, an empty
///    override DELETES the stored secret. This is the rotation path;
///    env vars never rotate.
/// 2. Stored values (every secret-marked record) load
///    into `secrets`; stored wins over embedder-fed soft seeds.
/// 3. Soft seeds (whatever the embedder put in `Config::secrets`, e.g.
///    bundled demo keys — env vars are NOT read, removed 2026-07-28):
///    persisted only when nothing is stored, and only by the bootstrap
///    (`persist_soft`); on a start they stay in the map for the run. No anthropic key anywhere → warn (serve still starts; the
///    llm effect fails on first use until one is imported); silent for
///    other refs.
///
/// Best-effort: a read/write hiccup never fails serve — it falls back to
/// whatever seeds/overrides supplied this run.
#[allow(clippy::too_many_arguments)]
fn bootstrap_secrets(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    field: &str,
    secrets: &mut BTreeMap<String, String>,
    overrides: &BTreeMap<String, String>,
    persist_soft: bool,
) -> Vec<String> {
    let rows = c.query(space, obj, dataset, &json!({})).unwrap_or_default();
    // refs whose value could NOT be written to the store: they must
    // survive in the map for this run (the only place they exist)
    let mut unpersisted = Vec::new();

    // 1. Hard seeds: write-through, open ref set, empty deletes.
    for (secret_ref, value) in overrides {
        let stored = stored_local_secret(&rows, secret_ref, field);
        if value.is_empty() {
            secrets.remove(secret_ref);
            if stored.is_some() {
                match persist_local_secret(c, space, obj, dataset, field, secret_ref, "") {
                    Ok(()) => info!("config: {secret_ref} removed from store"),
                    Err(e) => warn!("config: could not remove {secret_ref} ({e})"),
                }
            }
            continue;
        }
        secrets.insert(secret_ref.clone(), value.clone());
        match stored {
            Some(ref s) if s == value => {
                info!("config: {secret_ref} loaded from store");
                stamp_set_if_needed(c, space, obj, dataset, &rows, secret_ref);
            }
            other => match persist_local_secret(c, space, obj, dataset, field, secret_ref, value) {
                Ok(()) if other.is_some() => info!("config: {secret_ref} rotated (hard seed)"),
                Ok(()) => info!("config: {secret_ref} bootstrapped to store"),
                Err(e) => {
                    warn!(
                        "config: could not persist {secret_ref} ({e}); \
                         using the seeded value this run"
                    );
                    unpersisted.push(secret_ref.to_string());
                }
            },
        }
    }

    // 2. Stored secrets — every secret-marked record, overrides win.
    for row in &rows {
        if row.get("secret").and_then(|v| v.as_bool()) != Some(true) {
            continue;
        }
        let Some(secret_ref) = row.get("key").and_then(|v| v.as_str()) else {
            continue;
        };
        if overrides.contains_key(secret_ref) {
            continue;
        }
        let stored = row
            .get(field)
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty());
        if let Some(key) = stored {
            secrets.insert(secret_ref.into(), key.into());
            info!("config: {secret_ref} loaded from store");
            stamp_set_if_needed(c, space, obj, dataset, &rows, secret_ref);
        }
    }

    // 3. Soft seeds: persist-if-missing, every embedder-fed entry.
    let soft: Vec<(String, String)> = secrets
        .iter()
        .filter(|(k, v)| {
            !v.is_empty()
                && !overrides.contains_key(*k)
                && stored_local_secret(&rows, k, field).is_none()
        })
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    for (secret_ref, key) in soft {
        if !persist_soft {
            // only the bootstrap persists a soft seed (ADR-006 §3);
            // on a start it powers this run from the map
            unpersisted.push(secret_ref);
            continue;
        }
        match persist_local_secret(c, space, obj, dataset, field, &secret_ref, &key) {
            Ok(()) => info!("config: {secret_ref} bootstrapped to store"),
            Err(e) => {
                warn!(
                    "config: could not persist {secret_ref} ({e}); \
                         using the seeded value this run"
                );
                unpersisted.push(secret_ref.to_string());
            }
        }
    }
    if !secrets.contains_key(ANTHROPIC_SECRET_REF) {
        warn!(
            "config: no anthropic key — import an .env with \
             {ANTHROPIC_SECRET_REF}=<key> (any-ui: Help → Import connector \
             keys; CLI: .connectors.env beside the config file); llm effects \
             will fail until one is set"
        );
    }
    unpersisted
}

/// A stored row that predates ADR-021 (or was written by a seed
/// without touching metadata) gets its `status: "set"` stamp at boot.
fn stamp_set_if_needed(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    rows: &[Value],
    key: &str,
) {
    let status = rows
        .iter()
        .find(|r| r.get("key").and_then(|v| v.as_str()) == Some(key))
        .and_then(|r| r.get("status"))
        .and_then(|v| v.as_str());
    if status == Some("set") {
        return;
    }
    let patch = json!({"status": "set", "updatedAt": {"$date": now_rfc3339()},
                       "requestedIn": Value::Null});
    if let Err(e) = upsert_secret_row(c, space, obj, dataset, key, &patch) {
        warn!("config: could not stamp {key} set ({e})");
    }
}

/// The stored secret value for `key` from already-queried rows
/// (None when unset/empty).
fn stored_local_secret(rows: &[Value], key: &str, field: &str) -> Option<String> {
    rows.iter()
        .find(|r| r.get("key").and_then(|v| v.as_str()) == Some(key))
        .and_then(|r| r.get(field).and_then(|v| v.as_str()))
        .map(str::to_string)
        .filter(|s| !s.is_empty())
}

/// One synced per-path write (ADR-021 §4): metadata stamps + the value.
/// The value is account-scoped — end-to-end encrypted by any-sync, never
/// in a trace (resolved after recording), never guest-readable (the
/// read-guard covers the whole object).
fn persist_local_secret(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    field: &str,
    key: &str,
    secret: &str,
) -> Result<()> {
    let status = if secret.is_empty() { "missing" } else { "set" };
    upsert_secret_row(
        c,
        space,
        obj,
        dataset,
        key,
        &json!({"status": status, "updatedAt": {"$date": now_rfc3339()},
                "requestedIn": Value::Null, field: secret}),
    )
}

/// Stamp `patch` onto the ref's synced row as per-path ops (`$set`,
/// null = `$unset`), upserting the record — no read-merge-write, so a
/// concurrent UI save is never clobbered by a stamp built on a stale
/// read. `key`/`secret` ride along on every write (the row may be new);
/// the device-local value is never touched (local scope, separate
/// write). ADR-021 §2/§4.
fn upsert_secret_row(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    key: &str,
    patch: &Value,
) -> Result<()> {
    let mut ops = vec![json!({"type": "$set", "path": "key", "value": key})];
    if patch.get("secret").is_none() {
        ops.push(json!({"type": "$set", "path": "secret", "value": true}));
    }
    if let Some(p) = patch.as_object() {
        for (k, v) in p {
            if v.is_null() {
                ops.push(json!({"type": "$unset", "path": k}));
            } else {
                ops.push(json!({"type": "$set", "path": k, "value": v}));
            }
        }
    }
    let reply = c.modify(
        space,
        &json!({
            "objectId": obj, "dataset": dataset,
            "records": [{"id": key, "upsert": true, "ops": ops}]}),
    )?;
    // a 200 can still carry per-record rejections (a tombstoned id, an
    // undeclared field) — the row did not change, say so
    if let Some(rej) = reply["rejections"].as_array().filter(|r| !r.is_empty()) {
        let reason = rej[0]["reason"]
            .as_str()
            .or_else(|| rej[0]["code"].as_str())
            .unwrap_or("rejected");
        anyhow::bail!("modify rejected {key}: {reason}");
    }
    Ok(())
}

/// The patch a miss/rejection writes (ADR-021 §8.4): the status base
/// always; the descriptor only when the row does not exist yet.
fn descriptor_patch(exists: bool, about: &Value, base: Value) -> Value {
    let mut patch = base.as_object().cloned().unwrap_or_default();
    if !exists {
        for k in ["label", "hosts", "help", "note"] {
            if let Some(v) = about.get(k).filter(|v| !v.is_null()) {
                patch.insert(k.into(), v.clone());
            }
        }
    }
    Value::Object(patch)
}

/// ADR-021 §8.1: the declared table — every `__any_credentials__` entry
/// of every program in the configured overlay spaces, read off the
/// program objects' `credentials` property (deploy-written, guest-
/// unwritable). Refreshed at boot and, rate-limited, on a miss.
pub struct DeclaredTable {
    client: Arc<Client>,
    spaces: Vec<String>,
    table: Mutex<BTreeMap<String, DeclaredRef>>,
    refreshed: Mutex<Option<std::time::Instant>>,
}

/// One declared ref: its descriptor, and its grants (ADR-036 §1) both as
/// declared (to compare two declarations) and as parsed.
#[derive(Clone)]
struct DeclaredRef {
    about: Value,
    grants_raw: Value,
    grants: Option<Vec<crate::admit::CredGrant>>,
}

/// The grants of a declared entry. Deploy validated them; a list that
/// does not parse here comes from a newer deploy, with a rule this
/// runtime cannot check — it admits nothing (ADR-036 §2, fail closed).
fn declared_grants(r: &str, about: &Value, raw: &Value) -> Option<Vec<crate::admit::CredGrant>> {
    if raw.is_null() {
        return None;
    }
    let hosts: Vec<String> = about
        .get("hosts")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|h| h.as_str().map(str::to_string))
        .collect();
    Some(crate::admit::parse_grants(&hosts, raw).unwrap_or_else(|e| {
        warn!(
            "credentials: {r} declares grants this runtime cannot read ({e}); it admits no request"
        );
        vec![]
    }))
}

impl DeclaredTable {
    const MISS_REFRESH_EVERY: Duration = Duration::from_secs(10);

    pub fn new(client: Arc<Client>, spaces: Vec<String>) -> Self {
        DeclaredTable {
            client,
            spaces,
            table: Mutex::new(BTreeMap::new()),
            refreshed: Mutex::new(None),
        }
    }

    /// Re-read every overlay's declarations. A space that is not synced
    /// yet (no program type) contributes nothing until it is. Two
    /// programs declaring one ref must agree; the first wins and a
    /// conflict is logged.
    pub fn refresh(&self) -> usize {
        let mut fresh: BTreeMap<String, DeclaredRef> = BTreeMap::new();
        for space in &self.spaces {
            let schema = match crate::program_schema::ProgramSchema::lookup(&self.client, space) {
                Ok(Some(s)) => s,
                Ok(None) => continue,
                Err(e) => {
                    warn!("credentials: cannot read programs in {space} ({e})");
                    continue;
                }
            };
            if schema.credentials_prop().is_none() {
                continue; // deployed before ADR-021 §8.1: declares nothing
            }
            let rows = match self.client.query_objects(
                space,
                &json!({"filter": {"any.type": schema.type_id}, "limit": 500}),
            ) {
                Ok(r) => r,
                Err(e) => {
                    warn!("credentials: cannot list programs in {space} ({e})");
                    continue;
                }
            };
            for row in &rows {
                let props = schema.read(row);
                let Some(text) = props.get("credentials").and_then(Value::as_str) else {
                    continue;
                };
                let Ok(Value::Array(list)) = serde_json::from_str::<Value>(text) else {
                    continue;
                };
                for entry in list {
                    let Some(r) = entry.get("ref").and_then(Value::as_str) else {
                        continue;
                    };
                    let about = entry.get("about").cloned().unwrap_or(Value::Null);
                    let grants_raw = entry.get("grants").cloned().unwrap_or(Value::Null);
                    let program = props.get("name").and_then(Value::as_str).unwrap_or("?");
                    match fresh.get(r) {
                        Some(prev) if prev.about != about || prev.grants_raw != grants_raw => {
                            warn!(
                                "credentials: {r} declared twice with different descriptors \
                                 ({program} keeps the first)"
                            )
                        }
                        Some(_) => {}
                        None => {
                            let grants = declared_grants(r, &about, &grants_raw);
                            fresh.insert(
                                r.to_string(),
                                DeclaredRef {
                                    about,
                                    grants_raw,
                                    grants,
                                },
                            );
                        }
                    }
                }
            }
        }
        let n = fresh.len();
        *self.table.lock().expect("declared table poisoned") = fresh;
        *self.refreshed.lock().expect("declared table poisoned") = Some(std::time::Instant::now());
        n
    }

    pub fn snapshot(&self) -> BTreeMap<String, Value> {
        self.table
            .lock()
            .expect("declared table poisoned")
            .iter()
            .map(|(k, d)| (k.clone(), d.about.clone()))
            .collect()
    }

    fn entry(&self, key: &str) -> Option<DeclaredRef> {
        if let Some(d) = self.table.lock().expect("declared table poisoned").get(key) {
            return Some(d.clone());
        }
        // a miss may be a redeploy while serve runs (or an overlay that
        // synced after boot): re-read, at most every few seconds
        let stale = self
            .refreshed
            .lock()
            .expect("declared table poisoned")
            .is_none_or(|t| t.elapsed() >= Self::MISS_REFRESH_EVERY);
        if stale {
            self.refresh();
            return self
                .table
                .lock()
                .expect("declared table poisoned")
                .get(key)
                .cloned();
        }
        None
    }
}

impl DeclaredCredentials for DeclaredTable {
    fn about(&self, key: &str) -> Option<Value> {
        self.entry(key).map(|d| d.about)
    }

    fn grants(&self, key: &str) -> Option<Vec<crate::admit::CredGrant>> {
        self.entry(key).and_then(|d| d.grants)
    }
}

/// Boot stamp (ADR-021 §8.1/§8.4): every declared ref's row carries the
/// declared descriptor — the manifest is the authority for label and
/// hosts, so an existing row is overwritten here (and only here); a
/// row that did not exist is created `missing`, so the Credentials
/// dashboard lists every connector's key before any miss.
fn stamp_declared(c: &Client, space: &str, obj: &str, dataset: &str, table: &DeclaredTable) {
    let rows = c.query(space, obj, dataset, &json!({})).unwrap_or_default();
    let mut stamped = 0;
    for (key, about) in table.snapshot() {
        let existing = rows
            .iter()
            .find(|r| r.get("key").and_then(Value::as_str) == Some(key.as_str()));
        let mut patch = Map::new();
        for k in ["label", "hosts", "help", "note"] {
            match about.get(k).filter(|v| !v.is_null()) {
                Some(v) => {
                    patch.insert(k.into(), v.clone());
                }
                None if existing.is_some_and(|r| r.get(k).is_some()) => {
                    patch.insert(k.into(), Value::Null); // dropped from the declaration
                }
                None => {}
            }
        }
        if existing.is_none() {
            patch.insert("status".into(), json!("missing"));
        }
        match upsert_secret_row(c, space, obj, dataset, &key, &Value::Object(patch)) {
            Ok(()) => stamped += 1,
            Err(e) => warn!("credentials: could not stamp declared {key} ({e})"),
        }
    }
    info!("credentials: {stamped} declared refs stamped from the overlays");
}

/// Hard-seed rule (ADR-021 §8.4): a `[config]` row — or one of serve's
/// `--config` — is the operator's own edit, the same authority as
/// editing hosts in Credentials. Every open ref such a row names (an
/// `api_key_ref` beside a `base_url`/`url`: an `llm.tier.*` on a
/// self-hosted backend, an `mcp.server.*`) has its existing secret row
/// re-bound to the seeded host(s) at boot, so a `base_url` edit in the
/// config file never leaves the key bound to the old host
/// (`secret_host_mismatch`). Declared refs are the boot stamp's; a ref
/// with no row binds at first use as before; a row already naming
/// exactly the seeded hosts is left alone. Best-effort, like every seed.
fn rebind_hard_seeded_hosts(
    c: &Client,
    space: &str,
    obj: &str,
    dataset: &str,
    hard: &BTreeMap<String, Value>,
    declared: &BTreeMap<String, Value>,
) {
    let mut wanted: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for (key, value) in hard {
        let Some(r) = value.get("api_key_ref").and_then(Value::as_str) else {
            continue;
        };
        if declared.contains_key(r) {
            continue;
        }
        let url = value
            .get("base_url")
            .or_else(|| value.get("url"))
            .and_then(Value::as_str);
        let Some(host) = url.and_then(crate::broker::url_host) else {
            warn!(
                "secrets: hard seed {key} names {r} without a parseable base_url/url; not re-bound"
            );
            continue;
        };
        wanted.entry(r.to_string()).or_default().insert(host);
    }
    if wanted.is_empty() {
        return;
    }
    let rows = match c.query(space, obj, dataset, &json!({})) {
        Ok(rows) => rows,
        Err(e) => {
            warn!("secrets: store unavailable, hard-seeded hosts not re-bound ({e})");
            return;
        }
    };
    for (r, hosts) in wanted {
        let Some(row) = rows
            .iter()
            .find(|row| row.get("key").and_then(Value::as_str) == Some(r.as_str()))
        else {
            continue;
        };
        let current: BTreeSet<String> = hosts_of(row).into_iter().collect();
        if current == hosts {
            continue;
        }
        let hosts: Vec<String> = hosts.into_iter().collect();
        let joined = hosts.join(", ");
        match upsert_secret_row(c, space, obj, dataset, &r, &json!({"hosts": hosts})) {
            Ok(()) => info!("secrets: {r} re-bound to {joined} (hard seed)"),
            Err(e) => warn!("secrets: could not re-bind {r} to {joined} ({e})"),
        }
    }
}

/// The `hosts` of a secret row, as strings (absent/malformed = none).
fn hosts_of(row: &Value) -> Vec<String> {
    row.get("hosts")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

fn now_rfc3339() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true)
}

/// The serve-side secret write path for managed OAuth (ADR-011 §3) —
/// the same two-step local-scope write the bootstrap uses, plus the
/// synced non-secret metadata record.
pub struct ServeSecretStore {
    client: Arc<Client>,
    space: String,
    obj: String,
    /// the `agent_secrets` collection (resolved at provisioning)
    dataset: String,
}

impl crate::broker::SecretSource for ServeSecretStore {
    fn read(&self, key: &str) -> Result<Option<String>, String> {
        let rows = self
            .client
            .query(&self.space, &self.obj, &self.dataset, &json!({}))
            .map_err(|e| e.to_string())?;
        Ok(stored_local_secret(&rows, key, SECRETS_FIELD))
    }

    fn mark_missing(&self, key: &str, about: &Value, run_id: &str) {
        self.stamp(
            key,
            about,
            json!({"status": "missing", "requestedBy": run_id}),
        );
    }

    fn mark_rejected(&self, key: &str, about: &Value, run_id: &str, http_status: u16) {
        self.stamp(
            key,
            about,
            // a rejection is a new event: the previous bubble (a
            // "missing" card, or an older rejection) no longer covers
            // it — clearing requestedIn lets the wrapper re-ask
            json!({"status": "rejected", "requestedBy": run_id,
                   "rejectedAt": {"$date": now_rfc3339()}, "rejectedWith": http_status,
                   "requestedIn": Value::Null}),
        );
    }

    fn read_row(&self, key: &str) -> Result<Option<Value>, String> {
        let rows = self
            .client
            .query(&self.space, &self.obj, &self.dataset, &json!({}))
            .map_err(|e| e.to_string())?;
        Ok(rows
            .into_iter()
            .find(|r| r.get("key").and_then(Value::as_str) == Some(key)))
    }

    fn mark_used(&self, key: &str) {
        let patch = json!({"lastUsedAt": {"$date": now_rfc3339()}});
        if let Err(e) = upsert_secret_row(
            &self.client,
            &self.space,
            &self.obj,
            &self.dataset,
            key,
            &patch,
        ) {
            warn!("secrets: could not stamp lastUsedAt for {key} ({e})");
        }
    }

    /// ADR-032 §3 (ADR-021 §8.4 amended): the descriptor of the first
    /// request an open, hostless row served — written once, onto the
    /// existing row, so the key is bound from here on.
    fn bind_hosts(&self, key: &str, about: &Value) {
        let patch = descriptor_patch(false, about, json!({}));
        if patch.as_object().is_some_and(|p| p.is_empty()) {
            return;
        }
        if let Err(e) = upsert_secret_row(
            &self.client,
            &self.space,
            &self.obj,
            &self.dataset,
            key,
            &patch,
        ) {
            warn!("secrets: could not bind hosts for {key} ({e})");
        }
    }
}

impl ServeSecretStore {
    /// ADR-021 §8.4 stamp rule: descriptor fields (`label`, `hosts`,
    /// `help`, `note`) are written only when this stamp CREATES the row
    /// — never onto an existing one, so a later miss or a 401 cannot
    /// move where the secret goes; status fields stamp as before.
    fn stamp(&self, key: &str, about: &Value, base: Value) {
        let exists = self.read_row(key).ok().flatten().is_some();
        let patch = descriptor_patch(exists, about, base);
        if let Err(e) = upsert_secret_row(
            &self.client,
            &self.space,
            &self.obj,
            &self.dataset,
            key,
            &patch,
        ) {
            warn!("secrets: could not stamp {key} ({e})");
        }
    }
}

impl crate::oauth::OauthStore for ServeSecretStore {
    fn read(&self, prefix: &str) -> Result<Rows, String> {
        let stored = self
            .client
            .query(&self.space, &self.obj, &self.dataset, &json!({}))
            .map_err(|e| e.to_string())?;
        Ok(oauth_rows(&stored, prefix))
    }

    fn write(&self, change: &Change) -> Result<(), String> {
        let written = match change {
            Change::Value(key, value) => persist_local_secret(
                &self.client,
                &self.space,
                &self.obj,
                &self.dataset,
                SECRETS_FIELD,
                key,
                value.as_ref().map(|t| t.expose()).unwrap_or(""),
            ),
            // a non-secret synced record (ADR-011 §3); a null unsets it
            Change::Meta(key, value) => {
                let meta = value.as_ref().map(|v| json!({"value": v}));
                upsert_secret_row(
                    &self.client,
                    &self.space,
                    &self.obj,
                    &self.dataset,
                    key,
                    &json!({"secret": false, "meta": meta}),
                )
            }
        };
        written.map_err(|e| e.to_string())
    }
}

/// The stored rows of one OAuth provider: a token in the value, the
/// metadata in `meta.value`. Empty and null are deleted rows.
fn oauth_rows(stored: &[Value], prefix: &str) -> Rows {
    let mut rows = Rows::default();
    for row in stored {
        let Some(key) = row["key"].as_str().filter(|k| k.starts_with(prefix)) else {
            continue;
        };
        if let Some(v) = row[SECRETS_FIELD].as_str().filter(|v| !v.is_empty()) {
            rows.values.insert(key.to_string(), Token::new(v));
        }
        if let Some(v) = row["meta"].get("value").filter(|v| !v.is_null()) {
            rows.meta.insert(key.to_string(), v.clone());
        }
    }
    rows
}

struct Shared {
    /// the trigger state machine (ADR-037): the registry and the
    /// election gate change only through `Device::step`
    device: Mutex<Device>,
    scheduler: Mutex<Scheduler>,
    watcher: Mutex<Watcher>,
    /// User texts awaiting readiness (ADR-009 §8): snapshot backlog,
    /// live messages that arrived while an overlay was unreadable, and
    /// messages deferred on a program miss. Drained by the trigger
    /// ticker once ensure_ready clears.
    backlog: Mutex<Vec<ChatInput>>,
    /// Live event sources (ADR-018 §2): `(space, chat object id)` → the
    /// stop flag of the thread watching it. Converged on the registry
    /// every tick.
    event_sources: Mutex<BTreeMap<(String, String), Arc<AtomicBool>>>,
    /// The chat-responder record id (ADR-018 §3) — `chat-watch`, or a
    /// generation-suffixed reseed when the bare id was tombstoned.
    chat_watch_id: String,
}

/// The resolver alias namespace (ADR-009 §2): every `[overlays]` entry
/// (its space id) verbatim; a missing `agent` entry binds the alias to
/// the working space — the degenerate single-space shape.
pub fn alias_map(
    overlays: &BTreeMap<String, crate::config::Overlay>,
    working_space: &str,
) -> BTreeMap<String, String> {
    let mut m: BTreeMap<String, String> = overlays
        .iter()
        .map(|(name, o)| (name.clone(), o.space.clone()))
        .collect();
    m.entry("agent".into())
        .or_insert_with(|| working_space.to_string());
    m
}

// --- bao presence beats (ADR-025) ------------------------------------------------
//
// Layer 1 only — deterministic, never model-generated (§1). Serve is
// the SOLE publisher of `bao.status`: a beat every `STATUS_BEAT_S`
// (and immediately when the guest sets a status line — the generation
// poll below), a full-state idempotent envelope on the at-most-once
// bus. The UI marks offline after 3 missed beats (30s, its clock); a
// graceful shutdown publishes one `shutdown` beat for instant
// offline, a crash is covered by the beat TTL.

/// Beat cadence; the UI pairs it with a 3-missed-beats offline cutoff.
pub const STATUS_BEAT_S: f64 = 10.0;
/// The presence thread's poll: how fast a `bao.status` set republishes.
const STATUS_POLL_S: f64 = 1.0;

/// The freshest in-flight run's stamp — presence derives `working`
/// from `RunCtx::live_runs`, the SAME registry `/break` resolves
/// against (one source of truth for what's running, never a parallel
/// counter). Freshest by `startedAt`; stampless entries (only the
/// watcher's chat-keyed overlay has those, and it never lands here)
/// are skipped defensively.
fn current_run(runs: &BTreeMap<String, crate::triggers::LiveRun>) -> Option<Value> {
    runs.values()
        .filter(|l| l.stamp.is_object())
        .max_by(|a, b| {
            let at = |l: &&crate::triggers::LiveRun| l.stamp["startedAt"].as_f64().unwrap_or(0.0);
            at(a).total_cmp(&at(b))
        })
        .map(|l| {
            // live activity rides the stamp (ADR-025 §1): tool calls so
            // far + the newest cell's preview — what bao is doing NOW
            let mut run = l.stamp.clone();
            run["cells"] = json!(l.activity.cells());
            if let Some(preview) = l.activity.preview() {
                run["cell"] = json!(preview);
            }
            run
        })
}

/// What a beat says about this device (ADR-025 §1 `role`/`winner`).
/// `responder` becomes `role`: does this device OWN the enabled
/// chat-watch record — the check the chat watch itself connects on
/// (ADR-018 §3) — so `role: active` means "chat is answered here",
/// not "won the election": a paused or repinned responder leaves the
/// election winner beating while nothing answers, which is the
/// BOB-111 symptom. `winner` is the election's claim holder (ADR-015
/// §2), for naming the device that holds bao when this one does not.
#[derive(Clone, Debug, PartialEq, Eq)]
struct BeatRole {
    responder: bool,
    /// None when no claim exists, or the election is disabled/pruned
    winner: Option<String>,
}

/// The role a beat carries right now, read against a registry guard
/// the caller already holds (the control API keeps it across a
/// request) — the responder check is `answers_chat`'s.
fn beat_role(shared: &Shared, reg: &BTreeMap<String, Trigger>, ctx: &RunCtx) -> BeatRole {
    let instance = shared.scheduler.lock().unwrap().instance_id().to_string();
    BeatRole {
        responder: owned_chat_watch(reg, &instance).is_some(),
        winner: ctx.verdict.lock().unwrap().winner.clone(),
    }
}

/// Why chat is not answered on this device, for the change-gated log
/// line (ADR-015 §5): every transition of chat ownership is in
/// `agent.log`, so an unanswered chat is diagnosable from the log
/// alone without the log repeating itself.
fn not_answering_line(ctx: &RunCtx) -> String {
    if ctx.pruned {
        return "election: standby (this device was pruned from the registry) — \
                nothing runs here"
            .into();
    }
    let verdict = ctx.verdict.lock().unwrap().clone();
    if verdict.active {
        return "chat: this device is the active bao but does not own the enabled \
                chat responder (paused, or pinned to another device) — \
                chat is not answered here"
            .into();
    }
    format!(
        "election: {} — chat is not answered here",
        verdict.describe()
    )
}

/// The line for the flip back: this device answers chat again.
const ANSWERING_LINE: &str = "chat: answered here — this device owns the enabled chat responder";

/// The log's change gate (ADR-015 §5): one line when the reason this
/// device does not answer chat changes (standby naming a winner, the
/// winner moving, pruned, active-but-not-the-responder), one when it
/// answers again; nothing while the state holds. The first
/// observation is the baseline and is not logged — the boot line
/// already said it.
#[derive(Default)]
struct NotAnsweringLog {
    /// the last observed reason; `""` = answering; `None` = unobserved
    last: Option<String>,
}

impl NotAnsweringLog {
    /// `reason` is why chat is not answered here, `None` while it is.
    /// Returns the line to log, when the state changed.
    fn note(&mut self, reason: Option<String>) -> Option<String> {
        let now = reason.unwrap_or_default();
        let changed = match &self.last {
            None => false,
            Some(last) => *last != now,
        };
        self.last = Some(now.clone());
        if !changed {
            return None;
        }
        Some(if now.is_empty() {
            ANSWERING_LINE.to_string()
        } else {
            now
        })
    }
}

/// The full-state beat envelope (ADR-025 §1). `state` ∈ boot | idle |
/// working | shutdown; `role` ∈ active | standby with `winner` beside
/// it when the registry names one; `run` rides only while working
/// (the caller passes `current_run`), the line only while fresh
/// (decay: `PresenceState::line`). Timestamps are unix seconds
/// (staleness math is the consumer's job, same as `AgentTypingRow`'s
/// `sinceSec`).
fn status_envelope(
    identity: &str,
    status: &PresenceState,
    run: Option<Value>,
    state: &str,
    role: &BeatRole,
    now: f64,
) -> Value {
    let mut data = json!({
        "identity": identity,
        "state": state,
        "role": if role.responder { "active" } else { "standby" },
    });
    if let Some(w) = &role.winner {
        data["winner"] = json!(w);
    }
    if let Some(run) = run {
        data["run"] = run;
    }
    if let Some((line, at)) = status.line(now) {
        data["line"] = json!(line);
        data["lineAt"] = json!(at);
    }
    json!({
        "type": "bao.status",
        "scope": "account",
        // the serving peer id (ADR-015 identity) — filterable + the
        // multi-device dedup key (ADR-025 §6)
        "target": identity,
        "data": data,
    })
}

/// Publish one beat at `now` (threaded for the fake-clock sequence
/// tests). Best-effort like every bus write: a failed beat is logged
/// noise, never a serve failure (the next one covers it).
fn publish_status_beat(
    client: &Client,
    identity: &str,
    status: &PresenceState,
    run: Option<Value>,
    state: &str,
    role: &BeatRole,
    now: f64,
) {
    if let Err(e) = client.publish_event(&status_envelope(identity, status, run, state, role, now))
    {
        if is_signed_out(&e) {
            debug!("bao.status beat not published: {e}");
        } else {
            warn!("bao.status beat not published: {e}");
        }
    }
}

/// The activity thread (ADR-034 §4): the SOLE publisher of `bao.run.*`.
/// It posts the frames the runs' emitters queued, step frames merged
/// to one per run per 250 ms. Best-effort like the beat: a failed post
/// is a dropped frame (the trace has the records), never a run failure.
fn activity_thread(ctx: Arc<RunCtx>, stop: Arc<AtomicBool>) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        let mut poster = crate::activity::Poster::default();
        while !stop.load(Ordering::Relaxed) {
            if let Some(frame) = poster.next(&ctx.activity, Duration::from_millis(200)) {
                post_activity(&ctx.client, &frame);
            }
        }
    })
}

fn post_activity(client: &Client, frame: &crate::activity::Frame) {
    if let Err(e) = client.publish_event(&frame.envelope()) {
        debug!("{} not published: {e}", frame.typ);
    }
}

/// `401 auth.required`: the server has no account — the embedder signed
/// out. On a desktop sign-out the host sends `DELETE /v1/auth` while
/// this serve is still stopping (stop joins up to a heartbeat), so the
/// last `shutdown` beat lands on a signed-out server. Expected, and
/// nobody is left to read the beat (BOB-153).
fn is_signed_out(e: &AnyError) -> bool {
    e.status == 401 && e.code == "auth.required"
}

/// The presence loop's carried state — split out so a pass is
/// unit-testable without real sleeps.
#[derive(Default)]
struct PresenceLoop {
    last_beat: Option<f64>,
    last_sig: String,
    booted: bool,
}

/// What makes a beat DUE besides cadence: any change in what the beat
/// would say — the line generation, which run is live, how far it
/// has come, and the role/winner. Run start/end, every new tool
/// call, a responder flip (takeover, stand-down, pause, repin) and a
/// winner change republish within a poll (~1s),
/// which is what keeps the UI's working/idle flip, the call counter
/// and the role live instead of up to a beat behind (ADR-025 §2).
fn presence_sig(status: &PresenceState, run: Option<&Value>, role: &BeatRole) -> String {
    format!(
        "{}|{}|{}|{}|{}",
        status.line_gen(),
        run.and_then(|r| r["id"].as_str()).unwrap_or(""),
        run.and_then(|r| r["cells"].as_u64()).unwrap_or(0),
        role.responder,
        role.winner.as_deref().unwrap_or(""),
    )
}

/// One poll pass: publish a beat if due (boot, cadence, or a change —
/// line set, run start/end, tool call, role flip). Returns true when a
/// beat went out.
fn presence_pass(
    client: &Client,
    identity: &str,
    status: &PresenceState,
    run: Option<Value>,
    role: &BeatRole,
    st: &mut PresenceLoop,
    now: f64,
) -> bool {
    let sig = presence_sig(status, run.as_ref(), role);
    let due = st.last_beat.is_none()
        || now - st.last_beat.unwrap() >= STATUS_BEAT_S
        || sig != st.last_sig;
    if !due {
        return false;
    }
    // boot once, then working/idle off the live-run registry (ADR-025 §1)
    let state = if !st.booted {
        "boot"
    } else if run.is_some() {
        "working"
    } else {
        "idle"
    };
    publish_status_beat(client, identity, status, run, state, role, now);
    st.last_beat = Some(now);
    st.last_sig = sig;
    st.booted = true;
    true
}

/// The presence thread: beats while serve lives, one `shutdown` beat
/// on stop (the graceful path; a crash is covered by the beat TTL).
/// Also the home of the chat-ownership log line (ADR-015 §5): it
/// reads the same role the beat carries, so a flip still lands in the
/// log while registry reads fail and on a pruned device (no election
/// thread there).
fn presence_thread(
    shared: Arc<Shared>,
    ctx: Arc<RunCtx>,
    stop: Arc<AtomicBool>,
) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        let mut st = PresenceLoop::default();
        let mut answering = NotAnsweringLog::default();
        let role_now = || {
            let dev = shared.device.lock().unwrap();
            beat_role(&shared, &dev.registry, &ctx)
        };
        loop {
            sliced_sleep(Duration::from_secs_f64(STATUS_POLL_S), &stop);
            if stop.load(Ordering::Relaxed) {
                // the graceful-offline beat (ADR-025 §2)
                publish_status_beat(
                    &ctx.client,
                    &presence_identity(&ctx),
                    &ctx.status,
                    None,
                    "shutdown",
                    &role_now(),
                    now_s(),
                );
                return;
            }
            let now = now_s();
            let role = role_now();
            let reason = (!role.responder).then(|| not_answering_line(&ctx));
            if let Some(line) = answering.note(reason) {
                info!("{line}");
            }
            let run = current_run(&ctx.live_runs.lock().unwrap());
            presence_pass(
                &ctx.client,
                &presence_identity(&ctx),
                &ctx.status,
                run,
                &role,
                &mut st,
                now,
            );
        }
    })
}

/// This serve's publisher identity: the election peer id when the
/// server has one (ADR-015), else the process-stamped fallback —
/// same value the UI dedups multi-device beats by (ADR-025 §6).
fn presence_identity(ctx: &RunCtx) -> String {
    ctx.self_peer
        .clone()
        .unwrap_or_else(|| format!("anyrt-{}", std::process::id()))
}

/// The run stamp for `working` beats (ADR-025 §1 `run`): the freshest
/// run's id + a deterministic live title — bao's own message on chat
/// runs, else the program spec. The ADR-023 summary title only exists
/// at dump; this is what beats can say while the run is live.
fn run_stamp(run_id: &str, spec: &str, args: &Value) -> Value {
    let title = args["userText"]
        .as_str()
        .map(str::trim)
        .filter(|t| !t.is_empty())
        .map(preview)
        .unwrap_or_else(|| spec.to_string());
    json!({"id": run_id, "title": title, "startedAt": now_s()})
}

/// What the agent is doing (ADR-006 §0). `start` returns before the
/// agent space exists, so an embedder follows the boot through this.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AgentState {
    /// no agent space; the tech space is not synced yet, or the server
    /// is not open
    Checking,
    /// no agent space; the tech space is offline
    Offline,
    /// no agent space, and the tech space is synced: the account has
    /// none until a `bootstrap`
    NoSpace,
    /// an agent space is found; its registry, stores or chat-responder
    /// record are not here yet, or a boot step failed and is retried
    Waiting,
    /// the serve loop runs
    Running,
}

impl AgentState {
    pub fn as_str(self) -> &'static str {
        match self {
            AgentState::Checking => "checking",
            AgentState::Offline => "offline",
            AgentState::NoSpace => "no_space",
            AgentState::Waiting => "waiting",
            AgentState::Running => "running",
        }
    }
}

/// Lib-mode state delivery (`Config::state_hook`): called on the
/// supervisor thread with each new state.
#[derive(Clone)]
pub struct StateHook(pub Arc<dyn Fn(AgentState) + Send + Sync>);

impl std::fmt::Debug for StateHook {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("StateHook(..)")
    }
}

/// What outlives one serve loop: the config, the state, and the loop
/// that runs now (None in every state but `running`).
struct Supervisor {
    cfg: Config,
    client: Arc<Client>,
    state: Mutex<AgentState>,
    last_error: Mutex<Option<String>>,
    running: Mutex<Option<(Arc<Shared>, Arc<RunCtx>)>>,
}

impl Supervisor {
    fn state(&self) -> AgentState {
        *self.state.lock().unwrap()
    }

    fn set_state(&self, next: AgentState) {
        {
            let mut state = self.state.lock().unwrap();
            if *state == next {
                return;
            }
            info!("agent state: {} -> {}", state.as_str(), next.as_str());
            *state = next;
        }
        if let Some(hook) = &self.cfg.state_hook {
            (hook.0)(next);
        }
    }

    fn running(&self) -> Option<(Arc<Shared>, Arc<RunCtx>)> {
        self.running.lock().unwrap().clone()
    }
}

/// One serve loop on one agent space: what `boot_on_space` hands the
/// supervisor.
struct Running {
    ctx: Arc<RunCtx>,
    shared: Arc<Shared>,
    threads: Vec<std::thread::JoinHandle<()>>,
}

/// The embedder's handle on the agent (ADR-009 §6). It exists before
/// the agent space does: `state()` says where the boot is, `ctx()` is
/// the per-turn API (`RunCtx::run`) once the loop runs. `stop()` flips
/// the shutdown flag and joins the supervisor, the control API and
/// the loop's threads. In-flight conversation threads are not joined
/// — a running turn finishes on its own.
pub struct AgentHandle {
    sup: Arc<Supervisor>,
    shutdown: Arc<AtomicBool>,
    threads: Vec<std::thread::JoinHandle<()>>,
}

impl AgentHandle {
    /// Where the agent is (ADR-006 §0).
    pub fn state(&self) -> AgentState {
        self.sup.state()
    }

    /// The failure of the last boot attempt, while the state is
    /// `waiting`; None once a boot succeeded.
    pub fn last_error(&self) -> Option<String> {
        self.sup.last_error.lock().unwrap().clone()
    }

    /// The running loop's context; None in every state but `running`.
    pub fn ctx(&self) -> Option<Arc<RunCtx>> {
        self.sup.running().map(|(_, ctx)| ctx)
    }

    /// The lib embedder's secret write (ADR-021 §4): the same two-step
    /// row write the boot seeds use — no restart, the next credentialed
    /// effect reads the row. Empty `value` deletes. Errors while the
    /// agent is not running, on a server without the secrets object
    /// (seeds-only mode has nothing to write to) and for managed OAuth
    /// sub-refs, which have their own custody (ADR-011).
    pub fn set_secret(&self, key: &str, value: &str) -> Result<()> {
        if key.starts_with(crate::oauth::OAUTH_REF_PREFIX) && key.ends_with(".refresh") {
            anyhow::bail!("{key} is a managed OAuth token — use the provider's connect()");
        }
        let ctx = self.ctx().with_context(|| {
            format!(
                "the agent is not running (state: {})",
                self.state().as_str()
            )
        })?;
        let store = ctx
            .secret_store
            .as_ref()
            .context("no secrets store (server without the agent secrets object)")?;
        persist_local_secret(
            &store.client,
            &store.space,
            &store.obj,
            &store.dataset,
            SECRETS_FIELD,
            key,
            value,
        )
    }

    /// Signal shutdown and join the service threads. Latency is
    /// bounded by the SSE stream: the watcher only observes the flag
    /// on the next frame/heartbeat (or the sliced reconnect sleep).
    pub fn stop(mut self) -> Result<()> {
        self.shutdown.store(true, Ordering::Relaxed);
        self.join_all()
    }

    /// Block until the service threads exit (the CLI path — they only
    /// exit on `stop()` from another handle-holder or a bind failure).
    pub fn join(mut self) -> Result<()> {
        self.join_all()
    }

    fn join_all(&mut self) -> Result<()> {
        for t in self.threads.drain(..) {
            t.join()
                .map_err(|_| anyhow::anyhow!("agent service thread panicked"))?;
        }
        Ok(())
    }
}

/// The blocking CLI surface: start + wait forever.
pub fn serve(cfg: Config) -> Result<()> {
    start(cfg)?.join()
}

/// One overlay's membership state after the boot probe (ADR-009 §8).
#[derive(Debug, PartialEq, Eq)]
pub enum OverlayMembership {
    /// space visible on this device — usable now
    Member,
    /// join requested (or still syncing) — boot proceeds, readiness is
    /// re-checked when a chat message arrives
    Pending,
}

/// How long serve waits for a missed program to sync before calling it
/// absent (ADR-009 §8): long enough for a cold guest join over a slow
/// link, short enough that a phantom `use()` cannot wedge the loop.
pub const PROGRAM_MISS_PATIENCE: Duration = Duration::from_secs(600);

/// What serve is waiting for before it runs (ADR-009 §8). Readiness is
/// "usable", never "up to date": a device with a complete-but-older
/// program set runs (offline included); only a configured space it
/// cannot read yet, or a program a run asked for and did not find,
/// holds the loop — and the program wait is bounded.
#[derive(Default)]
pub struct WaitSet {
    /// overlay name → space id: configured overlays this account can't
    /// read yet (join pending / still loading). No deadline — nothing
    /// resolves without them, and the join is the only cure.
    overlays: BTreeMap<String, String>,
    /// `(space, name@vN)` → first miss: programs a run asked for that
    /// weren't on this device. A deploy that hasn't synced here yet
    /// and a program that was never deployed look the same, so the
    /// wait gives up after `PROGRAM_MISS_PATIENCE`.
    programs: BTreeMap<(String, String), Instant>,
}

impl WaitSet {
    pub fn overlays(pending: BTreeMap<String, String>) -> Self {
        WaitSet {
            overlays: pending,
            ..Default::default()
        }
    }

    pub fn is_empty(&self) -> bool {
        self.overlays.is_empty() && self.programs.is_empty()
    }

    /// Register a run's misses; returns how many were new.
    pub fn wait_for_programs(&mut self, missed: &[(String, String)], now: Instant) -> usize {
        let mut added = 0;
        for key in missed {
            if let std::collections::btree_map::Entry::Vacant(e) = self.programs.entry(key.clone())
            {
                e.insert(now);
                added += 1;
            }
        }
        added
    }

    /// Re-probe every item and drop what is there now (or what the
    /// wait has given up on). `Ok` = nothing left. The error text is
    /// user-facing status: the watcher bubbles it into the chat.
    pub fn settle(
        &mut self,
        overlay_ok: impl Fn(&str) -> bool,
        program_ok: impl Fn(&str, &str) -> bool,
        now: Instant,
    ) -> Result<()> {
        self.overlays.retain(|_, sid| !overlay_ok(sid));
        self.programs.retain(|(space, spec), since| {
            if program_ok(space, spec) {
                info!("program `{spec}` arrived (space `{space}`)");
                return false;
            }
            if now.duration_since(*since) >= PROGRAM_MISS_PATIENCE {
                warn!(
                    "program `{spec}` (space `{space}`) did not arrive in {}s — giving up the \
                     wait; the next run fails on it",
                    PROGRAM_MISS_PATIENCE.as_secs()
                );
                return false;
            }
            true
        });
        if self.is_empty() {
            return Ok(());
        }
        let list = self
            .overlays
            .iter()
            .map(|(name, sid)| format!("overlay `{name}` (space `{sid}`) still joining/syncing"))
            .chain(self.programs.keys().map(|(space, spec)| {
                format!("program `{spec}` hasn't synced to this device yet (space `{space}`)")
            }))
            .collect::<Vec<_>>()
            .join("; ");
        anyhow::bail!("{list}")
    }
}

/// The overlay space's status in THIS account's space list (a local
/// read — deliberately NOT `get_space`, which for a never-tracked id
/// sends the server on an unbounded remote load that can wedge the
/// whole Spaces surface; observed live 2026-07-21, upstream fix
/// pending). None = the account doesn't track the space at all.
fn tracked_status(client: &Client, id: &str) -> Result<Option<String>> {
    for sp in client.list_spaces(None)? {
        if sp["id"] == id {
            return Ok(Some(sp["status"].as_str().unwrap_or("active").to_string()));
        }
    }
    Ok(None)
}

/// ADR-009 §8: probe one overlay; when this account isn't a member yet
/// and an invite is configured, send the join request and PROCEED —
/// never block or poll. The invite may be a RequestToJoin token (owner
/// approval grants `reader`) or a public GUEST token (read-only, no
/// approval — the server auto-detects). A missing invite is a hard
/// boot error. Membership is read off the SPACE LIST (local), never a
/// remote-loading single-space GET.
pub fn probe_or_join_overlay(
    client: &Client,
    name: &str,
    overlay: &crate::config::Overlay,
) -> Result<OverlayMembership> {
    let id = &overlay.space;
    match tracked_status(client, id)? {
        Some(status) if status == "active" => return Ok(OverlayMembership::Member),
        // tracked but still joining/loading (a prior join, a guest
        // load in progress) — nothing to send, just not ready yet
        Some(status) => {
            info!("overlay {name:?}: space tracked, status {status:?} — waiting for it");
            return Ok(OverlayMembership::Pending);
        }
        None => {}
    }
    let Some(invite) = &overlay.invite else {
        anyhow::bail!(
            "overlay {name:?} space {id}: not joined and no invite \
             configured; set `{name} = {{ space = \"{id}\", invite = \"…\" }}` \
             in [overlays] (ADR-009 §8)"
        );
    };
    let status = match client.join_space(invite, Some(&json!({"name": "anybao"}))) {
        Ok((status, _info)) => status,
        // 409 space.already_member / space.deleted: the account already
        // tracks the space (raced our probe, or a locally-deleted guest
        // space) — pending; the message-driven recheck settles it.
        Err(e) if e.status == 409 => {
            info!("overlay {name:?}: {e} — treating as pending sync");
            return Ok(OverlayMembership::Pending);
        }
        Err(e) => anyhow::bail!("overlay {name:?}: join request failed: {e}"),
    };
    if status == 202 {
        // member invite: the publisher's approval is pending; guest
        // token: the space is loading in the background — either way,
        // wait for it to arrive.
        info!("overlay {name:?}: join accepted — waiting for the space to arrive");
    } else {
        info!("overlay {name:?}: joined, waiting for first sync");
    }
    Ok(OverlayMembership::Pending)
}

/// Compile the cage: the embedded kernel, or a `--kernel <path>` dev
/// override (ADR-009 §4 — binary + kernel are one artifact).
fn load_cage(cfg: &Config) -> Result<Arc<Cage>> {
    match &cfg.kernel {
        Some(path) => Cage::new(
            &std::fs::read(path).with_context(|| format!("kernel at {}", path.display()))?,
        ),
        None => Cage::embedded(),
    }
}

/// How often the supervisor reads the space list: while it looks for
/// an agent space, and while a loop runs (the choice can move).
const SPACE_POLL: Duration = Duration::from_secs(3);
/// The boot retry delay in `waiting`: it starts here and doubles up
/// to `BOOT_RETRY_MAX`. The wait itself has no limit (ADR-006 §0).
const BOOT_RETRY_MIN: Duration = Duration::from_secs(2);
const BOOT_RETRY_MAX: Duration = Duration::from_secs(30);

/// The state of an account whose space list names no agent space
/// (ADR-006 §0): "none" is definitive only once the tech space has
/// synced. Any read that fails (the server still closed for a login,
/// not up yet) is `checking`.
fn no_space_state(c: &Client) -> AgentState {
    let tech = c
        .account()
        .ok()
        .and_then(|a| a["techSpaceId"].as_str().map(str::to_string));
    let state = tech
        .and_then(|t| c.sync_status(&t).ok())
        .and_then(|s| s["state"].as_str().map(str::to_string));
    match state.as_deref() {
        Some("synced") => AgentState::NoSpace,
        Some("offline") => AgentState::Offline,
        _ => AgentState::Checking,
    }
}

/// Start the agent (the lib-mode surface, ADR-009 §6): compile the
/// kernel, bind the control API and return the handle at once. A
/// supervisor thread finds the agent space and runs the serve loop on
/// it; it creates nothing (ADR-006 §0) — `bootstrap` is the create.
pub fn start(cfg: Config) -> Result<AgentHandle> {
    warn_redefined(&cfg);
    let cage = load_cage(&cfg)?;
    info!("kernel compiled");
    let control = tiny_http::Server::http(("127.0.0.1", cfg.control_port))
        .map_err(|e| anyhow::anyhow!("control API bind failed on {}: {e}", cfg.control_port))?;
    let client = Arc::new(Client::new(&cfg.addr));
    let sup = Arc::new(Supervisor {
        cfg,
        client,
        state: Mutex::new(AgentState::Checking),
        last_error: Mutex::new(None),
        running: Mutex::new(None),
    });
    let shutdown = Arc::new(AtomicBool::new(false));
    let threads = vec![control_api(control, sup.clone(), shutdown.clone()), {
        let (sup, stop) = (sup.clone(), shutdown.clone());
        std::thread::spawn(move || supervise(sup, cage, stop))
    }];
    Ok(AgentHandle {
        sup,
        shutdown,
        threads,
    })
}

/// The supervisor loop: find the agent space, boot the serve loop on
/// it, watch the space list while it runs, and start over when the
/// choice moves or the space goes away.
fn supervise(sup: Arc<Supervisor>, cage: Arc<Cage>, stop: Arc<AtomicBool>) {
    let redefined = sup.cfg.agent_space.clone();
    let mut retry = BOOT_RETRY_MIN;
    // the last note about a redefined lookup: logged when it changes
    let mut noted: Option<String> = None;
    while !stop.load(Ordering::Relaxed) {
        let found = resolve_agent_space(&sup.client, redefined.as_deref());
        if let (Some(want), Ok(got)) = (redefined.as_deref(), &found) {
            let note = redefined_note(&sup.client, want, got.as_deref());
            if note != noted {
                if let Some(text) = &note {
                    warn!("{text}");
                }
                if got.is_none() {
                    *sup.last_error.lock().unwrap() = note.clone();
                }
                noted = note;
            }
        }
        let space = match found {
            Ok(Some(space)) => space,
            found => {
                sup.set_state(match found {
                    Ok(_) => no_space_state(&sup.client),
                    Err(_) => AgentState::Checking,
                });
                sliced_sleep(SPACE_POLL, &stop);
                continue;
            }
        };
        sup.set_state(AgentState::Waiting);
        let run_stop = Arc::new(AtomicBool::new(false));
        let run = match boot_on_space(
            sup.cfg.clone(),
            sup.client.clone(),
            cage.clone(),
            space.clone(),
            run_stop.clone(),
        ) {
            Ok(run) => run,
            Err(e) => {
                let text = format!("{e:#}");
                // a registry or a store that has not arrived is the
                // expected wait on a downloaded space, not a fault
                if text.contains("bundle.not_ready") || text.contains(NOT_HERE_YET) {
                    info!("boot: waiting ({text}) — retrying in {}s", retry.as_secs());
                } else {
                    warn!("boot failed: {text} — retrying in {}s", retry.as_secs());
                }
                *sup.last_error.lock().unwrap() = Some(text);
                sliced_sleep(retry, &stop);
                retry = (retry * 2).min(BOOT_RETRY_MAX);
                continue;
            }
        };
        retry = BOOT_RETRY_MIN;
        *sup.last_error.lock().unwrap() = None;
        *sup.running.lock().unwrap() = Some((run.shared.clone(), run.ctx.clone()));
        sup.set_state(AgentState::Running);
        // two reads in a row must agree before the loop stops: one odd
        // list (a server that restarts under the loop) changes nothing
        let mut elsewhere = 0;
        while !stop.load(Ordering::Relaxed) {
            sliced_sleep(SPACE_POLL, &stop);
            match resolve_agent_space(&sup.client, redefined.as_deref()) {
                Ok(now) if now.as_deref() != Some(space.as_str()) => {
                    elsewhere += 1;
                    if elsewhere < 2 {
                        continue;
                    }
                    match now {
                        Some(next) => info!(
                            "the agent space moved from {space} to {next} — restarting the loop"
                        ),
                        None => info!("the agent space {space} is gone — stopping the loop"),
                    }
                    break;
                }
                Ok(_) => elsewhere = 0,
                // a failed read says nothing about the choice
                Err(_) => {}
            }
        }
        *sup.running.lock().unwrap() = None;
        run_stop.store(true, Ordering::Relaxed);
        for t in run.threads {
            let _ = t.join();
        }
        if !stop.load(Ordering::Relaxed) {
            sup.set_state(AgentState::Checking);
        }
    }
}

/// Create the account's agent space and everything in it (ADR-006
/// §0) — the ONE create path; `start` never creates. Steps: the marked
/// space, the general chat, the `bao/v1` bundle with the store types
/// and anchors, the soft config and secret seeds, the claim of the bao
/// role for this device (ADR-015 §2), the chat-responder record (last:
/// its presence marks a finished bootstrap). Returns the space id.
///
/// - `409 space.derived_exists`: the account already has an agent
///   space (an older derived one) — its id is returned, no seed is
///   written and nothing is claimed.
/// - An agent space that holds a chat-responder record is set up: an
///   error. One that holds none is completed, so a bootstrap that
///   stopped half way can run again.
pub fn bootstrap(cfg: &Config) -> Result<String> {
    warn_redefined(cfg);
    bootstrap_with(&Client::new(&cfg.addr), cfg)
}

fn bootstrap_with(c: &Client, cfg: &Config) -> Result<String> {
    let mut new_space = false;
    let space = match resolve_agent_space(c, cfg.agent_space.as_deref())? {
        Some(space) => space,
        None => {
            new_space = true;
            let name = cfg.agent_space.as_deref().unwrap_or(AGENT_SPACE_NAME);
            match c.create_agent_space(name) {
                Ok(created) => created["id"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .map(str::to_string)
                    .context("the space create returned no id")?,
                Err((e, details)) if e.status == 409 && e.code == "space.derived_exists" => {
                    let space = details["spaceId"]
                        .as_str()
                        .filter(|s| !s.is_empty())
                        .with_context(|| format!("{e} names no space"))?;
                    info!("bootstrap: the account has an agent space ({space}); nothing to create");
                    return Ok(space.to_string());
                }
                Err((e, _)) => return Err(e).context("creating the agent space"),
            }
        }
    };
    info!("bootstrap: agent space {space}");
    let chat = general_chat(c, &space)?;
    let stores = provision_agent_stores(c, &space)?;
    if find_chat_watch(c, &space, &stores.triggers, &stores.triggers_ds)?.is_some() {
        anyhow::bail!("agent space {space} is already set up");
    }
    seed_config(
        c,
        &space,
        &stores.config,
        &stores.config_ds,
        &cfg.config_overrides,
        true,
    );
    // like the soft seeds: this device sets the space up, so no other
    // device's records are missing here (ADR-040 §3)
    if let Some(ds) = &stores.llm_ds {
        let written = c
            .query(&space, &stores.config, ds, &all_records())
            .map_err(anyhow::Error::from)
            .map(|stored| crate::llmconfig::catalog_changes(&stored, &BTreeMap::new()))
            .and_then(|changes| modify_llm_configs(c, &space, &stores.config, ds, &changes));
        if let Err(e) = written {
            warn!("llm configs: could not write the catalog ({e:#})");
        }
    }
    let mut secrets = cfg.secrets.clone();
    bootstrap_secrets(
        c,
        &space,
        &stores.secrets,
        &stores.secrets_ds,
        SECRETS_FIELD,
        &mut secrets,
        &cfg.secret_overrides,
        true,
    );
    // The user set bao up on this device, so it answers here (ADR-015
    // §2). Before the last step: no device serves this space until the
    // responder record exists, so the first boot reads this claim.
    crate::election::claim_at_setup(c, new_space);
    // ownerless: the active device stamps it (ADR-018 §3)
    seed_chat_watch(c, &space, &stores.triggers, &stores.triggers_ds, &chat, "")?;
    info!("bootstrap: agent space {space} is set up");
    Ok(space)
}

/// The marker of a boot failure that only means "the store has not
/// arrived on this device yet" — logged at info, never as a fault.
const NOT_HERE_YET: &str = "is not here yet";

/// Everything serve does on one agent space up to the watch loop,
/// which is spawned. It writes the hard seeds and no soft seed, and
/// it never creates the space (ADR-006 §0/§3).
fn boot_on_space(
    mut cfg: Config,
    client: Arc<Client>,
    cage: Arc<Cage>,
    space: String,
    shutdown: Arc<AtomicBool>,
) -> Result<Running> {
    // Boot is serial, every step below can wait on the server (a
    // registry still arriving, a space still syncing). Each step logs
    // its elapsed time so `agent.log` says where a slow boot went
    // (BOB-113).
    let boot = std::time::Instant::now();
    let step = |what: &str| info!("boot: {what} (+{:.1}s)", boot.elapsed().as_secs_f64());
    step(&format!("bao space {space}"));
    let chat = general_chat(&client, &space)?;
    step("general chat ready");
    // ADR-017 §0: the bao/v1 bundle + the host-written store children
    // (config, secrets, triggers). The trigger anchor IS the triggers
    // child — deterministic, no name-scan.
    let stores = provision_agent_stores(&client, &space)?;
    step("agent stores provisioned");
    // The chat responder (ADR-018 §3) is a soft seed: only the
    // bootstrap writes it. No record = the triggers store has not
    // reached this device (a login), or the space was never set up —
    // nothing below writes into a store that is still arriving.
    let chat_watch_id =
        find_chat_watch(&client, &space, &stores.triggers, &stores.triggers_ds)?.with_context(
            || {
                format!(
                    "the chat responder record {NOT_HERE_YET}: a login waits for the                      triggers store to sync, a new account needs the bootstrap"
                )
            },
        )?;
    let anchor = stores.triggers.clone();
    let runs_anchor = stores.runs.clone();

    // Single-active election (ADR-015): register this device in the
    // tech-space registry and take the gate's boot verdict. Standby ⇒
    // chat watch and ticker stay idle (and the standing-trigger records
    // below aren't stamped) until the election thread flips the gate.
    // A registry that does not answer fails the boot — the supervisor
    // retries it; this device never answers on a guess (§4). Before the
    // first write of the boot, so a retry repeats none.
    let election = crate::election::boot(&client, env!("CARGO_PKG_VERSION"))?;
    step("election settled");

    // Config store (ADR-006 §3): seed the config child (hard, then
    // soft), then read through to it — the host keeps no copy.
    let config_obj = Some(stores.config.clone());
    let secrets_obj = Some(stores.secrets.clone());
    // the hard seeds outlive the config bootstrap: the secret rows of
    // the open refs they name re-bind to the seeded hosts further down
    let hard = std::mem::take(&mut cfg.config_overrides);
    let config_store: Option<Arc<ServeConfigStore>> = config_obj.as_ref().map(|obj| {
        seed_config(&client, &space, obj, &stores.config_ds, &hard, false);
        info!("config obj={obj} collection={}", stores.config_ds);
        let store = ServeConfigStore::new(
            client.clone(),
            &space,
            obj,
            &stores.config_ds,
            stores.llm_ds.as_deref(),
        );
        Arc::new(store)
    });
    // The guest read-guard target — the secrets object, threaded into
    // every run's Broker (sys_http). No migration from the pre-split
    // layout: secrets left on an old config object are ignored, and
    // re-importing an .env is a two-click operation.
    let mut unpersisted = Vec::new();
    let secrets_guard = match &secrets_obj {
        Some(sobj) => {
            let overrides = std::mem::take(&mut cfg.secret_overrides);
            unpersisted = bootstrap_secrets(
                &client,
                &space,
                sobj,
                &stores.secrets_ds,
                SECRETS_FIELD,
                &mut cfg.secrets,
                &overrides,
                false,
            );
            Some(sobj.clone())
        }
        None => {
            warn!(
                "space has no agentSecretsObjectId — any server too old for the \
                 agent_secrets dataset; nothing persists this run (update the \
                 server so imported keys are stored)"
            );
            // No store ≠ no secrets: hard seeds still power this run
            // (the documented degraded mode — "runs on whatever the
            // seeds supplied"); an empty value (a delete against the
            // store) just masks any soft seed.
            for (secret_ref, value) in std::mem::take(&mut cfg.secret_overrides) {
                if value.is_empty() {
                    cfg.secrets.remove(&secret_ref);
                } else {
                    info!("config: {secret_ref} seeded for this run only (no store)");
                    cfg.secrets.insert(secret_ref, value);
                }
            }
            if !cfg.secrets.contains_key(ANTHROPIC_SECRET_REF) {
                warn!("config: no anthropic key seeded; llm effects will fail");
            }
            None
        }
    };
    // Managed OAuth state (ADR-011): drains connector.oauth.* out of
    // the static secret map — per-run broker snapshots never hold a
    // refresh token (§4/§6). persist None = the documented degraded
    // no-store mode: flows work, nothing survives the process.
    let secret_store: Option<Arc<ServeSecretStore>> = secrets_obj.as_ref().map(|obj| {
        Arc::new(ServeSecretStore {
            client: client.clone(),
            space: space.clone(),
            obj: obj.clone(),
            dataset: stores.secrets_ds.clone(),
        })
    });
    // The declared table (ADR-021 §8.1): what the overlays' programs say
    // they send, read off deploy-written objects; the rows of every
    // declared ref carry that descriptor from boot on (§8.4)
    let declared = Arc::new(DeclaredTable::new(
        client.clone(),
        cfg.overlays.values().map(|o| o.space.clone()).collect(),
    ));
    let n_declared = declared.refresh();
    step(&format!("credentials declared ({n_declared} refs)"));
    if let Some(sobj) = &secrets_obj {
        stamp_declared(&client, &space, sobj, &stores.secrets_ds, &declared);
        rebind_hard_seeded_hosts(
            &client,
            &space,
            sobj,
            &stores.secrets_ds,
            &hard,
            &declared.snapshot(),
        );
    }
    let oauth_store = secret_store
        .clone()
        .map(|s| s as Arc<dyn crate::oauth::OauthStore>);
    let mut oauth_state =
        crate::oauth::OauthState::new(crate::oauth::builtin_providers(), oauth_store);
    oauth_state.consent = cfg.consent_hook.clone();
    oauth_state.shutdown = shutdown.clone();
    let oauth = Arc::new(oauth_state);
    oauth.seed(&mut cfg.secrets);
    // ADR-021 §4: with a store, the row is the credential and brokers
    // read it at injection time — the seeded map is dropped so no
    // per-run snapshot exists to go stale. Without a store the map is
    // the documented fallback.
    if secret_store.is_some() {
        // seeds the store refused keep living in the map — the
        // broker's fallback after a store miss
        cfg.secrets.retain(|k, _| unpersisted.contains(k));
    }
    step("config + secrets seeded");

    // serve is space-only (ADR-009 §5): programs, skills, and the kernel
    // are already IN the space(s) — `anyrt deploy` is the publish step.
    // The system prompt is composed guest-side (toolcaller@v1) from the
    // space; the host injects no prompt wording (isolation: the agent's
    // context comes from `any`, not the filesystem).

    // Overlays (ADR-009 §2, §8): probe each configured space; unseen +
    // invite → join request sent, boot proceeds (no polling —
    // readiness is re-checked per incoming message).
    let mut pending: BTreeMap<String, String> = BTreeMap::new();
    for (name, overlay) in &cfg.overlays {
        if overlay.space != space
            && probe_or_join_overlay(&client, name, overlay)? == OverlayMembership::Pending
        {
            pending.insert(name.clone(), overlay.space.clone());
        }
    }
    step(&format!("overlays probed ({} pending)", pending.len()));
    let aliases = alias_map(&cfg.overlays, &space);
    let code_space = aliases["agent"].clone();
    // runtime wiring the guest reads via `runtime.get` (ADR-006 §3):
    // the server url and the alias map the programs@v1 shadow guard
    // uses to refuse overlay-exported specs (ADR-013 §1)
    let mut runtime: BTreeMap<String, Value> = BTreeMap::new();
    runtime.insert("any.base_url".into(), Value::String(cfg.addr.clone()));
    // `runtime.get("bao.space")`: the bao space id — memory lives there
    // and nowhere else (ADR-017 §0); the guest memory verbs take no space
    runtime.insert("bao.space".into(), Value::String(space.clone()));
    runtime.insert("overlays.aliases".into(), serde_json::to_value(&aliases)?);
    runtime.insert("agent.name".into(), json!(cfg.agent_name));

    // kernel is embedded (ADR-009 §4) — the cage always boots eagerly;
    // the wait set (§8) only gates program runs
    if !pending.is_empty() {
        info!(
            "overlays still joining/syncing: {:?} — will answer with status until synced",
            pending.keys().collect::<Vec<_>>()
        );
    }

    // trace storage (ADR-001 §8 / ADR-023 §1): local-store collections
    // of the bao space, raw blobs in `traces_dir` beside them (ADR-026
    // §1); every writer and reader — serve, the guest's `trace.*`
    // syscalls — goes through the trait. The blob directory is created
    // here, and an unwritable one fails the boot: a blob dropped later
    // would only surface as `blob_missing` on read.
    let blobs = crate::blob::BlobDir::create(&cfg.traces_dir)?;
    step(&format!("blob directory {}", blobs.dir().display()));
    let traces: Arc<dyn TraceStore> = Arc::new(
        crate::tracestore::AnyTraceStore::new(
            client.clone(),
            &space,
            election.self_peer.clone(),
            Some(blobs),
        )
        .context("trace store: ensuring the bao space's local collections")?,
    );
    step("trace store ready");

    // This device's trigger identity (ADR-006 §4): the registry peer
    // id — stable across restarts, so a pinned record survives them.
    // No peer id (devices API unavailable) falls back to the legacy
    // `anyrt-<pid>` stamp, which every reader treats as UNOWNED — the
    // degrade path stays restart-safe too.
    let instance = election
        .self_peer
        .clone()
        .unwrap_or_else(|| format!("anyrt-{}", std::process::id()));
    let boot_active = election.verdict.active;
    let mut sched = Scheduler::new(&instance, Box::new(now_s));
    sched.arm();
    // The standing built-ins follow the ELECTION, not a pin: a standby
    // boot seeds them ownerless (not runnable) and takeover stamps
    // them; device-pinned records are the ticker's reconcile job.
    let (device, boot_writes) = Device::boot(
        &instance,
        boot_active,
        standing_triggers(&space, &chat, ""),
        &chat_watch_id,
    );
    write_triggers(&client, &space, &anchor, &stores.triggers_ds, &boot_writes)?;
    let boot_agent_name = cfg.agent_name.clone();
    let shared = Arc::new(Shared {
        device: Mutex::new(device),
        scheduler: Mutex::new(sched),
        watcher: Mutex::new(Watcher::default()),
        backlog: Mutex::new(Vec::new()),
        event_sources: Mutex::new(BTreeMap::new()),
        chat_watch_id,
    });

    let ctx = Arc::new(RunCtx {
        cage,
        waiting: Mutex::new(WaitSet::overlays(pending)),
        client: client.clone(),
        cfg,
        traces,
        space: space.clone(),
        chat: chat.clone(),
        anchor: anchor.clone(),
        runs_anchor,
        triggers_ds: stores.triggers_ds.clone(),
        runs_ds: stores.runs_ds.clone(),
        aliases,
        code_space,
        secrets_guard,
        oauth,
        secret_store,
        declared,
        config_store,
        runtime,
        verdict: Mutex::new(election.verdict.clone()),
        self_peer: election.self_peer.clone(),
        pruned: election.pruned,
        live_runs: Mutex::new(BTreeMap::new()),
        status: Default::default(),
        activity: Default::default(),
        roster: Mutex::new(None),
        last_agent_name: Mutex::new(boot_agent_name),
    });

    let mut threads = vec![
        trigger_ticker(shared.clone(), ctx.clone(), shutdown.clone()),
        retention_thread(ctx.clone(), shutdown.clone()),
        presence_thread(shared.clone(), ctx.clone(), shutdown.clone()),
        llm_configs_thread(ctx.clone(), hard.into_keys().collect(), shutdown.clone()),
        activity_thread(ctx.clone(), shutdown.clone()),
    ];
    if election.enabled {
        threads.push(election_thread(
            shared.clone(),
            ctx.clone(),
            shutdown.clone(),
        ));
    }
    info!(
        "anyrt serving space={space} chat={chat} control=127.0.0.1:{} boot={:.1}s",
        ctx.cfg.control_port,
        boot.elapsed().as_secs_f64()
    );

    {
        let (shared, ctx, stop) = (shared.clone(), ctx.clone(), shutdown.clone());
        threads.push(std::thread::spawn(move || {
            while !stop.load(Ordering::Relaxed) {
                // the watch connects iff this device OWNS the enabled
                // chat-responder record (ADR-018 §3) — not merely muted:
                // nothing lands in the seen-set, so a later takeover's
                // snapshot yields the whole missed backlog (ADR-015 §3)
                if !answers_chat(&shared) {
                    sliced_sleep(Duration::from_millis(500), &stop);
                    continue;
                }
                // reconnect loop: each feed's snapshot re-seeds the
                // backlog scan; the watcher's seen-set dedups replays
                match watch_chat(&shared, &ctx, &stop) {
                    Ok(()) => {}
                    Err(e) => warn!("feed error: {e}; reconnecting in 2s"),
                }
                sliced_sleep(Duration::from_secs(2), &stop);
            }
        }));
    }

    Ok(Running {
        ctx,
        shared,
        threads,
    })
}

/// Trace retention (ADR-023 §6): host housekeeping, not a guest
/// program — it writes the trace store. First pass a minute after
/// boot, then hourly; a no-op unless `[traces] retain_*` / `max_bytes`
/// is set (every one has a default, so it always runs).
fn retention_thread(ctx: Arc<RunCtx>, stop: Arc<AtomicBool>) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        let configured = ctx.cfg.retain_conversations_s.is_some()
            || ctx.cfg.retain_jobs_s.is_some()
            || ctx.cfg.max_trace_bytes.is_some();
        if !configured {
            return;
        }
        sliced_sleep(Duration::from_secs(60), &stop);
        while !stop.load(Ordering::Relaxed) {
            // the sweep reads `stop` between requests: a shutdown ends
            // it at the next page, never a server-side read in flight
            // outliving the server (SYN-388)
            match ctx.expire_traces(&stop) {
                Ok(_) => {}
                Err(_) if stop.load(Ordering::Relaxed) => {
                    info!("trace retention: sweep stopped for shutdown")
                }
                Err(e) => warn!("trace retention failed: {e:#}"),
            }
            sliced_sleep(Duration::from_secs(3600), &stop);
        }
    })
}

/// The writes of the LLM configs (ADR-040 §3, §4): the catalog as soon
/// as this device may write it, the links not before a minute after
/// boot, then both hourly.
fn llm_configs_thread(
    ctx: Arc<RunCtx>,
    hard: BTreeSet<String>,
    stop: Arc<AtomicBool>,
) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        let Some(store) = ctx
            .config_store
            .as_ref()
            .filter(|s| s.llm_dataset.is_some())
        else {
            return;
        };
        let booted = Instant::now();
        while !stop.load(Ordering::Relaxed) {
            let active = ctx.verdict.lock().unwrap().active;
            let link = booted.elapsed() >= Duration::from_secs(60);
            let wait = match tend_llm_configs(store, &hard, active, link) {
                Ok(true) if link => 3600,
                Ok(_) => 10,
                Err(e) => {
                    warn!("llm configs: could not write the store ({e:#})");
                    600
                }
            };
            sliced_sleep(Duration::from_secs(wait), &stop);
        }
    })
}

/// One round of [`llm_configs_thread`]; false = the catalog waits. The
/// catalog write is safe beside an unseen one (`llmconfig::catalog_changes`
/// writes every field), so an account without a sync plan may make it. A
/// role row is one field and a stale device would undo a newer choice:
/// the links need [`holds_every_write`] too.
fn tend_llm_configs(
    store: &ServeConfigStore,
    hard: &BTreeSet<String>,
    active: bool,
    link: bool,
) -> Result<bool> {
    if !active {
        return Ok(false);
    }
    let status = store.client.sync_status(&store.space)?;
    let state = status["state"].as_str().unwrap_or_default();
    if !matches!(state, "synced" | "plan_required") {
        return Ok(false);
    }
    store.write_catalog()?;
    if link && holds_every_write(&store.client, state)? {
        store.link_roles(hard)?;
    }
    Ok(true)
}

/// The space is in sync, or the account has no sync plan and this is
/// its one device.
fn holds_every_write(c: &Client, state: &str) -> Result<bool> {
    Ok(match state {
        "synced" => true,
        "plan_required" => c.list_devices()?["devices"]
            .as_array()
            .is_some_and(|d| d.len() == 1),
        _ => false,
    })
}

/// Sleep in 100ms slices so a shutdown flag is observed promptly.
fn sliced_sleep(total: Duration, stop: &AtomicBool) {
    let mut left = total;
    while !stop.load(Ordering::Relaxed) && !left.is_zero() {
        let step = left.min(Duration::from_millis(100));
        std::thread::sleep(step);
        left -= step;
    }
}

/// A run's wall budget, seconds — the runner's deadline and the
/// stream's `budget.wall.limitS` (ADR-034 §1).
const RUN_TIMEOUT_S: f64 = 1200.0;

pub struct RunCtx {
    pub cage: Arc<Cage>,
    /// what the loop is waiting for (ADR-009 §8): unreadable overlays
    /// and missed programs — gates program runs, never the cage
    pub waiting: Mutex<WaitSet>,
    pub client: Arc<Client>,
    pub cfg: Config,
    /// trace storage (ADR-001 §8) — threaded into every Broker so the
    /// guest reads past runs through the same store serve writes
    pub traces: Arc<dyn TraceStore>,
    pub space: String,
    pub chat: String,
    pub anchor: String,
    /// the `bao/runs/v1` child — one synced `agent_runs` summary per
    /// run (ADR-023 §1), written by `publish_run`
    pub runs_anchor: String,
    /// the collections the triggers / runs records live in (ADR-027 §2)
    pub triggers_ds: String,
    pub runs_ds: String,
    /// resolver alias namespace (ADR-009 §2) — overlays + the `agent`
    /// default
    pub aliases: BTreeMap<String, String>,
    /// the agent overlay's space id (= aliases["agent"])
    pub code_space: String,
    /// the object guest http reads must never touch (the secrets
    /// object, or the config object on a pre-split server) — threaded
    /// into every Broker
    pub secrets_guard: Option<String>,
    /// managed OAuth state (ADR-011) — one per serve, threaded into
    /// every Broker
    pub oauth: Arc<crate::oauth::OauthState>,
    /// the secrets store (ADR-021 §4) — None on a server without the
    /// secrets object (seeds-only degraded mode)
    pub secret_store: Option<Arc<ServeSecretStore>>,
    /// the declared table (ADR-021 §8.1) — threaded into every Broker
    pub declared: Arc<DeclaredTable>,
    /// the agent-config store (ADR-006 §3) — read through, no cache
    pub config_store: Option<Arc<ServeConfigStore>>,
    /// runtime wiring for `runtime.get` (`any.base_url`,
    /// `overlays.aliases`) — per device, from the runtime config
    pub runtime: BTreeMap<String, Value>,
    /// single-active gate (ADR-015 §3): false = standby (chat watch
    /// disconnected; ownerless-trigger adoption and the standing
    /// built-ins idle — device-pinned triggers still fire, ADR-006
    /// §4). Written ONLY by the election thread after boot.
    /// `ctx.run()` itself is not gated — embedder/CLI runs are
    /// explicit. Held with the claim holder as ONE snapshot (the
    /// `Verdict` of the reconcile that produced it), written whole
    /// after a takeover finishes re-arming: the beat's `winner`
    /// (ADR-025 §1) and `GET /election` read this, never the registry.
    pub verdict: Mutex<crate::election::Verdict>,
    /// this device's peer id in the devices registry; None = server
    /// predates /v1/devices (election disabled, gate permanently true)
    pub self_peer: Option<String>,
    /// tombstoned device (ADR-015 §4): unlike standby, a pruned device
    /// fires NOTHING — not even its pins
    pub pruned: bool,
    /// every run in flight on this serve, by run id — chat, trigger
    /// and control runs alike. The control API's `POST /break/<runId>`
    /// resolves here (ADR-005 §3); entries live exactly as long as
    /// `run_program` does.
    pub live_runs: Mutex<BTreeMap<String, crate::triggers::LiveRun>>,
    /// serve-shared presence state (ADR-025): the `bao.status` syscall's
    /// write target + the presence thread's read; sole publisher = serve
    pub status: SharedPresence,
    /// the run activity stream's hand-off (ADR-034 §4): every run's
    /// emitter pushes frames here, the activity thread posts them
    pub activity: Arc<crate::activity::ActivityQueue>,
    /// the chat space's member roster for the sender fold (BOB-192,
    /// ADR-005 §5), with the instant it was read — refreshed by
    /// `resolve_sender` on age or on an unknown creator; None until
    /// the first successful read
    pub roster: Mutex<Option<(Instant, crate::triggers::Roster)>>,
    /// the agent's name at the last successful read (`agent_name`)
    pub last_agent_name: Mutex<String>,
}

impl RunCtx {
    pub fn new_run_id() -> String {
        format!("run_{}", &uuid::Uuid::new_v4().simple().to_string()[..16])
    }

    /// Cheap readiness check (no network, never clears pending —
    /// that's `ensure_ready`'s probe).
    pub fn is_ready(&self) -> bool {
        self.waiting.lock().unwrap().is_empty()
    }

    /// Re-probe the wait set (ADR-009 §8): an overlay clears when the
    /// space list shows it active, a missed program when it resolves.
    /// The error text is user-facing status — the watcher bubbles it
    /// into the chat while not ready.
    pub fn ensure_ready(&self) -> Result<()> {
        let mut waiting = self.waiting.lock().unwrap();
        if waiting.is_empty() {
            return Ok(());
        }
        let settled = waiting.settle(
            |sid| matches!(tracked_status(&self.client, sid), Ok(Some(ref st)) if st == "active"),
            |space, spec| self.program_present(space, spec),
            Instant::now(),
        );
        if settled.is_ok() {
            info!("wait set clear — agent ready");
        }
        settled
    }

    /// Does `name@vN` resolve in `space` on this device right now? The
    /// same resolver a run uses, addressed by raw space id (strict).
    fn program_present(&self, space: &str, spec: &str) -> bool {
        AnyModuleResolver::new(self.client.clone(), &self.space, None, self.aliases.clone())
            .resolve(&format!("{space}:{spec}"), None)
            .is_ok()
    }

    /// The synced per-run summary (ADR-023 §1): one `agent_runs` record
    /// per run in the `bao/runs/v1` child — every device sees every
    /// device's runs. Best-effort: the trace itself is already landed;
    /// a failed publish is logged, never fails the run.
    fn publish_run(&self, mut summary: Value, trigger: Option<&str>) {
        let Some(id) = summary["id"].as_str().map(str::to_string) else {
            return;
        };
        summary["triggerId"] = json!(trigger);
        if summary["device"].is_null() {
            summary["device"] = json!(self.self_peer);
        }
        // the record id is the run id; `id` inside a value is immutable
        // to the dataset validator — `runId` carries it in the row
        if let Some(o) = summary.as_object_mut() {
            o.remove("id");
        }
        if let Err(e) =
            self.client
                .upsert_record(&self.space, &self.runs_anchor, &self.runs_ds, &id, &summary)
        {
            warn!("agent_runs {id}: summary not published: {e}");
        }
    }

    /// Retention pass (ADR-023 §6): drop run bodies past the configured
    /// ages; summaries stay. No-op when nothing is configured.
    /// One retention sweep (ADR-023 §6). `stop` = the serve's shutdown
    /// flag; the sweep ends between requests once it is set.
    pub fn expire_traces(&self, stop: &AtomicBool) -> Result<usize> {
        let now = now_s();
        let conv = self.cfg.retain_conversations_s.map(|s| now - s as f64);
        let jobs = self.cfg.retain_jobs_s.map(|s| now - s as f64);
        let max = self.cfg.max_trace_bytes;
        if conv.is_none() && jobs.is_none() && max.is_none() {
            return Ok(0);
        }
        self.traces.expire(CHAT_PROGRAM, conv, jobs, max, stop)
    }

    /// The run's activity stream emitter (ADR-034 §1), built off the
    /// same stamp the beat carries so the two agree on id, title and
    /// start. The turn limit is known only when the caller set one:
    /// the default lives in the program.
    fn emitter(
        &self,
        broker: &Broker,
        spec: &str,
        args: &Value,
        stamp: &Value,
        trigger: Option<&str>,
    ) -> crate::activity::RunEmitter {
        let run = crate::activity::descriptor(
            stamp["id"].as_str().unwrap_or(""),
            stamp["title"].as_str().unwrap_or(spec),
            stamp["startedAt"].as_f64().unwrap_or(0.0),
            spec,
            args["space"].as_str().zip(args["chatId"].as_str()),
            trigger,
            self.self_peer.as_deref(),
        );
        // the runner sets the gauge when the store exists; the
        // `started` frame leaves before that
        broker
            .fuel_gauge
            .store(crate::runner::FUEL_PER_CELL, Ordering::Relaxed);
        crate::activity::RunEmitter::new(
            self.activity.clone(),
            run,
            broker.fuel_gauge.clone(),
            crate::runner::FUEL_PER_CELL,
            RUN_TIMEOUT_S,
            args["maxTurns"].as_u64(),
        )
    }

    /// Start the run's stream: the `started` frame, and the emitter
    /// on the broker. Returns the run descriptor, for a run that fails
    /// before it has an outcome.
    fn start_activity(
        &self,
        broker: &mut Broker,
        spec: &str,
        args: &Value,
        stamp: &Value,
        trigger: Option<&str>,
    ) -> Value {
        let emitter = self.emitter(broker, spec, args, stamp, trigger);
        emitter.started();
        let run = emitter.run().clone();
        broker.emitter = Some(emitter);
        run
    }

    /// End the run's stream (`bao.run.ended`, ADR-034 §1) and hand the
    /// outcome back. A run the cage could not start still ends.
    fn end_activity(&self, outcome: Result<RunOutcome>, run: &Value) -> Result<RunOutcome> {
        match outcome {
            Ok(mut outcome) => {
                if let Some(em) = outcome.broker.emitter.take() {
                    em.ended(
                        &outcome.status,
                        outcome.value["stop"].as_str(),
                        outcome.duration_ms,
                        outcome.fuel_used,
                        outcome.broker.mutations,
                    );
                }
                Ok(outcome)
            }
            Err(e) => {
                crate::activity::ended_without_outcome(&self.activity, run);
                Err(e)
            }
        }
    }

    /// The agent's name, for the messages the host posts. A failed read
    /// keeps the last name: a bubble must go out.
    pub fn agent_name(&self) -> String {
        let store = self
            .config_store
            .as_deref()
            .map(|s| s as &dyn crate::broker::ConfigStore);
        let mut last = self.last_agent_name.lock().unwrap();
        match crate::broker::agent_name(store, &self.cfg.agent_name) {
            Ok(name) => *last = name,
            Err(e) => warn!("agent name unreadable, keeping {:?}: {e}", *last),
        }
        last.clone()
    }

    fn broker(&self, spec: &str, run_id: String) -> Broker {
        let mut writer = TraceWriter::new(json!({"id": run_id, "program": spec,
                                             "host": "rust"}));
        if let Err(e) = writer.stream_to(self.traces.as_ref()) {
            warn!("trace streaming unavailable ({e}); will write at run end");
        }
        // agent config is read through the store (ADR-006 §3): the
        // seeds map is empty here — nothing to go stale
        let mut b = Broker::new(
            writer,
            BTreeMap::new(),
            self.cfg.secrets.clone(),
            // no local programs dir: serve resolves modules from the
            // space only (the resolver below) — never the filesystem
            None,
            Classifier::new(Some(&self.cfg.addr)),
        );
        b.secrets_guard = self.secrets_guard.clone();
        b.oauth = Some(self.oauth.clone());
        b.trace_store = Some(self.traces.clone());
        b.secret_store = self
            .secret_store
            .clone()
            .map(|s| s as Arc<dyn crate::broker::SecretSource>);
        b.config_store = self
            .config_store
            .clone()
            .map(|s| s as Arc<dyn crate::broker::ConfigStore>);
        b.declared = Some(self.declared.clone() as Arc<dyn DeclaredCredentials>);
        b.runtime = self.runtime.clone();
        b.presence = Some(self.status.clone());
        b.resolver = Some(Box::new(AnyModuleResolver::new(
            self.client.clone(),
            &self.space,
            None,
            self.aliases.clone(),
        )));
        b
    }

    pub fn run(
        &self,
        spec: &str,
        args: &Value,
        mailbox: SharedMailbox,
        interrupt: Arc<AtomicBool>,
        // Some(id) ties this run's trace to an id already handed to the
        // guest (agent_turns.traceRef); None mints a fresh one
        run_id: Option<String>,
        // the trigger that fired this run (ADR-023 §8: `triggerId` on
        // the run summary); None = chat/control/embedder run
        trigger: Option<&str>,
    ) -> Result<(String, RunResult)> {
        self.ensure_ready()?;
        let mut broker = self.broker(spec, run_id.unwrap_or_else(Self::new_run_id));
        broker.writer.trigger = trigger.map(str::to_string);
        let run_id = broker.writer.run_id();
        // the stamp + activity make this entry double as the presence
        // source: working beats carry the freshest live run (ADR-025 §1)
        let activity: crate::broker::SharedActivity = Default::default();
        broker.activity = Some(activity.clone());
        let stamp = run_stamp(&run_id, spec, args);
        let described = self.start_activity(&mut broker, spec, args, &stamp, trigger);
        self.live_runs.lock().unwrap().insert(
            run_id.clone(),
            crate::triggers::LiveRun {
                mailbox: mailbox.clone(),
                interrupt: interrupt.clone(),
                stamp: stamp.clone(),
                activity,
            },
        );
        let outcome = run_program(
            &self.cage,
            broker,
            spec,
            args,
            mailbox,
            interrupt,
            RUN_TIMEOUT_S,
        );
        self.live_runs.lock().unwrap().remove(&run_id);
        let outcome = self.end_activity(outcome, &described);
        let mut outcome = outcome?;
        // ADR-005 §3: a failed trailing log append leaves the run ok
        // and names itself in the result — surface it here, since the
        // chat wrapper never reads the value
        if let Some(e) = outcome.value.get("logError").and_then(|v| v.as_str()) {
            warn!("run {run_id}: agent_turns append failed after the reply landed — {e}");
        }
        // ADR-023 §3: a run whose trace could not be landed is a failed
        // run, named — never a silent gap
        let summary = outcome
            .broker
            .writer
            .dump(self.traces.as_ref())
            .map_err(|e| anyhow::anyhow!("trace.unpersisted: run {run_id}: {e:#}"))?;
        self.publish_run(summary, trigger);
        Ok((
            run_id.clone(),
            RunResult {
                // ok | error | interrupted — a hard break (ADR-005 §3)
                // must reach the chat wrapper as what it is, not as a
                // generic error
                status: match outcome.status.as_str() {
                    "ok" => "ok".into(),
                    "interrupted" => "interrupted".into(),
                    _ => "error".into(),
                },
                duration_ms: outcome.duration_ms,
                trace_ref: Some(run_id),
                fuel: Some(outcome.fuel_used as i64),
                error: outcome.error.map(|e| e.to_string()),
                missing_secrets: outcome.broker.missing_secrets.clone(),
                missing_programs: outcome.broker.missing_programs.clone(),
                mutated: outcome.broker.mutations > 0,
            },
        ))
    }

    /// One-shot program run for the control API's POST /run
    /// (ADR-009 §6): same resolver and trace discipline as `run`, but
    /// returns the full CLI-run envelope — the caller wants the
    /// program's VALUE, not just the status bookkeeping. `source`
    /// serves the entry spec from caller-provided text (InlineResolver)
    /// instead of a deployed program; its imports still resolve
    /// through the space resolver.
    pub fn run_value(&self, spec: &str, args: &Value, source: Option<&str>) -> Result<Value> {
        self.ensure_ready()?;
        let mut broker = self.broker(spec, Self::new_run_id());
        if let Some(src) = source {
            let inner = broker
                .resolver
                .take()
                .context("serve broker always carries a resolver")?;
            broker.resolver = Some(Box::new(crate::resolver::InlineResolver {
                spec: spec.to_string(),
                source: src.to_string(),
                inner,
            }));
        }
        let run_id = broker.writer.run_id();
        let mailbox: SharedMailbox = Default::default();
        let interrupt = Arc::new(AtomicBool::new(false));
        let activity: crate::broker::SharedActivity = Default::default();
        broker.activity = Some(activity.clone());
        let stamp = run_stamp(&run_id, spec, args);
        let described = self.start_activity(&mut broker, spec, args, &stamp, None);
        self.live_runs.lock().unwrap().insert(
            run_id.clone(),
            crate::triggers::LiveRun {
                mailbox: mailbox.clone(),
                interrupt: interrupt.clone(),
                stamp: stamp.clone(),
                activity,
            },
        );
        let outcome = run_program(
            &self.cage,
            broker,
            spec,
            args,
            mailbox,
            interrupt,
            RUN_TIMEOUT_S,
        );
        self.live_runs.lock().unwrap().remove(&run_id);
        let outcome = self.end_activity(outcome, &described);
        let mut outcome = outcome?;
        let summary = outcome
            .broker
            .writer
            .dump(self.traces.as_ref())
            .map_err(|e| anyhow::anyhow!("trace.unpersisted: run {run_id}: {e:#}"))?;
        self.publish_run(summary, None);
        Ok(json!({
            "status": outcome.status,
            "value": outcome.value,
            "error": outcome.error,
            "traceRef": run_id,
            "durationMs": outcome.duration_ms,
            "fuelUsed": outcome.fuel_used,
        }))
    }
}

/// `type: message` of a run's error envelope, clipped for a chat line.
fn short_error(raw: &str) -> String {
    let s = serde_json::from_str::<Value>(raw)
        .ok()
        .and_then(|v| {
            Some(format!(
                "{}: {}",
                v["type"].as_str()?,
                v["message"].as_str()?
            ))
        })
        .unwrap_or_else(|| raw.to_string());
    let s = s.replace('\n', " ");
    if s.chars().count() > 160 {
        format!("{}…", s.chars().take(160).collect::<String>())
    } else {
        s
    }
}

/// Post the credential-request bubble for each ref still `missing`
/// whose row does not already name this chat as the place a live
/// request sits (`requestedIn`; cleared by the write that sets the
/// value) — ADR-021 §2. Everything the UI renders comes off the row;
/// the message only links it.
/// The onboarding marker (BOB-78, ADR-021 §2): a missing model key on a
/// space that has never chosen a provider — the client renders the
/// provider chooser instead of the plain key card. Derived from state,
/// never tracked: the missing ref is the codegen tier's `api_key_ref` AND
/// every `llm.tier.*` row still equals the embedded seed
/// (`config_defaults.json`). A row seeded by a toml `[config]` table or
/// written by a previous choice differs, and the plain card is posted.
/// No config store (or an unreadable one) = no marker.
fn is_model_setup(missing_ref: &str, tier: impl Fn(&str) -> Option<Value>) -> bool {
    let defaults = crate::config::config_defaults();
    let tiers: Vec<(&String, &Value)> = defaults
        .iter()
        .filter(|(k, _)| k.starts_with("llm.tier."))
        .collect();
    let Some(codegen) = tier("llm.tier.codegen") else {
        return false;
    };
    if codegen.get("api_key_ref").and_then(|v| v.as_str()) != Some(missing_ref) {
        return false;
    }
    tiers.iter().all(|(key, seed)| {
        tier(key)
            .as_ref()
            .map(|row| tier_identity(row) == tier_identity(seed))
            == Some(true)
    })
}

/// The four fields that make a tier row THIS provider — what the seed and a
/// stored row are compared on (extra inferred keys never break equality).
fn tier_identity(row: &Value) -> [Option<String>; 4] {
    ["provider", "model", "base_url", "api_key_ref"].map(|k| {
        row.get(k)
            .and_then(|v| v.as_str())
            .map(|s| s.trim_end_matches('/').to_string())
    })
}

fn post_credential_requests(ctx: &RunCtx, refs: &[String]) -> usize {
    let Some(store) = &ctx.secret_store else {
        return 0;
    };
    let mut posted = 0;
    for r in refs {
        let rows = ctx
            .client
            .query(&ctx.space, &store.obj, &store.dataset, &json!({}))
            .unwrap_or_default();
        let row = rows
            .iter()
            .find(|row| row.get("key").and_then(|v| v.as_str()) == Some(r.as_str()));
        let status = row
            .and_then(|row| row.get("status"))
            .and_then(|v| v.as_str())
            .unwrap_or("missing");
        let requested_in = row
            .and_then(|row| row.get("requestedIn"))
            .and_then(|v| v.as_str());
        if status == "set" || requested_in == Some(ctx.chat.as_str()) {
            continue;
        }
        let label = row
            .and_then(|row| row.get("label"))
            .and_then(|v| v.as_str())
            .map(str::to_string)
            .unwrap_or_else(|| r.clone());
        let hosts: Vec<String> = row
            .and_then(|row| row.get("hosts"))
            .and_then(|v| v.as_array())
            .map(|a| {
                a.iter()
                    .filter_map(|h| h.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default();
        let used_for = if hosts.is_empty() {
            String::new()
        } else {
            format!(", used for {}", hosts.join(", "))
        };
        // BOB-78: a never-chosen space asking for its model key gets the
        // provider chooser — a `&setup=model` marker on the row LINK (the
        // server's strict body rejects extra attachment fields; the link
        // is stored opaquely and an old client reads only `key`, so it
        // renders today's plain card) and provider-neutral text.
        let setup_model = status != "rejected"
            && ctx.config_store.as_ref().is_some_and(|cs| {
                is_model_setup(r, |key| {
                    crate::broker::ConfigStore::read(cs.as_ref(), key)
                        .ok()
                        .flatten()
                })
            });
        let unreviewed = r.starts_with(crate::broker::LOCAL_KEY_PREFIX);
        let text = if unreviewed && status != "rejected" {
            // ADR-021 §8.2: the warning is in the TEXT (old clients render
            // only that); no program is named — a name would be the
            // requester's claim; the run is the provenance the host vouches for
            format!(
                "⚠ Code written by your agent (reviewed by no one) asks for a credential: {label} \
                 (`{r}`). It will be sent only to {}.",
                if hosts.is_empty() {
                    "nowhere".to_string()
                } else {
                    hosts.join(", ")
                }
            )
        } else if status == "rejected" {
            let code = row
                .and_then(|row| row.get("rejectedWith"))
                .and_then(|v| v.as_u64())
                .unwrap_or(401);
            let by = if hosts.is_empty() {
                "the service".to_string()
            } else {
                hosts.join(", ")
            };
            format!("The {label} was rejected by {by} ({code}) — please enter a new one (`{r}`).")
        } else if setup_model {
            "Before I can think, I need a language model. Choose a provider and paste its \
             API key — you can change this later in Model settings."
                .to_string()
        } else {
            format!("I need a credential to continue: {label} (`{r}`{used_for}).")
        };
        let marker = if setup_model { "&setup=model" } else { "" };
        let mut agent = json!({"name": ctx.agent_name(), "done": true});
        if let Some(run) = row
            .and_then(|row| row.get("requestedBy"))
            .and_then(Value::as_str)
            .filter(|_| unreviewed)
        {
            agent["debugLink"] = json!(run); // §8.2: the trace shows the code
        }
        let sent = ctx.client.chat_send(
            &ctx.space,
            &ctx.chat,
            &json!({
                "text": text,
                "agent": agent,
                "attachments": {"credreq": {
                    "type": "credential_request",
                    "link": format!("any://o/{}?key={r}{marker}", store.obj)}}}),
        );
        match sent {
            Ok(_) => {
                posted += 1;
                // requestedIn/At only — status was stamped by the miss;
                // re-asserting it here could undo a save that landed
                // between the miss and this write
                let patch = json!({"requestedIn": ctx.chat,
                                   "requestedAt": {"$date": now_rfc3339()}});
                if let Err(e) = upsert_secret_row(
                    &ctx.client,
                    &ctx.space,
                    &store.obj,
                    &store.dataset,
                    r,
                    &patch,
                ) {
                    warn!("secrets: could not stamp request for {r} ({e})");
                }
            }
            Err(e) => warn!("secrets: could not post request for {r} ({e})"),
        }
    }
    posted
}

/// Soft-break grace (ADR-005 §3): the guest only drains its mailbox
/// between turns, so a run stuck inside a long cell cannot honor
/// "stop" by itself. If the break item is still UNDRAINED after this
/// long, the flag goes up and the epoch callback traps the guest at
/// its next tick (a blocked host call — an LLM or HTTP request —
/// returns first; the broker does not yet check the flag mid-call).
/// A guest that HAS drained the item is wrapping up: the escalation
/// stands down and the run's wall deadline is the backstop.
const BREAK_GRACE: Duration = Duration::from_secs(20);

/// A stop landed on a live run. Hard: the watcher already set the
/// flag. Soft: arm the escalation — after BREAK_GRACE, if the break
/// item still sits in the mailbox (the guest never drained it), set
/// the flag (the Arc is the run's identity; a finished run's flag is
/// a dead letter).
fn on_break(chat: &str, live: &crate::triggers::LiveRun, hard: bool) {
    if hard {
        info!("hard break on chat {chat}");
        return;
    }
    info!(
        "soft break on chat {chat} (hard in {}s unless acknowledged)",
        BREAK_GRACE.as_secs()
    );
    let live = live.clone();
    let chat = chat.to_string();
    std::thread::spawn(move || {
        std::thread::sleep(BREAK_GRACE);
        let undrained = live
            .mailbox
            .lock()
            .unwrap()
            .iter()
            .any(|m| m["kind"] == "break");
        if !undrained {
            return; // acknowledged: the guest is wrapping up
        }
        if !live.interrupt.swap(true, Ordering::Relaxed) && Arc::strong_count(&live.interrupt) > 1 {
            info!("soft break on chat {chat} escalated to hard");
        }
    });
}

/// How a run the guest could not log ended — what the host puts in
/// the turn it writes in the guest's place (ADR-005 §3).
enum HostTurn<'a> {
    /// A hard break: the "Stopped." bubble is not a reply.
    Interrupted,
    /// The run died: `said` is the host's terminal line, the reply
    /// the user saw.
    Failed { said: &'a str },
}

/// The minimal `agent_turns` record for a run that ended before the
/// guest's own `append_turn` — a hard break or a death (ADR-005 §3).
/// The host writes `{userText, replies, interrupted, traceRef}` at the
/// data layer: the next boot window and the log-reading crons see the
/// exchange, so a follow-up ("done", "retry") lands after the request
/// it answers. Mirrors the guest's `_append_log` (log child = the chat
/// bundle's `bao/log/v1`, client-assigned seq, `searchText` = the
/// question then the replies). Skipped with a warning when the
/// agent_log type was never provisioned — only possible when the
/// chat's very first turn is the one that ended early.
fn append_host_turn(ctx: &RunCtx, user_text: &str, trace_ref: &str, end: HostTurn) -> Result<()> {
    write_host_turn(
        &ctx.client,
        &ctx.space,
        &ctx.chat,
        &ctx.agent_name(),
        user_text,
        trace_ref,
        end,
    )
}

fn write_host_turn(
    client: &Client,
    space: &str,
    chat: &str,
    agent_name: &str,
    user_text: &str,
    trace_ref: &str,
    end: HostTurn,
) -> Result<()> {
    let bundles = client.list_bundles(space)?;
    let root = bundles["bundles"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|b| b["rootId"] == json!(chat))
        .and_then(|b| b["id"].as_str())
        .context("chat is not a bundle root")?
        .to_string();
    let tid = client
        .list_types(space)?
        .into_iter()
        .find(|t| t["xKey"] == json!("agent_log"))
        .and_then(|t| t["id"].as_str().map(str::to_string))
        .context("agent_log type not provisioned yet (no turn ever logged)")?;
    // the guest declares the log store (ADR-017 §1); its collection is
    // read off the declaration, never composed (ADR-027 §2)
    let turns = dataset_collection(client, space, &tid, "agent_turns")?
        .context("agent_log type declares no agent_turns dataset")?;
    let child = client.bundle_child(space, &root, "bao/log/v1", &tid, &[])?;
    let log = child["objectId"]
        .as_str()
        .context("bundle_child returned no objectId")?
        .to_string();
    // ADR-017 §2: one past the highest id ever written, tombstones
    // included (a deleted id never reuses; tombstones carry no `seq`,
    // so the probe sorts on the record id = the zero-padded seq)
    let rows = client.query(
        space,
        &log,
        &turns,
        &json!({"includeDeleted": true, "sort": ["-id"], "limit": 1}),
    )?;
    let seq = rows
        .first()
        .and_then(|r| r["id"].as_str())
        .and_then(|id| id.parse::<i64>().ok())
        .unwrap_or(0)
        + 1;
    let (replies, interrupted, stop) = match end {
        HostTurn::Interrupted => (vec![], true, "break_hard"),
        HostTurn::Failed { said } => (vec![said], false, "error"),
    };
    let search_text = std::iter::once(user_text)
        .chain(replies.iter().copied())
        .filter(|p| !p.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    client.upsert_record(
        space,
        &log,
        &turns,
        &format!("{seq:08}"),
        &json!({
            "seq": seq, "fromAgent": agent_name,
            "userText": user_text, "replies": replies, "interrupted": interrupted,
            "traceRef": trace_ref, "searchText": search_text,
            "llm": {"stopReason": stop}}),
    )?;
    Ok(())
}

/// Start a run for `input` — or, when one is already live on this chat,
/// inject into its mailbox instead. Check-and-register happens under
/// ONE watcher lock: the watch thread and the ticker's backlog drain
/// may race to start.
fn start_or_inject(shared: &Arc<Shared>, ctx: &Arc<RunCtx>, input: ChatInput) {
    let mailbox: SharedMailbox = Default::default();
    let interrupt = Arc::new(AtomicBool::new(false));
    {
        let mut w = shared.watcher.lock().unwrap();
        if let Some(live) = w.live.get(&ctx.chat) {
            live.mailbox
                .lock()
                .unwrap()
                .push_back(json!({"kind": "inject", "text": input.text,
                                  "context": input.context,
                                  "messageId": input.message_id}));
            return;
        }
        w.live.insert(
            ctx.chat.clone(),
            LiveRun {
                mailbox: mailbox.clone(),
                interrupt: interrupt.clone(),
                ..Default::default()
            },
        );
    }
    let shared = shared.clone();
    let ctx = ctx.clone();
    std::thread::spawn(move || {
        let run_id = RunCtx::new_run_id();
        // agent code resolves through the explicit alias (ADR-009 §2);
        // codeSpace lets the guest read overlay data (skills) directly.
        // Other overlays ride along for the prompt's repo inventory —
        // `agent` is excluded (it has its own Runtime-context line).
        let overlays: Map<String, Value> = ctx
            .aliases
            .iter()
            .filter(|(name, _)| name.as_str() != "agent")
            .map(|(name, id)| (name.clone(), json!(id)))
            .collect();
        let args = json!({
            "space": ctx.space, "chatId": ctx.chat, "userText": input.text,
            "uiContext": input.context, "traceRef": run_id,
            "codeSpace": ctx.code_space, "overlays": overlays});
        let result = ctx.run(
            "agent:toolcaller@v1",
            &args,
            mailbox.clone(),
            interrupt,
            Some(run_id),
            Some(&shared.chat_watch_id),
        );
        // Take the run down FIRST: a message typed while the terminal
        // bubbles post must start a fresh run, not inject into this
        // dead mailbox (its id would enter `seen` and the message
        // would be lost for good — review). Whatever was injected
        // after the end is re-dispatched below.
        let leftovers: Vec<Value> = {
            let mut w = shared.watcher.lock().unwrap();
            w.conversation_done(&ctx.chat);
            mailbox.lock().unwrap().drain(..).collect()
        };
        if let Ok((trace_ref, rr)) = &result {
            // ADR-021 §2: one request bubble per missing ref (the host
            // is the only emitter). A run that died ON the miss — the
            // LLM key — gets the request instead of "Something broke".
            // …or on the destination's 401 (LlmError) — either way the
            // request bubble (or the "still waiting" line) IS the reply
            // "error" only: an interrupted run's reply is "Stopped.",
            // never the "Still waiting for the credential" line (review)
            let died_on_miss = rr.status == "error" && !rr.missing_secrets.is_empty();
            let posted = post_credential_requests(&ctx, &rr.missing_secrets);
            if died_on_miss && posted == 0 {
                // the bubble for this ref already sits in the chat
                // (dedup) — a silent turn would read as "bao is gone";
                // the last error rides along so the human can see WHY
                let refs = rr.missing_secrets.join("`, `");
                let why = rr
                    .error
                    .as_deref()
                    .map(short_error)
                    .filter(|s| !s.is_empty())
                    .map(|s| format!(" Last attempt: {s}"))
                    .unwrap_or_default();
                let _ = ctx.client.chat_send(
                    &ctx.space,
                    &ctx.chat,
                    &json!({
                    "text": format!("Still waiting for `{refs}` — see the credential prompt above.{why}"),
                    "agent": {"name": ctx.agent_name(), "done": true}}),
                );
            }
            if died_on_miss {
                // the request has no answer yet and nothing re-runs it
                // when the credential lands: the turn keeps it in the
                // next boot window (ADR-005 §3), so "done" after the
                // credential prompt resumes it
                let said = format!(
                    "Not answered: I am waiting for the credential `{}`.",
                    rr.missing_secrets.join("`, `")
                );
                if let Err(e) = append_host_turn(
                    &ctx,
                    &input.text,
                    trace_ref,
                    HostTurn::Failed { said: &said },
                ) {
                    warn!("failed turn not logged (trace {trace_ref}): {e}");
                }
            }
            // ADR-009 §8: a run that died asking for a program this
            // device hasn't synced yet is a WAIT, not a failure to
            // show: the miss joins the wait set, the message goes back
            // on the backlog (once), and the ticker re-runs it when the
            // program arrives. Only a run that changed nothing is safe
            // to re-run — the trace's mutate count is the oracle; a
            // second miss, or a miss after a mutation, fails loudly
            // below like any other error.
            let program_gap = rr.status == "error" && !rr.missing_programs.is_empty();
            if program_gap && !died_on_miss && !rr.mutated && input.deferrals == 0 {
                let added = ctx
                    .waiting
                    .lock()
                    .unwrap()
                    .wait_for_programs(&rr.missing_programs, Instant::now());
                let specs = rr
                    .missing_programs
                    .iter()
                    .map(|(_, spec)| format!("`{spec}`"))
                    .collect::<Vec<_>>()
                    .join(", ");
                warn!("deferred on a program miss ({specs}, {added} new) — re-run once it syncs");
                let _ = ctx.client.chat_send(
                    &ctx.space,
                    &ctx.chat,
                    &json!({
                    "text": format!(
                        "Still fetching my agent code: {specs} hasn't synced to this device yet. \
                         I'll answer as soon as it arrives."
                    ),
                    "agent": {"name": ctx.agent_name(), "done": true}}),
                );
                shared.backlog.lock().unwrap().push(ChatInput {
                    deferrals: input.deferrals + 1,
                    ..input.clone()
                });
            } else if rr.status == "interrupted" {
                // a hard break (ADR-005 §3): the host says the one thing
                // the guest no longer can — the run is over
                let _ = ctx.client.chat_send(
                    &ctx.space,
                    &ctx.chat,
                    &json!({
                    "text": "Stopped.",
                    "agent": {"name": ctx.agent_name(), "done": true,
                              "outcome": "interrupted", "debugLink": trace_ref}}),
                );
                // …and writes the turn the guest could not (ADR-005 §3):
                // without it the next boot window has no trace of the
                // stopped request and the model's view of the
                // conversation diverges from the chat on screen
                if let Err(e) =
                    append_host_turn(&ctx, &input.text, trace_ref, HostTurn::Interrupted)
                {
                    warn!("interrupted turn not logged (trace {trace_ref}): {e}");
                }
            } else if rr.status != "ok" && !died_on_miss {
                // The typed error goes INTO the chat and into the
                // turn the host writes below: the next turn boots with
                // the request and this line in its window, so the
                // model can act on it (FuelExhausted's text says to
                // redo the work in smaller chunks — a bare "something
                // broke" teaches nothing).
                let detail = rr.error.as_deref().map(|raw| {
                    serde_json::from_str::<Value>(raw)
                        .ok()
                        .and_then(|v| {
                            Some(format!(
                                "{}: {}",
                                v["type"].as_str()?,
                                v["message"].as_str()?
                            ))
                        })
                        .unwrap_or_else(|| raw.to_string())
                });
                // How the run ended rides the `agent` group (`outcome`,
                // the run id as `debugLink`), not the text (ADR-005 §3):
                // the client renders the mark, the text stays human
                let text = match detail {
                    Some(d) => format!("Something broke mid-run: {d}"),
                    None => "Something broke mid-run.".to_string(),
                };
                let _ = ctx.client.chat_send(
                    &ctx.space,
                    &ctx.chat,
                    &json!({
                    "text": text,
                    "agent": {"name": ctx.agent_name(), "done": true,
                              "outcome": "error", "debugLink": trace_ref}}),
                );
                // …and writes the turn the guest could not (ADR-005
                // §3): the boot window reads agent_turns, not the chat
                if let Err(e) = append_host_turn(
                    &ctx,
                    &input.text,
                    trace_ref,
                    HostTurn::Failed { said: &text },
                ) {
                    warn!("failed turn not logged (trace {trace_ref}): {e}");
                }
            }
        }
        for item in leftovers {
            if item["kind"] == "inject" {
                start_or_inject(
                    &shared,
                    &ctx,
                    ChatInput {
                        text: item["text"].as_str().unwrap_or_default().to_string(),
                        context: item["context"].clone(),
                        message_id: item["messageId"].as_str().unwrap_or_default().to_string(),
                        deferrals: 0,
                    },
                );
            }
        }
    });
}

fn watch_chat(shared: &Arc<Shared>, ctx: &Arc<RunCtx>, stop: &AtomicBool) -> Result<()> {
    for frame in ctx.client.subscribe_dataset(
        &ctx.space,
        &ctx.chat,
        "chat_messages",
        &json!({"sort": ["-createdAt"], "limit": 64}),
    )? {
        // shutdown and stand-down (ADR-015 §3) are observed per frame —
        // the read itself blocks until the server's next event/heartbeat
        // (ADR-009 open Q3); returning drops the stream
        if stop.load(Ordering::Relaxed) || !answers_chat(shared) {
            return Ok(());
        }
        match frame.event.as_str() {
            "ready" => continue,
            "closed" => return Ok(()),
            // snapshot backlog (ADR-009 §8): user messages newer than
            // the agent's last reply — texts sent while the runtime was
            // down or booting — are answered instead of dropped. The
            // watcher's seen-set dedups across reconnect snapshots.
            "snapshot" => {
                let backlog = snapshot_backlog(&frame.data);
                if backlog.is_empty() {
                    continue;
                }
                let ready = ctx.ensure_ready().is_ok();
                for record in backlog {
                    let record = resolve_reply(ctx, resolve_sender(ctx, record));
                    let action = shared
                        .watcher
                        .lock()
                        .unwrap()
                        .on_message(&ctx.chat, &record);
                    match &action {
                        WatchAction::Break { live, hard } => on_break(&ctx.chat, live, *hard),
                        WatchAction::BreakIdle => {
                            // the stop cancels messages still deferred on
                            // overlay sync — nothing must start for them
                            let dropped = std::mem::take(&mut *shared.backlog.lock().unwrap());
                            if !dropped.is_empty() {
                                info!(
                                    "break with no live run: dropped {} deferred message(s)",
                                    dropped.len()
                                );
                            }
                        }
                        _ => {}
                    }
                    if let WatchAction::Start = action {
                        let input = Watcher::input(&record);
                        note_chat_start(shared, ctx);
                        if ready {
                            info!("backlog conversation: {:?}", preview(&input.text));
                            start_or_inject(shared, ctx, input);
                        } else {
                            // no bubble for stale messages — a burst of
                            // "not ready" is noise; the ticker drains
                            // the queue once overlays sync
                            shared.backlog.lock().unwrap().push(input);
                        }
                    }
                }
            }
            "changes" => {
                for record in records_in(&frame.data) {
                    let record = resolve_reply(ctx, resolve_sender(ctx, record));
                    let action = shared
                        .watcher
                        .lock()
                        .unwrap()
                        .on_message(&ctx.chat, &record);
                    match &action {
                        WatchAction::Break { live, hard } => on_break(&ctx.chat, live, *hard),
                        WatchAction::BreakIdle => {
                            // the stop cancels messages still deferred on
                            // overlay sync — nothing must start for them
                            let dropped = std::mem::take(&mut *shared.backlog.lock().unwrap());
                            if !dropped.is_empty() {
                                info!(
                                    "break with no live run: dropped {} deferred message(s)",
                                    dropped.len()
                                );
                            }
                        }
                        _ => {}
                    }
                    if let WatchAction::Start = action {
                        let input = Watcher::input(&record);
                        note_chat_start(shared, ctx);
                        // deferred boot (ADR-009 §8): a message while
                        // overlays are pending gets a status bubble —
                        // the one host-authored operational reply —
                        // and queues for a real answer once synced
                        match ctx.ensure_ready() {
                            Ok(_) => {
                                info!("conversation started: {:?}", preview(&input.text));
                                start_or_inject(shared, ctx, input);
                            }
                            Err(status) => {
                                warn!("not ready: {status}");
                                let _ = ctx.client.chat_send(
                                    &ctx.space,
                                    &ctx.chat,
                                    &json!({
                                    "text": format!("Not ready yet: {status}."),
                                    "agent": {"name": ctx.agent_name(), "done": true}}),
                                );
                                shared.backlog.lock().unwrap().push(input);
                            }
                        }
                    }
                }
            }
            other => anyhow::bail!("unexpected frame {other:?}"),
        }
    }
    Ok(())
}

/// Messages newer than the last agent reply, oldest first. The
/// snapshot window is sorted `-createdAt`: walk from the newest record
/// and stop at the first finished agent message that asks for no
/// reaction (the watcher's rule, ADR-009 §8) — everything before it is
/// answered. Agent messages with `agent.react: true` count as
/// unanswered input. Snapshot records are bare docs (each carries its
/// own `id`), unlike the `{id, doc}` entries of `changes` frames.
fn snapshot_backlog(data: &Value) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    for rec in data["records"].as_array().unwrap_or(&Vec::new()) {
        if !crate::triggers::asks_reaction(rec) {
            // a done:false progress bubble is not an answer — keep
            // scanning; the cut is the last TERMINAL self reply
            if rec["agent"]["done"].as_bool().unwrap_or(true) {
                break;
            }
            continue;
        }
        // a control record (a Stop pressed during a feed gap) must
        // reach on_message — it is text-less by contract
        if crate::triggers::is_control(rec) {
            out.push(rec.clone());
            continue;
        }
        // content = text OR attachments (the server enforces at least
        // one); an attachment-only message is real input, not noise
        let has_text = rec["text"].as_str().is_some_and(|t| !t.is_empty());
        let has_atts = rec["attachments"]
            .as_object()
            .is_some_and(|a| !a.is_empty());
        if has_text || has_atts {
            out.push(rec.clone());
        }
    }
    out.reverse();
    out
}

/// Log-safe head of a message (char-boundary aware — byte slicing
/// panics mid-codepoint).
fn preview(text: &str) -> String {
    text.chars().take(60).collect()
}

/// The NEW `chat_messages` records in a `changes` frame. Only `added`
/// entries are input: an `updated` entry is a reaction toggle or a
/// text edit on a message that already had its turn, and neither
/// starts or injects a run (ADR-018 §2). Reading `updated` too made
/// a reaction on a message older than the process — absent from the
/// watcher's seen-set, which is seeded from the unanswered backlog
/// only — look like a fresh message, and the agent re-answered it.
///
/// And only an `added` entry WITH `ops` is a message (ADR-009 §8
/// promoted rows, BOB-204): `added` means the row entered the watch's
/// visible window, not that it was written. The server keeps one row
/// past the window's limit and, when a visible row is deleted, slides
/// it into view as `added` with its stored doc and NO ops — nothing
/// was written, so there is no change to ship. A written record always
/// carries ops (its stamps at least). The watch uses no projection,
/// the one case where a real change can ship empty ops.
/// A reply's referent, read from the chat before the watcher sees the
/// record (ADR-005 §5, BOB-65): deleted rows included so a tombstone
/// folds as such; a failed read folds as "not found" — a reply never
/// stalls on its target. Not an effect: like the record itself, it is
/// host-side input; the folded text is what the trace records.
fn resolve_reply(ctx: &RunCtx, record: Value) -> Value {
    Watcher::with_reply(record, |id| {
        match ctx.client.query(
            &ctx.space,
            &ctx.chat,
            "chat_messages",
            &json!({"filter": {"id": id}, "includeDeleted": true, "limit": 1}),
        ) {
            Ok(mut rows) if !rows.is_empty() => Some(rows.remove(0)),
            Ok(_) => None,
            Err(e) => {
                warn!("reply target {id}: {e}");
                None
            }
        }
    })
}

/// How long a roster read stays fresh — a rename or a join shows up
/// within this; an unknown creator forces an earlier re-read, at most
/// once per `ROSTER_MISS_BACKOFF` so a stream of messages from an
/// identity nobody lists does not hammer the members route.
const ROSTER_TTL: Duration = Duration::from_secs(600);
const ROSTER_MISS_BACKOFF: Duration = Duration::from_secs(30);

/// A human message's sender, resolved against the chat space's member
/// roster before the watcher sees the record (ADR-005 §5, BOB-192):
/// the roster is read once and cached on the ctx, re-read when stale
/// or when the creator is not in it; a creator the roster never
/// names goes to the identity directory. Like the reply referent,
/// host-side input and not an effect — the folded text is what the
/// trace records. A failed read leaves the record as it was: a name
/// is never worth a stalled message.
fn resolve_sender(ctx: &RunCtx, record: Value) -> Value {
    if Watcher::sender_id(&record).is_none() {
        return record;
    }
    let creator = Watcher::sender_id(&record).unwrap_or("").to_string();
    let mut cached = ctx.roster.lock().unwrap();
    let now = Instant::now();
    let reread = match cached.as_ref() {
        None => true,
        Some((at, roster)) => {
            let age = now.duration_since(*at);
            age > ROSTER_TTL || (!roster.names.contains_key(&creator) && age > ROSTER_MISS_BACKOFF)
        }
    };
    if reread {
        match ctx.client.members(&ctx.space) {
            Ok(rows) => *cached = Some((now, crate::triggers::Roster::from_members(&rows))),
            Err(e) => warn!("members of {}: {e}", ctx.space),
        }
    }
    let Some((_, roster)) = cached.as_mut() else {
        return record;
    };
    Watcher::with_sender(record, roster, |id| match ctx.client.identity(id) {
        Ok(v) => v.get("name").and_then(|n| n.as_str()).map(str::to_string),
        Err(e) => {
            warn!("identity {id}: {e}");
            None
        }
    })
}

fn records_in(data: &Value) -> Vec<Value> {
    let mut out = Vec::new();
    if let Some(batches) = data.as_array() {
        for batch in batches {
            for entry in batch["added"].as_array().unwrap_or(&Vec::new()) {
                if entry["ops"].as_array().is_none_or(Vec::is_empty) {
                    warn!(
                        "chat message {} entered the window with no ops — a row promoted \
                         from past the limit, not a new message (ADR-009 §8)",
                        entry["id"].as_str().unwrap_or("")
                    );
                    continue;
                }
                let mut rec = entry["doc"].as_object().cloned().unwrap_or_default();
                rec.insert("id".into(), entry["id"].clone());
                out.push(Value::Object(rec));
            }
        }
    }
    out
}

fn trigger_ticker(
    shared: Arc<Shared>,
    ctx: Arc<RunCtx>,
    stop: Arc<AtomicBool>,
) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        // "why isn't it firing" must be answerable from the log
        // (ADR-006 §4 observability): gate and reconcile failures log
        // on TRANSITIONS — visible without flooding a 5s loop.
        let mut was_ready = true;
        let mut reconcile_failing = false;
        loop {
            sliced_sleep(Duration::from_secs(5), &stop);
            if stop.load(Ordering::Relaxed) {
                return;
            }
            // pruned (ADR-015 §4): a tombstoned device fires NOTHING —
            // standby, by contrast, still fires its device-pinned
            // records. Boot already warned loudly; stay quiet here.
            if ctx.pruned {
                continue;
            }
            // deferred boot (ADR-009 §8): don't burn trigger runs (and
            // the circuit breaker) while overlays are still syncing.
            // This is a PROBE, not the cheap check — readiness must
            // clear without waiting for a chat message (the backlog
            // drain below and trigger start both hang off it); a no-op
            // once synced.
            match ctx.ensure_ready() {
                Err(e) => {
                    if was_ready {
                        info!("trigger ticker: paused — {e}");
                        was_ready = false;
                    }
                    continue;
                }
                Ok(()) => {
                    if !was_ready {
                        info!("trigger ticker: overlays ready — resuming");
                        was_ready = true;
                    }
                }
            }
            if answers_chat(&shared) {
                // answer user messages deferred while overlays were syncing
                let deferred: Vec<ChatInput> = std::mem::take(&mut *shared.backlog.lock().unwrap());
                for input in deferred {
                    info!("deferred conversation: {:?}", preview(&input.text));
                    start_or_inject(&shared, &ctx, input);
                }
            }
            // the dataset is the source of truth (ADR-006 §4): converge
            // the registry on the records — adopt pins + (when active)
            // unowned records, refresh edited definitions, evict
            // repinned and deleted ones. Runs on standby too: pins are
            // election-independent.
            //
            // The read and the step share the device lock (ADR-037 §2):
            // a read taken before another thread's step — a takeover
            // that stamped the responder — is older than the registry,
            // and reconciling on it would evict the entry that step
            // just stamped until the next pass.
            let pass = {
                let mut dev = shared.device.lock().unwrap();
                ctx.client
                    .query(&ctx.space, &ctx.anchor, &ctx.triggers_ds, &json!({}))
                    .map(|recs| {
                        // adopt stamps, then the health pass: enabled-
                        // but-inert definitions get marked on their
                        // records (and the marks cleared once fixed)
                        step_and_write(
                            &mut dev,
                            &ctx,
                            Event::Reconcile {
                                recs: &recs,
                                now: now_s(),
                            },
                        )
                    })
            };
            match pass {
                Err(e) => {
                    if !reconcile_failing {
                        warn!(
                            "agent_triggers reconcile query failed ({e}) — \
                             registry runs unrefreshed until it recovers"
                        );
                        reconcile_failing = true;
                    }
                }
                Ok(writes) => {
                    if reconcile_failing {
                        info!("agent_triggers reconcile recovered");
                        reconcile_failing = false;
                    }
                    for w in &writes {
                        if let Write::Set {
                            id,
                            why: Why::Adopt,
                            ..
                        } = w
                        {
                            info!("trigger adopted from dataset: {id:?}");
                        }
                    }
                    reconcile_event_sources(&shared, &ctx, &stop);
                }
            }
            let due: Vec<Trigger> = {
                let mut dev = shared.device.lock().unwrap();
                let sched = shared.scheduler.lock().unwrap();
                let mut out = Vec::new();
                for t in dev.registry.values_mut() {
                    if t.kind == "cron" && sched.cron_due(t) {
                        out.push(t.clone());
                        sched.advance_cron(t);
                    } else if sched.once_due(t) {
                        out.push(t.clone());
                        // consume the shot before the run: at-most-once even
                        // if the run path dies mid-way (ADR-006 §4)
                        t.enabled = false;
                    }
                }
                out
            };
            for t in due {
                let rr = run_trigger_program(&ctx, &t.id, &t.program, &t.args);
                finish_run(&shared, &ctx, &t.id, &rr);
            }
        }
    })
}

/// One trigger fire: the program run, folded into a RunResult (a run
/// path failure is an error result, never a panic).
fn run_trigger_program(ctx: &RunCtx, trigger_id: &str, program: &str, args: &Value) -> RunResult {
    let mailbox: SharedMailbox = Default::default();
    let interrupt = Arc::new(AtomicBool::new(false));
    ctx.run(program, args, mailbox, interrupt, None, Some(trigger_id))
        .map(|(_, rr)| rr)
        .unwrap_or_else(|e| RunResult {
            status: "error".into(),
            duration_ms: 0,
            trace_ref: None,
            fuel: None,
            error: Some(e.to_string()),
            missing_secrets: Vec::new(),
            missing_programs: Vec::new(),
            mutated: false,
        })
}

/// Run bookkeeping (ADR-006 §4): the breaker + scheduler state on the
/// registry entry and the run fields on the record, decided by the
/// machine. Run history is the `agent_runs` summary the run itself
/// published (ADR-023 §8). A no-op if the trigger was evicted mid-run.
fn finish_run(shared: &Shared, ctx: &RunCtx, trigger_id: &str, rr: &RunResult) {
    drive(
        shared,
        ctx,
        Event::RunFinished {
            id: trigger_id,
            status: &rr.status,
            now: now_s(),
        },
    );
}

/// Feed one event to the trigger machine (ADR-037) and perform the
/// record writes it returns. The device lock is held across the
/// writes: the ticker's next reconcile must read a record this step
/// already stamped, or it would evict an entry the step just adopted.
/// A step that takes records reads them under the same lock (the
/// ticker's reconcile pass, `takeover`).
/// A failed write is dropped — the dataset is the source of truth and
/// the next reconcile converges on it.
fn drive(shared: &Shared, ctx: &RunCtx, ev: Event) -> Vec<Write> {
    step_and_write(&mut shared.device.lock().unwrap(), ctx, ev)
}

/// `drive` for a caller that already holds the device lock.
fn step_and_write(dev: &mut Device, ctx: &RunCtx, ev: Event) -> Vec<Write> {
    let writes = dev.step(ev);
    let _ = write_triggers(
        &ctx.client,
        &ctx.space,
        &ctx.anchor,
        &ctx.triggers_ds,
        &writes,
    );
    writes
}

/// Perform the machine's record writes (ADR-006 §4): a `Create` is the
/// whole record, a `Set` only its fields — each with its own CRDT
/// version, so it never carries a field it did not change over a
/// concurrent write. Every write is tried; the first error returns.
fn write_triggers(
    client: &Client,
    space: &str,
    anchor: &str,
    dataset: &str,
    writes: &[Write],
) -> Result<()> {
    let mut first: Option<AnyError> = None;
    for w in writes {
        let res = match w {
            Write::Create { id, record } => {
                client.upsert_record(space, anchor, dataset, id, record)
            }
            Write::Set { id, fields, .. } => {
                client.set_record_fields(space, anchor, dataset, id, fields)
            }
        };
        if let Err(e) = res {
            first.get_or_insert(e);
        }
    }
    match first {
        Some(e) => Err(e.into()),
        None => Ok(()),
    }
}

// --- event sources (ADR-018 §2) ------------------------------------------------

/// Converge the live source threads on the registry: one watch per
/// distinct `(space, chat object)` across this device's enabled
/// `chat_messages` event triggers — a record's `spec.spaceId`, else
/// the agent space. New sources get a thread; sources no trigger
/// needs any more (disabled, repinned away, deleted, breaker-tripped)
/// get their thread stopped.
fn reconcile_event_sources(shared: &Arc<Shared>, ctx: &Arc<RunCtx>, stop: &Arc<AtomicBool>) {
    let desired = {
        let dev = shared.device.lock().unwrap();
        desired_event_sources(&dev.registry, &dev.instance, &ctx.space)
    };
    let mut live = shared.event_sources.lock().unwrap();
    let stale: Vec<(String, String)> = live
        .keys()
        .filter(|k| !desired.contains_key(*k))
        .cloned()
        .collect();
    for key in stale {
        if let Some(flag) = live.remove(&key) {
            flag.store(true, Ordering::Relaxed);
            info!("event source stopped: chat {} in space {}", key.1, key.0);
        }
    }
    for ((space, object_id), trigger_ids) in desired {
        if live.contains_key(&(space.clone(), object_id.clone())) {
            continue;
        }
        let flag = Arc::new(AtomicBool::new(false));
        live.insert((space.clone(), object_id.clone()), flag.clone());
        info!("event source started: chat {object_id} in space {space} → {trigger_ids:?}");
        let (shared, ctx, stop) = (shared.clone(), ctx.clone(), stop.clone());
        std::thread::spawn(move || event_source_thread(shared, ctx, space, object_id, flag, stop));
    }
}

/// One chat object's watch (ADR-018 §2, live-only): reconnect loop
/// around the SSE feed in the source's own space; a snapshot only
/// seeds the seen-set, `changes` fire the triggers that name this
/// source. Exits when its own flag (source no longer desired) or the
/// serve-wide stop is raised.
fn event_source_thread(
    shared: Arc<Shared>,
    ctx: Arc<RunCtx>,
    space: String,
    object_id: String,
    own_stop: Arc<AtomicBool>,
    stop: Arc<AtomicBool>,
) {
    let halted = || own_stop.load(Ordering::Relaxed) || stop.load(Ordering::Relaxed);
    let mut state = EventSource::default();
    while !halted() {
        let feed = ctx.client.subscribe_dataset(
            &space,
            &object_id,
            CHAT_MESSAGES,
            &json!({"sort": ["-createdAt"], "limit": 64}),
        );
        match feed {
            Err(e) => warn!(
                "event source {object_id} in space {space}: subscribe failed ({e}); retrying in 2s"
            ),
            Ok(frames) => {
                for frame in frames {
                    if halted() {
                        return;
                    }
                    match frame.event.as_str() {
                        "ready" => {}
                        "closed" => break,
                        "snapshot" => {
                            let records = frame.data["records"]
                                .as_array()
                                .cloned()
                                .unwrap_or_default();
                            state.seed(&records);
                        }
                        "changes" => {
                            for record in state.fresh(records_in(&frame.data)) {
                                fire_event(&shared, &ctx, &space, &object_id, &record);
                            }
                        }
                        other => {
                            warn!("event source {object_id}: unexpected frame {other:?}");
                            break;
                        }
                    }
                }
            }
        }
        sliced_sleep(Duration::from_secs(2), &stop);
    }
}

/// Fire every enabled trigger of this device that names the
/// `(space, object_id)` source, sequentially in the source thread,
/// with full run bookkeeping. Deferred boot (ADR-009 §8) drops the
/// event rather than queueing it — live-only means live-only.
fn fire_event(shared: &Shared, ctx: &RunCtx, space: &str, object_id: &str, record: &Value) {
    if let Err(status) = ctx.ensure_ready() {
        warn!("event on chat {object_id} dropped — not ready: {status}");
        return;
    }
    let targets: Vec<Trigger> = {
        let dev = shared.device.lock().unwrap();
        dev.registry
            .values()
            .filter(|t| t.owner == dev.instance && t.enabled && !is_chat_watch(&t.id))
            .filter(|t| matches!(event_source(t), Some((CHAT_MESSAGES, oid)) if oid == object_id))
            .filter(|t| event_space(t, &ctx.space) == space)
            .cloned()
            .collect()
    };
    for t in targets {
        let args = event_args(&t, space, object_id, record);
        info!(
            "event trigger {:?} fired by message {:?} on chat {object_id}",
            t.id,
            record.get("id").and_then(|v| v.as_str()).unwrap_or("")
        );
        let rr = run_trigger_program(ctx, &t.id, &t.program, &args);
        finish_run(shared, ctx, &t.id, &rr);
    }
}

/// The election reconcile loop (ADR-015 §3/§4): poll the registry,
/// flip the gate on verdict transitions. The ONLY writer of
/// `ctx.verdict` after boot, so read-then-store is race-free.
fn election_thread(
    shared: Arc<Shared>,
    ctx: Arc<RunCtx>,
    stop: Arc<AtomicBool>,
) -> std::thread::JoinHandle<()> {
    use crate::election::Flip;
    std::thread::spawn(move || {
        let Some(peer) = ctx.self_peer.clone() else {
            return; // enabled implies a peer id; belt and braces
        };
        let mut read_failing = false;
        loop {
            sliced_sleep(crate::election::POLL, &stop);
            if stop.load(Ordering::Relaxed) {
                return;
            }
            let Some(verdict) =
                crate::election::reconcile(&ctx.client, &peer, crate::election::APP_SLUG)
            else {
                // transient read failure — keep the last state, and say
                // so once: a standby whose registry reads keep failing
                // must not look like a healthy standby in the log
                if !read_failing {
                    warn!(
                        "election: registry read failed — keeping the last verdict ({}) \
                         until it recovers",
                        ctx.verdict.lock().unwrap().describe()
                    );
                    read_failing = true;
                }
                continue;
            };
            if read_failing {
                info!("election: registry reads recovered");
                read_failing = false;
            }
            let last = ctx.verdict.lock().unwrap().clone();
            match verdict.flip_from(&last) {
                // "use this device" on the device that is already
                // active (ADR-015 §3): no gate change, but an explicit
                // act — the takeover runs again and re-stamps the
                // election-following records. This is the manual
                // repair when a stamp of another device took the chat
                // responder away from the winner.
                Flip::Renewed => {
                    takeover(&shared, &ctx);
                    *ctx.verdict.lock().unwrap() = verdict;
                    info!(
                        "election: claim renewed — this device, still the active bao, \
                         takes the chat responder again"
                    );
                }
                Flip::Takeover => {
                    takeover(&shared, &ctx);
                    let claim = verdict.claim_seq.unwrap_or(0);
                    // the snapshot moves AFTER re-arm, gate and winner
                    // together: a beat in the takeover window still
                    // says standby + the old winner, never standby
                    // naming this very device
                    *ctx.verdict.lock().unwrap() = verdict;
                    info!("election: TAKEOVER — this device is now the active bao (claim {claim})");
                }
                Flip::StandDown => {
                    *ctx.verdict.lock().unwrap() = verdict.clone();
                    // the new active device answers these; in-flight
                    // runs finish on their own (never interrupt a turn)
                    shared.backlog.lock().unwrap().clear();
                    // the standing built-ins stop firing here and the
                    // chat responder is released on its record — the
                    // one stand-down write (ADR-018 §3). Device-pinned
                    // records stay runnable — that's the pin.
                    drive(&shared, &ctx, Event::StandDown);
                    info!("election: stand-down — {}", verdict.describe());
                }
                // no gate change; the claim holder may still have moved
                // (a switch between two OTHER devices) and rides the
                // next beat. The standby repeat lives in the presence
                // thread (ADR-015 §5), not here.
                Flip::None => *ctx.verdict.lock().unwrap() = verdict,
            }
        }
    })
}

/// Takeover prep (ADR-015 §3), run BEFORE the gate flips: read the
/// trigger records, then let the machine move the election-following
/// set — the standing built-ins re-arm strictly forward (a missed
/// occurrence while standby does not exist — the ADR-006 §4 cold-sync
/// rule; prevents the wake-and-replay burst) and the chat responder
/// is re-stamped (ADR-018 §3). Device-pinned records never move on an
/// election flip. A failed read still takes the standing set over;
/// the responder then waits for the next flip.
fn takeover(shared: &Shared, ctx: &RunCtx) {
    // the read and the step share the device lock, as in the ticker's
    // reconcile pass (ADR-037 §2)
    let mut dev = shared.device.lock().unwrap();
    let recs = ctx
        .client
        .query(&ctx.space, &ctx.anchor, &ctx.triggers_ds, &json!({}))
        .ok();
    step_and_write(
        &mut dev,
        ctx,
        Event::Takeover {
            recs: recs.as_deref(),
        },
    );
}

/// Does this device answer chat right now — own the enabled
/// chat-responder record (ADR-018 §3)?
fn answers_chat(shared: &Shared) -> bool {
    shared.device.lock().unwrap().answers_chat()
}

/// A conversation start counts as one "run" on the responder's rollup
/// (no per-message run records — turns are logged as agent_turns).
fn note_chat_start(shared: &Shared, ctx: &RunCtx) {
    drive(shared, ctx, Event::ChatStart { now: now_s() });
}

/// The id of the chat-responder record, when the store holds one.
fn find_chat_watch(
    client: &Client,
    space: &str,
    anchor: &str,
    dataset: &str,
) -> Result<Option<String>> {
    Ok(query_all(client, space, anchor, dataset)
        .context("reading agent_triggers for the chat responder")?
        .iter()
        .filter_map(|r| r.get("id").and_then(|v| v.as_str()))
        .find(|id| is_chat_watch(id))
        .map(str::to_string))
}

/// Seed the chat-responder record once (ADR-018 §3): an existing
/// `chat-watch*` record is left untouched (its owner/enabled are user
/// state); otherwise write `chat-watch`, falling through generation
/// suffixes when the bare id was tombstoned by a delete. Returns the
/// live id and the trigger when this call created it. Only the
/// bootstrap calls this (ADR-006 §0).
fn seed_chat_watch(
    client: &Client,
    space: &str,
    anchor: &str,
    dataset: &str,
    chat: &str,
    owner: &str,
) -> Result<(String, Option<Trigger>)> {
    let recs = client
        .query(space, anchor, dataset, &json!({}))
        .context("reading agent_triggers to seed the chat responder")?;
    if let Some(id) = recs
        .iter()
        .filter_map(|r| r.get("id").and_then(|v| v.as_str()))
        .find(|id| is_chat_watch(id))
    {
        return Ok((id.to_string(), None));
    }
    for gen in 1..=5u32 {
        let id = if gen == 1 {
            CHAT_WATCH_ID.to_string()
        } else {
            format!("{CHAT_WATCH_ID}-g{gen}")
        };
        let t = chat_watch_trigger(&id, chat, owner);
        match client.upsert_record(space, anchor, dataset, &id, &trigger_to_record(&t)) {
            Ok(reply) if reply_tombstoned(&reply) => continue,
            Ok(_) => return Ok((id, Some(t))),
            Err(e) if e.code.contains("record_deleted") => continue,
            Err(e) => return Err(e).context("seeding the chat responder record"),
        }
    }
    anyhow::bail!("chat responder: every generation id is tombstoned")
}

/// A modify reply whose rejections say the id is a deleted record.
fn reply_tombstoned(reply: &Value) -> bool {
    reply["rejections"].as_array().is_some_and(|rs| {
        rs.iter().any(|r| {
            ["reason", "code"]
                .iter()
                .any(|k| r[k].as_str().is_some_and(|v| v.contains("record_deleted")))
        })
    })
}

// --- the localhost control API -------------------------------------------------

/// The loopback control API — one listener for the life of the
/// handle (ADR-009 §6). `GET /state` and `POST /bootstrap` answer in
/// every state; every other route needs the running loop.
fn control_api(
    server: tiny_http::Server,
    sup: Arc<Supervisor>,
    stop: Arc<AtomicBool>,
) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        // recv_timeout instead of incoming_requests: the accept loop
        // must observe the shutdown flag (ADR-009 §6)
        while !stop.load(Ordering::Relaxed) {
            let mut req = match server.recv_timeout(Duration::from_millis(250)) {
                Ok(Some(r)) => r,
                Ok(None) => continue,
                Err(e) => {
                    error!("control API accept failed: {e}");
                    return;
                }
            };
            let path = req.url().to_string();
            let method = req.method().as_str().to_string();
            let mut body = String::new();
            let _ = std::io::Read::read_to_string(req.as_reader(), &mut body);
            let reply = supervisor_control(&sup, &method, &path, &body);
            let (status, payload) = match reply {
                Ok(v) => (200, v),
                Err(e) => (400, json!({"error": format!("{e:#}")})),
            };
            let data = payload.to_string();
            let _ = req.respond(
                tiny_http::Response::from_string(data)
                    .with_status_code(status)
                    .with_header(
                        "Content-Type: application/json"
                            .parse::<tiny_http::Header>()
                            .unwrap(),
                    ),
            );
        }
    })
}

/// The routes that need no running loop, then the loop's own.
fn supervisor_control(sup: &Supervisor, method: &str, path: &str, body: &str) -> Result<Value> {
    let route = path.split('?').next().unwrap_or("").trim_matches('/');
    match (method, route) {
        ("GET", "state") => Ok(json!({
            "state": sup.state().as_str(),
            "space": sup.running().map(|(_, ctx)| ctx.space.clone()),
            "error": *sup.last_error.lock().unwrap(),
        })),
        ("POST", "bootstrap") => Ok(json!({"space": bootstrap(&sup.cfg)?})),
        _ => match sup.running() {
            Some((shared, ctx)) => handle_control(&shared, &ctx, method, path, body),
            None => anyhow::bail!("the agent is not running (state: {})", sup.state().as_str()),
        },
    }
}

fn handle_control(
    shared: &Shared,
    ctx: &RunCtx,
    method: &str,
    path: &str,
    body: &str,
) -> Result<Value> {
    let parts: Vec<&str> = path.trim_matches('/').split('/').collect();
    let mut dev = shared.device.lock().unwrap();
    // a mutating route: the machine decides the write, then the
    // response is the entry as it stands
    let mutate = |dev: &mut Device, id: &str, ev: Event| -> Result<Value> {
        dev.registry.get(id).context("trigger not found")?;
        step_and_write(dev, ctx, ev);
        dev.registry
            .get(id)
            .map(trigger_to_record)
            .context("trigger not found")
    };
    match (method, parts.as_slice()) {
        // presence observability (ADR-025 §7): exactly what the next
        // beat would carry + the scheduler state, for "is it beating?"
        ("GET", ["status"]) => {
            let run = current_run(&ctx.live_runs.lock().unwrap());
            let state = if run.is_some() { "working" } else { "idle" };
            Ok(json!({
                "envelope": status_envelope(&presence_identity(ctx), &ctx.status, run, state, &beat_role(shared, &dev.registry, ctx), now_s()),
                "beatSec": STATUS_BEAT_S,
            }))
        }
        // election observability (ADR-015 §5): the verdict snapshot
        // the beat carries — no live registry read, so the two can
        // never disagree
        ("GET", ["election"]) => {
            let verdict = ctx.verdict.lock().unwrap().clone();
            Ok(json!({
                "app": crate::election::APP_SLUG,
                "enabled": ctx.self_peer.is_some(),
                "active": verdict.active,
                "peerId": ctx.self_peer,
                "winner": verdict.winner,
            }))
        }
        // break a run in flight — ANY run: chat, trigger, control
        // (ADR-005 §3). The id is what every trace, log line and
        // Stopped-bubble debugLink shows. Body `{"hard": bool}`.
        ("POST", ["break", run_id]) => {
            let hard = serde_json::from_str::<Value>(body)
                .ok()
                .and_then(|b| b.get("hard").and_then(|h| h.as_bool()))
                .unwrap_or(false);
            let live = ctx
                .live_runs
                .lock()
                .unwrap()
                .get(*run_id)
                .cloned()
                .context("no run in flight with that id")?;
            crate::triggers::break_live_run(&live, hard);
            on_break(run_id, &live, hard);
            Ok(json!({"run": run_id, "hard": hard}))
        }
        ("GET", ["triggers"]) => Ok(Value::Array(dev.registry.values().map(rollup).collect())),
        ("GET", ["triggers", id]) => {
            let t = dev.registry.get(*id).context("trigger not found")?;
            Ok(json!({"id": t.id})
                .as_object()
                .cloned()
                .map(|mut m| {
                    m.extend(
                        trigger_to_record(t)
                            .as_object()
                            .cloned()
                            .unwrap_or_default(),
                    );
                    Value::Object(m)
                })
                .unwrap())
        }
        // run history = the run summaries (ADR-023 §8): every run this
        // trigger fired, newest first, on the bao/runs/v1 child
        ("GET", ["triggers", id, "runs"]) => {
            let rows = ctx.client.query(
                &ctx.space,
                &ctx.runs_anchor,
                &ctx.runs_ds,
                &json!({"filter": {"triggerId": id}, "sort": ["-startedAt"],
                        "limit": 20}),
            )?;
            Ok(Value::Array(rows))
        }
        // The mutating routes write THROUGH to the dataset (ADR-006 §4:
        // the dataset is the source of truth — a registry-only edit
        // would be reverted by the next reconcile tick).
        ("PATCH", ["triggers", id]) => {
            dev.registry.get(*id).context("trigger not found")?;
            let patch: Map<String, Value> = serde_json::from_str(body)?;
            let ev = Event::Patch {
                id,
                spec: patch.get("spec"),
                enabled: patch.get("enabled").and_then(|v| v.as_bool()),
            };
            mutate(&mut dev, id, ev)
        }
        ("POST", ["triggers", id, "enable"]) => mutate(&mut dev, id, Event::Enable { id }),
        ("POST", ["triggers", id, "disable"]) => mutate(&mut dev, id, Event::Disable { id }),
        // one-shot program run (ADR-009 §6): {program, args?} runs a
        // deployed program (serve resolver: space programs + overlay
        // aliases, alias-qualified specs); {source, args?, program?}
        // runs caller-provided program TEXT instead — the entry module
        // comes from the body (program names the trace, default
        // "adhoc@v1"), its use() imports still resolve through the
        // space resolver. Either way → the CLI run envelope {status,
        // value, error, traceRef, durationMs, fuelUsed}. Runs inline
        // on the control thread; the trigger registry lock is released
        // first so a long run never stalls the ticker.
        ("POST", ["run"]) => {
            drop(dev);
            let req: Map<String, Value> = serde_json::from_str(body)
                .context("body must be JSON: {program | source, args?}")?;
            let source = req.get("source").and_then(|v| v.as_str());
            let spec = match req.get("program").and_then(|v| v.as_str()) {
                Some(p) => p,
                None if source.is_some() => "adhoc@v1",
                None => anyhow::bail!(
                    "body must carry program: \"<alias:name@vN>\" or source: \"<python>\""
                ),
            };
            let args = req.get("args").cloned().unwrap_or_else(|| json!({}));
            ctx.run_value(spec, &args, source)
        }
        _ => anyhow::bail!("no route: {method} {path}"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::Overlay;
    use crate::testutil::StubTransport;

    fn overlay(space: &str, invite: Option<&str>) -> Overlay {
        Overlay {
            space: space.into(),
            invite: invite.map(str::to_string),
        }
    }

    fn scripted(replies: &[(u16, Value)]) -> (Client, crate::testutil::CallLog) {
        let stub = StubTransport::new();
        for (status, body) in replies {
            stub.push(*status, body.clone());
        }
        let log = stub.log();
        (Client::with_transport(Box::new(stub)), log)
    }

    fn spaces_reply(rows: Value) -> (u16, Value) {
        (200, json!({"spaces": rows}))
    }

    // --- bao.status beats (ADR-025 §7): StubTransport publish sequence --

    /// The single-device role every pre-BOB-111 sequence ran under.
    fn active() -> BeatRole {
        BeatRole {
            responder: true,
            winner: None,
        }
    }

    #[test]
    fn not_answering_log_speaks_only_when_the_state_changes() {
        // ADR-015 §5: the first observation is the baseline (the boot
        // line said it); then one line per change of the reason, one
        // for the flip back to answering, nothing while a state holds
        let standby = || {
            Some(
                "election: standby (the active bao is peer A) — chat is not answered here"
                    .to_string(),
            )
        };
        let moved = || {
            Some(
                "election: standby (the active bao is peer B) — chat is not answered here"
                    .to_string(),
            )
        };
        let mut l = NotAnsweringLog::default();
        assert_eq!(l.note(standby()), None); // baseline, boot line covers it
        assert_eq!(l.note(standby()), None);
        assert_eq!(l.note(standby()), None); // however long it holds
        assert_eq!(l.note(moved()), moved()); // the winner moved
        assert_eq!(l.note(moved()), None);
        assert_eq!(l.note(None), Some(ANSWERING_LINE.to_string())); // answers again
        assert_eq!(l.note(None), None);
        assert_eq!(l.note(standby()), standby()); // a fresh silence is logged once
        assert_eq!(l.note(standby()), None);

        // an answering boot is silent until something changes
        let mut l = NotAnsweringLog::default();
        assert_eq!(l.note(None), None);
        assert_eq!(l.note(None), None);
        assert_eq!(l.note(standby()), standby());
    }

    fn status_calls(log: &crate::testutil::CallLog) -> Vec<Value> {
        log.lock()
            .unwrap()
            .iter()
            .filter(|(m, p, _)| m == "POST" && p == "/v1/events")
            .map(|(_, _, b)| b.clone().unwrap_or_default()["data"].clone())
            .collect()
    }

    // --- bao.run.* (ADR-034 §7): a real Broker, the poster, the bus ------

    #[test]
    fn a_run_posts_its_activity_frames_on_the_account_bus() {
        use crate::activity::{descriptor, ActivityQueue, Poster, RunEmitter};
        let queue: Arc<ActivityQueue> = Default::default();
        let mut b = Broker::new(
            TraceWriter::new(json!({"id": "run_act"})),
            BTreeMap::new(),
            BTreeMap::new(),
            None,
            Classifier::new(None),
        );
        let run = descriptor(
            "run_act",
            "tidy up",
            100.0,
            "agent:toolcaller@v1",
            None,
            Some("trg_1"),
            None,
        );
        let em = RunEmitter::new(queue.clone(), run, b.fuel_gauge.clone(), 1000, 1200.0, None);
        em.started();
        b.emitter = Some(em);
        b.try_span_begin(
            "cell",
            None,
            json!({"cell": "c1", "turn": 2, "preview": "x", "code": "x"}),
        )
        .unwrap();
        // a tool method with an inner effect, then a bare effect
        b.try_span_begin(
            "any.get_object",
            Some("getter".into()),
            json!({"spaceConfig": "sp1", "object_id": "o1"}),
        )
        .unwrap();
        b.call("fuel.state", json!({})).unwrap(); // inner primitive: not a step
        b.span_end(true, Some(json!({"id": "o1"})), None).unwrap();
        b.call("fuel.state", json!({})).unwrap(); // the cell's own effect: a step
        b.span_end(true, Some(json!({"digest": "ok"})), None)
            .unwrap();
        b.emitter
            .take()
            .unwrap()
            .ended("ok", Some("done"), 10, 5, 0);

        let stub = crate::testutil::StubTransport::new();
        let log = stub.log();
        let client = Client::with_transport(Box::new(stub));
        let mut poster = Poster::default();
        while let Some(frame) = poster.next(&queue, Duration::ZERO) {
            post_activity(&client, &frame);
        }
        let posted: Vec<Value> = log
            .lock()
            .unwrap()
            .iter()
            .filter(|(m, p, _)| m == "POST" && p == "/v1/events")
            .map(|(_, _, b)| b.clone().unwrap_or_default())
            .collect();
        let types: Vec<&str> = posted.iter().filter_map(|e| e["type"].as_str()).collect();
        assert_eq!(
            types,
            [
                "bao.run.started",
                "bao.run.cell",
                "bao.run.steps",
                "bao.run.cell_end",
                "bao.run.ended"
            ]
        );
        for e in &posted {
            assert_eq!(e["scope"], "account");
            assert_eq!(e["target"], "run_act");
            assert_eq!(e["data"]["run"]["title"], "tidy up");
            // the client routes on these two: no chat = not a chat
            // window's run; the trigger says what fired it
            assert!(e["data"]["run"]["chat"].is_null(), "no chat on this run");
            assert_eq!(e["data"]["run"]["trigger"], "trg_1");
        }
        // the merged steps frame: each step once, in its final state,
        // seq = its record in the trace
        let steps = posted[2]["data"]["steps"].as_array().unwrap();
        let names: Vec<&str> = steps.iter().filter_map(|s| s["name"].as_str()).collect();
        assert_eq!(names, ["any.get_object", "fuel.state"]);
        for s in steps {
            assert_eq!(s["state"], "done");
            let seq = s["seq"].as_i64().unwrap();
            let rec = b.writer.records.iter().find(|r| r["seq"] == seq).unwrap();
            let name = rec.get("effect").unwrap_or(&rec["name"]);
            assert_eq!(*name, s["name"], "seq is the trace handle");
        }
        assert_eq!(steps[0]["class"], "read");
        assert_eq!(steps[0]["label"], "Reading {object} in {space}");
        assert_eq!(steps[0]["refs"]["object"], "o1");
        assert_eq!(steps[1]["category"], "self");
        assert_eq!(posted[1]["data"]["cell"]["turn"], 2);
        assert_eq!(posted[3]["data"]["cell"]["digest"], "ok");
        assert_eq!(
            posted[3]["data"]["cell"]["counts"],
            json!({"any.get_object": 1, "fuel.state": 1})
        );
    }

    #[test]
    fn status_envelope_shape_matches_the_adr() {
        let status: SharedPresence = Default::default();
        let v = status_envelope("peer1", &status, None, "idle", &active(), 100.0);
        assert_eq!(v["type"], "bao.status");
        assert_eq!(v["scope"], "account");
        assert_eq!(v["target"], "peer1");
        assert_eq!(v["data"]["identity"], "peer1");
        assert_eq!(v["data"]["state"], "idle");
        assert!(v["data"]["run"].is_null(), "no run while idle");
        assert!(v["data"].get("line").is_none(), "no line when unset");
    }

    #[test]
    fn status_envelope_carries_the_responder_role() {
        // BOB-111: a standby beats too (state idle) — only `role`
        // tells it from the device that answers chat (the responder,
        // not the election gate); `winner` names the election's holder
        let status: SharedPresence = Default::default();
        let v = status_envelope("peer1", &status, None, "idle", &active(), 100.0);
        assert_eq!(v["data"]["role"], "active");
        assert!(v["data"].get("winner").is_none(), "no claim known");
        let standby = BeatRole {
            responder: false,
            winner: Some("mac".into()),
        };
        let v = status_envelope("peer1", &status, None, "idle", &standby, 100.0);
        assert_eq!(v["data"]["state"], "idle");
        assert_eq!(v["data"]["role"], "standby");
        assert_eq!(v["data"]["winner"], "mac");
    }

    #[test]
    fn presence_pass_republishes_on_a_role_flip() {
        // a takeover/stand-down shows on the bus within a poll, not a
        // full beat later (ADR-025 §2 change signature)
        let (c, log) = scripted(&[]);
        let status: SharedPresence = Default::default();
        let mut st = PresenceLoop::default();
        let standby = BeatRole {
            responder: false,
            winner: Some("mac".into()),
        };
        assert!(presence_pass(
            &c, "peer1", &status, None, &standby, &mut st, 0.0
        )); // boot
        assert!(!presence_pass(
            &c, "peer1", &status, None, &standby, &mut st, 1.0
        )); // not due
        let won = BeatRole {
            responder: true,
            winner: Some("peer1".into()),
        };
        assert!(presence_pass(
            &c, "peer1", &status, None, &won, &mut st, 2.0
        )); // flip ⇒ immediate
        assert!(!presence_pass(
            &c, "peer1", &status, None, &won, &mut st, 3.0
        ));
        let beats = status_calls(&log);
        assert_eq!(beats.len(), 2);
        assert_eq!(beats[0]["role"], "standby");
        assert_eq!(beats[0]["winner"], "mac");
        assert_eq!(beats[1]["role"], "active");
        assert_eq!(beats[1]["winner"], "peer1");
    }

    #[test]
    fn status_envelope_working_carries_run_and_line() {
        let status: SharedPresence = Default::default();
        status.set_line("wiring the UI atom", 99.0);
        let run = json!({"id": "run_1", "title": "impl BOB-73", "startedAt": 1.0});
        let v = status_envelope("peer1", &status, Some(run), "working", &active(), 100.0);
        assert_eq!(v["data"]["state"], "working");
        assert_eq!(v["data"]["run"]["id"], "run_1");
        assert_eq!(v["data"]["run"]["title"], "impl BOB-73");
        assert_eq!(v["data"]["line"], "wiring the UI atom");
        assert_eq!(v["data"]["lineAt"], 99.0);
    }

    #[test]
    fn status_envelope_line_decays_past_90s() {
        let status: SharedPresence = Default::default();
        status.set_line("stale soon", 100.0);
        let at = 100.0;
        let v = status_envelope("peer1", &status, None, "idle", &active(), at + 90.0);
        assert_eq!(v["data"]["line"], "stale soon"); // fresh at the edge
        let v = status_envelope("peer1", &status, None, "idle", &active(), at + 90.001);
        assert!(v["data"].get("line").is_none(), "decayed — machine truth");
    }

    #[test]
    fn current_run_is_the_freshest_stamped_entry_with_live_activity() {
        use crate::triggers::LiveRun;
        let mut runs: BTreeMap<String, LiveRun> = BTreeMap::new();
        assert_eq!(current_run(&runs), None);
        runs.insert(
            "run_a".into(),
            LiveRun {
                stamp: json!({"id": "run_a", "title": "older", "startedAt": 1.0}),
                ..Default::default()
            },
        );
        runs.insert(
            "run_b".into(),
            LiveRun {
                stamp: json!({"id": "run_b", "title": "fresher", "startedAt": 2.0}),
                ..Default::default()
            },
        );
        // a stampless (watcher-style) entry never wins
        runs.insert("chat1".into(), LiveRun::default());
        let run = current_run(&runs).unwrap();
        assert_eq!(run["id"], "run_b");
        assert_eq!(run["cells"], 0);
        assert!(run.get("cell").is_none(), "no preview before a tool call");
        // tool calls noted on the run's activity ride the folded value
        runs.get("run_b")
            .unwrap()
            .activity
            .note_cell(Some("c.query(space,\n  filter)"));
        let run = current_run(&runs).unwrap();
        assert_eq!(run["cells"], 1);
        assert_eq!(run["cell"], "c.query(space, filter)");
    }

    #[test]
    fn run_stamp_title_is_the_chat_text_or_spec() {
        let stamp = run_stamp(
            "run_1",
            "agent:toolcaller@v1",
            &json!({"userText": "  fix the flaky test  "}),
        );
        assert_eq!(stamp["title"], "fix the flaky test");
        let stamp = run_stamp("run_2", "myProg@v1", &json!({}));
        assert_eq!(stamp["title"], "myProg@v1"); // deterministic fallback
    }

    #[test]
    fn a_signed_out_server_is_not_a_beat_warning() {
        let err = |status: u16, code: &str| AnyError {
            status,
            code: code.into(),
            message: String::new(),
        };
        assert!(is_signed_out(&err(401, "auth.required")));
        assert!(!is_signed_out(&err(401, "control.forbidden")));
        assert!(!is_signed_out(&err(500, "internal")));
    }

    #[test]
    fn presence_pass_publishes_the_adr_sequence() {
        // ADR-025 §7: boot → idle → working (run start ⇒ immediate,
        // +run title) → tool call ⇒ immediate (+cells/cell) → line set
        // ⇒ immediate → run end ⇒ immediate idle → cadence beat with
        // the line decayed → shutdown. Runs come and go through the
        // live-runs registry, exactly as `RunCtx::run` maintains it.
        use crate::triggers::LiveRun;
        let (c, log) = scripted(&[]);
        let status: SharedPresence = Default::default();
        let mut runs: BTreeMap<String, LiveRun> = BTreeMap::new();
        let mut st = PresenceLoop::default();
        let mut t = 0.0;
        let pass = |runs: &BTreeMap<String, LiveRun>, st: &mut PresenceLoop, t| {
            presence_pass(&c, "peer1", &status, current_run(runs), &active(), st, t)
        };
        pass(&runs, &mut st, t); // boot beat at once
        pass(&runs, &mut st, t + 1.0); // cadence: not due
        t += 10.0;
        pass(&runs, &mut st, t); // idle
        runs.insert(
            "run_1".into(),
            LiveRun {
                stamp: json!({"id": "run_1", "title": "hello there", "startedAt": t}),
                ..Default::default()
            },
        );
        // run start republishes within a poll — no cadence wait
        pass(&runs, &mut st, t + 1.0);
        runs.get("run_1")
            .unwrap()
            .activity
            .note_cell(Some("c.query(space)"));
        // ...and so does every tool call (the live counter)
        pass(&runs, &mut st, t + 2.0);
        status.set_line("greeting the user", t + 3.0);
        pass(&runs, &mut st, t + 3.0); // immediate on set
        runs.remove("run_1");
        pass(&runs, &mut st, t + 4.0); // immediate idle
        pass(&runs, &mut st, t + 5.0); // no change: not due
        t += 95.0; // past the 90s decay from the line's set (ADR-025 §3)
        pass(&runs, &mut st, t); // cadence, line gone
        publish_status_beat(&c, "peer1", &status, None, "shutdown", &active(), t + 1.0);
        let mut i = status_calls(&log).into_iter();
        let boot = i.next().unwrap();
        assert_eq!(boot["state"], "boot");
        assert_eq!(boot["identity"], "peer1");
        let idle = i.next().unwrap();
        assert_eq!(idle["state"], "idle");
        let working = i.next().unwrap();
        assert_eq!(working["state"], "working");
        assert_eq!(working["run"]["title"], "hello there");
        assert_eq!(working["run"]["cells"], 0);
        let called = i.next().unwrap();
        assert_eq!(called["run"]["cells"], 1);
        assert_eq!(called["run"]["cell"], "c.query(space)");
        let lined = i.next().unwrap();
        assert_eq!(lined["line"], "greeting the user");
        let idle2 = i.next().unwrap();
        assert_eq!(idle2["state"], "idle");
        assert!(idle2["run"].is_null(), "run ended");
        let idle3 = i.next().unwrap();
        assert_eq!(idle3["state"], "idle");
        assert!(idle3.get("line").is_none(), "line decayed");
        let last = i.next().unwrap();
        assert_eq!(last["state"], "shutdown");
        assert!(i.next().is_none());
    }

    #[test]
    fn presence_pass_resets_gen_on_publish_only() {
        // a beat swallows the change signature; without one a set waits
        // at most a beat interval, never a full cadence
        let (c, _log) = scripted(&[]);
        let status: SharedPresence = Default::default();
        let mut st = PresenceLoop::default();
        assert!(presence_pass(
            &c,
            "p",
            &status,
            None,
            &active(),
            &mut st,
            0.0
        ));
        status.set_line("x", 0.5);
        assert!(presence_pass(
            &c,
            "p",
            &status,
            None,
            &active(),
            &mut st,
            0.5
        ));
        assert!(!presence_pass(
            &c,
            "p",
            &status,
            None,
            &active(),
            &mut st,
            1.0
        ));
    }

    /// The six replies a host-written turn reads and writes through:
    /// bundles, types, the log type's datasets, the log child, the seq
    /// probe, the upsert.
    fn host_turn_replies(last_id: &str) -> Vec<(u16, Value)> {
        vec![
            (200, json!({"bundles": [{"id": "b1", "rootId": "chat1"}]})),
            (
                200,
                json!({"types": [{"id": "t-log", "xKey": "agent_log"}]}),
            ),
            (
                200,
                json!({"datasets": [{"key": "agent_turns", "collection": "t-log_agent_turns"}]}),
            ),
            (200, json!({"objectId": "log1"})),
            (200, json!({"records": [{"id": last_id}]})),
            (200, json!({})),
        ]
    }

    fn written_turn(log: &crate::testutil::CallLog) -> (String, Value) {
        let calls = log.lock().unwrap();
        let (method, path, body) = calls.last().unwrap().clone();
        assert_eq!(
            (method.as_str(), path.as_str()),
            ("POST", "/v1/spaces/s1/modify")
        );
        let rec = body.unwrap()["records"][0].clone();
        (
            rec["id"].as_str().unwrap().to_string(),
            rec["ops"][0]["value"].clone(),
        )
    }

    #[test]
    fn a_failed_run_leaves_its_request_and_the_error_line_in_the_log() {
        // BOB-244: the boot window reads agent_turns, so a run that
        // died keeps its request there — with the line the user saw
        let (c, log) = scripted(&host_turn_replies("00000041"));
        let said = "Something broke mid-run: LlmError: Not signed in to Claude Code.";
        write_host_turn(
            &c,
            "s1",
            "chat1",
            "bao",
            "make this text lowercase",
            "run_1",
            HostTurn::Failed { said },
        )
        .unwrap();
        let (id, turn) = written_turn(&log);
        assert_eq!(id, "00000042");
        assert_eq!(
            turn,
            json!({
                "seq": 42, "fromAgent": "bao",
                "userText": "make this text lowercase", "replies": [said],
                "interrupted": false, "traceRef": "run_1",
                "searchText": format!("make this text lowercase {said}"),
                "llm": {"stopReason": "error"}})
        );
    }

    #[test]
    fn a_hard_broken_run_leaves_its_request_with_no_reply() {
        let (c, log) = scripted(&host_turn_replies("00000007"));
        write_host_turn(
            &c,
            "s1",
            "chat1",
            "bao",
            "count to a million",
            "run_2",
            HostTurn::Interrupted,
        )
        .unwrap();
        let (id, turn) = written_turn(&log);
        assert_eq!(id, "00000008");
        assert_eq!(
            turn,
            json!({
                "seq": 8, "fromAgent": "bao",
                "userText": "count to a million", "replies": [],
                "interrupted": true, "traceRef": "run_2",
                "searchText": "count to a million",
                "llm": {"stopReason": "break_hard"}})
        );
    }

    // --- the agent space by its mark (ADR-006 §0) ---

    #[test]
    fn pick_agent_space_applies_the_order_rule() {
        let row = |id: &str, extra: Value| {
            let mut r = json!({"id": id, "name": id, "status": "active"});
            for (k, v) in extra.as_object().unwrap() {
                r[k] = v.clone();
            }
            r
        };
        let bao = json!({"anySpaceType": "bao"});
        // no marked row
        assert_eq!(pick_agent_space(&[row("a", json!({}))]), None);
        assert_eq!(pick_agent_space(&[]), None);
        // a row named bao with no mark is not the agent space
        assert_eq!(pick_agent_space(&[row("bao", json!({}))]), None);
        // one marked row — derived or regular
        let derived = row(
            "d",
            json!({"anySpaceType": "bao", "derived": true, "createdAt": "2026-01-01T00:00:00Z"}),
        );
        assert_eq!(
            pick_agent_space(std::slice::from_ref(&derived)),
            Some("d".into())
        );
        assert_eq!(pick_agent_space(&[row("r", bao.clone())]), Some("r".into()));
        // a regular space comes before a derived one, even a later one
        let regular = row(
            "r",
            json!({"anySpaceType": "bao", "createdAt": "2026-11-30T00:00:00Z"}),
        );
        assert_eq!(
            pick_agent_space(&[derived.clone(), regular.clone()]),
            Some("r".into())
        );
        // among regular spaces the earliest createdAt wins
        let early = row(
            "z",
            json!({"anySpaceType": "bao", "createdAt": "2026-11-01T00:00:00Z"}),
        );
        assert_eq!(
            pick_agent_space(&[regular.clone(), early.clone()]),
            Some("z".into())
        );
        // on a tie, the lower id
        let tie = row(
            "a",
            json!({"anySpaceType": "bao", "createdAt": "2026-11-01T00:00:00Z"}),
        );
        assert_eq!(pick_agent_space(&[early.clone(), tie]), Some("a".into()));
        // the instant decides, not its text: 02:30+02:00 is before 02:10+01:00
        let summer = row(
            "s",
            json!({"anySpaceType": "bao", "createdAt": "2026-10-25T02:30:00+02:00"}),
        );
        let winter = row(
            "w",
            json!({"anySpaceType": "bao", "createdAt": "2026-10-25T02:10:00+01:00"}),
        );
        assert_eq!(pick_agent_space(&[winter, summer]), Some("s".into()));
        // a deleted marked row does not count
        let mut gone = early.clone();
        gone["status"] = json!("deleted");
        assert_eq!(pick_agent_space(&[gone, regular]), Some("r".into()));
        // the raw rows of the space-list query carry the mark in settings
        let raw = json!({"id": "q", "settings": {"anySpaceType": "bao"}});
        assert_eq!(pick_agent_space(&[raw]), Some("q".into()));
    }

    #[test]
    fn resolve_agent_space_reads_the_mark_or_the_redefined_name() {
        let fake = crate::testutil::FakeSpace::new();
        fake.seed_space(json!({"id": "s-other", "name": "bao", "status": "active"}));
        fake.seed_space(
            json!({"id": "s-bao", "name": "Bao", "status": "active", "anySpaceType": "bao"}),
        );
        let c = Client::with_transport(Box::new(fake));
        assert_eq!(resolve_agent_space(&c, None).unwrap(), Some("s-bao".into()));
        // redefined: a strict lookup by name or id, the mark is not used
        assert_eq!(
            resolve_agent_space(&c, Some("bao")).unwrap(),
            Some("s-other".into())
        );
        assert_eq!(
            resolve_agent_space(&c, Some("s-other")).unwrap(),
            Some("s-other".into())
        );
        assert_eq!(resolve_agent_space(&c, Some("nope")).unwrap(), None);
        // `find_space("bao")` names the agent space: the mark first
        assert_eq!(find_space(&c, "bao").unwrap(), "s-bao");
        assert_eq!(find_space(&c, "s-other").unwrap(), "s-other");
        assert!(find_space(&c, "nope").is_err());
        // the note names the marked space that a redefined lookup skips
        let other = redefined_note(&c, "bao", Some("s-other")).unwrap();
        assert!(
            other.contains("s-other") && other.contains("s-bao"),
            "{other}"
        );
        let none = redefined_note(&c, "nope", None).unwrap();
        assert!(none.contains("s-bao") && none.contains("remove"), "{none}");
        // a redefined name that IS the marked space needs no note
        assert_eq!(redefined_note(&c, "Bao", Some("s-bao")), None);
    }

    // --- derived store types, the rename, the rewire (ADR-017 §0) ---

    /// An agent space as a runtime with PLAIN store types left it:
    /// `bao/v1`, `copies` plain types per store xKey (the last one is
    /// the one the anchors carry), the four anchors, and one record in
    /// each store. Returns the type ids per xKey, in create order.
    fn plain_account(c: &Client, sp: &str, copies: usize) -> BTreeMap<&'static str, Vec<String>> {
        general_chat(c, sp).unwrap();
        c.ensure_bundle(sp, "bao/v1", "bao", "page", &[], false)
            .unwrap();
        let mut ids: BTreeMap<&'static str, Vec<String>> = BTreeMap::new();
        for spec in STORE_TYPES {
            for n in 0..copies {
                // a second create of one xKey is refused on one device;
                // the handle of the first is parked while the next is made
                for (i, old) in ids.entry(spec.xkey).or_default().iter().enumerate() {
                    c.rename_type_xkey(sp, old, &format!("parked_{i}_{n}"))
                        .unwrap();
                }
                let tid = c
                    .create_type(
                        sp,
                        &json!({"name": spec.name, "xKey": spec.xkey, "hidden": true}),
                    )
                    .unwrap()["typeId"]
                    .as_str()
                    .unwrap()
                    .to_string();
                // a plain account is older than the LLM config records
                for draft in (spec.datasets)() {
                    if draft["key"] == LLM_CONFIGS_KEY {
                        continue;
                    }
                    c.add_part(sp, &tid, &json!({"key": draft["key"], "datasets": [draft]}))
                        .unwrap();
                }
                let known = ids.get_mut(spec.xkey).unwrap();
                for old in known.iter() {
                    c.rename_type_xkey(sp, old, spec.xkey).unwrap();
                }
                known.push(tid);
            }
        }
        let last = |xkey: &str| ids[xkey].last().unwrap().clone();
        for (seed, xkey, key, rec) in [
            (
                "bao/config/v1",
                "agent_config",
                CONFIG_KEY,
                json!({"key": "llm.tier.chat", "value": {"model": "m"}}),
            ),
            (
                "bao/secrets/v1",
                "agent_secrets",
                SECRETS_KEY,
                json!({"key": "llm.key.x", "secret": true, "value": "sk", "status": "set"}),
            ),
            (
                "bao/triggers/v1",
                "agent_trigger",
                TRIGGERS_KEY,
                json!({"kind": "chat", "enabled": true}),
            ),
            (
                "bao/runs/v1",
                "agent_trigger",
                RUNS_KEY,
                json!({"status": "ok"}),
            ),
        ] {
            let tid = last(xkey);
            let anchor = c.bundle_child(sp, "bao/v1", seed, &tid, &[]).unwrap()["objectId"]
                .as_str()
                .unwrap()
                .to_string();
            let coll = dataset_collection(c, sp, &tid, key).unwrap().unwrap();
            let id = match key {
                CONFIG_KEY => "llm.tier.chat",
                SECRETS_KEY => "llm.key.x",
                TRIGGERS_KEY => CHAT_WATCH_ID,
                _ => "run_1",
            };
            c.upsert_record(sp, &anchor, &coll, id, &rec).unwrap();
        }
        ids
    }

    fn fake_client() -> Client {
        Client::with_transport(Box::new(crate::testutil::FakeSpace::new()))
    }

    /// The newest bao claim number in the fake's registry, 0 for none.
    fn fake_claims(c: &Client) -> i64 {
        c.list_devices().unwrap()["devices"][0]["activeClaims"]["bao"]["seq"]
            .as_i64()
            .unwrap_or(0)
    }

    fn types_by_xkey(c: &Client, sp: &str, xkey: &str) -> Vec<String> {
        c.list_types(sp)
            .unwrap()
            .into_iter()
            .filter(|t| t["xKey"] == xkey)
            .filter_map(|t| t["id"].as_str().map(str::to_string))
            .collect()
    }

    #[test]
    fn store_types_are_derived_type_bundles_on_a_new_space() {
        let c = fake_client();
        let stores = provision_agent_stores(&c, "sp").unwrap();
        for spec in STORE_TYPES {
            let row = c.get_bundle("sp", spec.bundle).unwrap();
            assert_eq!(row["bundle"]["derived"], json!(true), "{}", spec.bundle);
            let root = row["bundle"]["rootId"].as_str().unwrap().to_string();
            // one type per xKey, hidden, and it IS the bundle root
            assert_eq!(types_by_xkey(&c, "sp", spec.xkey), vec![root]);
        }
        // every anchor carries its store type; triggers and runs share one
        let cfg_t = object_type(&c, "sp", &stores.config).unwrap();
        assert_eq!(stores.config_ds, format!("{cfg_t}_agent_config"));
        assert_eq!(
            object_type(&c, "sp", &stores.triggers).unwrap(),
            object_type(&c, "sp", &stores.runs).unwrap()
        );
        // nothing was seeded: provisioning writes no record
        for (obj, ds) in [
            (&stores.config, &stores.config_ds),
            (&stores.secrets, &stores.secrets_ds),
            (&stores.triggers, &stores.triggers_ds),
        ] {
            assert!(c.query("sp", obj, ds, &json!({})).unwrap().is_empty());
        }
        // a second start adopts: the same ids, no new type
        let again = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!(again.config, stores.config);
        assert_eq!(again.secrets_ds, stores.secrets_ds);
        assert_eq!(types_by_xkey(&c, "sp", "agent_trigger").len(), 1);
    }

    #[test]
    fn the_oauth_rows_go_through_the_secrets_object() {
        use crate::oauth::OauthStore;
        let client = Arc::new(fake_client());
        let stores = provision_agent_stores(&client, "sp").unwrap();
        let store = ServeSecretStore {
            client,
            space: "sp".into(),
            obj: stores.secrets.clone(),
            dataset: stores.secrets_ds.clone(),
        };
        let key = |sub: &str| format!("connector.oauth.p{sub}");
        let value = |k: String, v: Option<&str>| Change::Value(k, v.map(Token::new));
        let meta = |k: String, v: Option<Value>| Change::Meta(k, v);
        for change in [
            value(key(".refresh"), Some("t")),
            // one record can hold the seeded client and the account's
            value(key(".client_id"), Some("seeded")),
            meta(key(".client_id"), Some(json!("own"))),
            meta(key(".account"), Some(json!("u@x"))),
            value("connector.key.linear".into(), Some("k")),
        ] {
            store.write(&change).unwrap();
        }
        let rows = OauthStore::read(&store, "connector.oauth.p").unwrap();
        assert_eq!(rows.values.len(), 2);
        assert_eq!(rows.values[&key(".refresh")].expose(), "t");
        assert_eq!(rows.values[&key(".client_id")].expose(), "seeded");
        assert_eq!(rows.meta_str(&key(".client_id")), Some("own"));
        // a deleted row reads as no row
        store.write(&value(key(".refresh"), None)).unwrap();
        store.write(&meta(key(".account"), None)).unwrap();
        let rows = OauthStore::read(&store, "connector.oauth.p").unwrap();
        assert_eq!(rows.values.len(), 1);
        assert_eq!(rows.meta.len(), 1);
    }

    #[test]
    fn config_and_secrets_refuse_no_field_and_never_delete() {
        // deleteBy none on config and secrets; triggers and runs keep
        // deleteBy anyone; no declared field is write-once
        for spec in STORE_TYPES {
            for draft in (spec.datasets)() {
                let want = match draft["key"].as_str().unwrap() {
                    CONFIG_KEY | LLM_CONFIGS_KEY | SECRETS_KEY => "none",
                    _ => "anyone",
                };
                assert_eq!(draft["deleteBy"], json!(want), "{draft}");
                for f in draft["fields"].as_array().unwrap() {
                    assert_eq!(f["mutableBy"], json!("any"), "{f}");
                }
            }
            let body = spec.install_body();
            assert_eq!(body["derived"], json!(true));
            assert_eq!(body["hidden"], json!(true));
            assert_eq!(body["xKey"], json!(spec.xkey));
            assert!(body.get("rootType").is_none());
        }
    }

    #[test]
    fn a_plain_account_is_renamed_rewired_and_copied() {
        let c = fake_client();
        let old = plain_account(&c, "sp", 1);
        let stores = provision_agent_stores(&c, "sp").unwrap();
        for spec in STORE_TYPES {
            // the store type holds the xKey alone; the old type is retired
            let root = c.get_bundle("sp", spec.bundle).unwrap()["bundle"]["rootId"]
                .as_str()
                .unwrap()
                .to_string();
            assert_eq!(types_by_xkey(&c, "sp", spec.xkey), vec![root]);
            let old_id = &old[spec.xkey][0];
            assert_eq!(
                types_by_xkey(&c, "sp", &spec.retired_xkey(old_id)),
                vec![old_id.clone()]
            );
        }
        // the records moved with their anchors
        let cfg = c
            .query("sp", &stores.config, &stores.config_ds, &json!({}))
            .unwrap();
        assert_eq!(cfg.len(), 1);
        assert_eq!(cfg[0]["id"], json!("llm.tier.chat"));
        assert_eq!(cfg[0]["value"], json!({"model": "m"}));
        // the fake's `_addSeq` meta did not ride the copy as a field
        let sec = c
            .query("sp", &stores.secrets, &stores.secrets_ds, &json!({}))
            .unwrap();
        assert_eq!(sec[0]["value"], json!("sk"));
        assert_eq!(
            find_chat_watch(&c, "sp", &stores.triggers, &stores.triggers_ds).unwrap(),
            Some(CHAT_WATCH_ID.to_string())
        );
        // the runs history is not copied
        assert!(c
            .query("sp", &stores.runs, &stores.runs_ds, &json!({}))
            .unwrap()
            .is_empty());
        // a write lands in the new collection; a later start keeps it
        // (the copy never overwrites a row the new collection holds)
        c.upsert_record(
            "sp",
            &stores.config,
            &stores.config_ds,
            "llm.tier.chat",
            &json!({"key": "llm.tier.chat", "value": {"model": "newer"}}),
        )
        .unwrap();
        let again = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!(again.config_ds, stores.config_ds);
        let cfg = c
            .query("sp", &stores.config, &stores.config_ds, &json!({}))
            .unwrap();
        assert_eq!(cfg[0]["value"], json!({"model": "newer"}));
    }

    #[test]
    fn duplicate_plain_types_are_all_retired_and_the_carried_one_is_the_source() {
        // three types per xKey; the anchors carry the LAST one, which
        // holds the live rows (the first-listed type would be stale)
        let c = fake_client();
        let old = plain_account(&c, "sp", 3);
        for spec in STORE_TYPES {
            assert_eq!(types_by_xkey(&c, "sp", spec.xkey).len(), 3);
        }
        let stores = provision_agent_stores(&c, "sp").unwrap();
        for spec in STORE_TYPES {
            assert_eq!(types_by_xkey(&c, "sp", spec.xkey).len(), 1, "{}", spec.xkey);
            for old_id in &old[spec.xkey] {
                assert_eq!(types_by_xkey(&c, "sp", &spec.retired_xkey(old_id)).len(), 1);
            }
        }
        let cfg = c
            .query("sp", &stores.config, &stores.config_ds, &json!({}))
            .unwrap();
        assert_eq!(cfg.len(), 1);
    }

    #[test]
    fn the_triggers_and_runs_anchors_on_different_duplicates_both_rewire() {
        let c = fake_client();
        let old = plain_account(&c, "sp", 2);
        // move the runs anchor to the FIRST trigger type: the two
        // anchors now carry different duplicates of one xKey
        let first = old["agent_trigger"][0].clone();
        let runs = c
            .bundle_child("sp", "bao/v1", "bao/runs/v1", &first, &[])
            .unwrap()["objectId"]
            .as_str()
            .unwrap()
            .to_string();
        c.set_object_type("sp", &runs, &first).unwrap();
        let stores = provision_agent_stores(&c, "sp").unwrap();
        let trg_t = object_type(&c, "sp", &stores.triggers).unwrap();
        assert_eq!(object_type(&c, "sp", &stores.runs).unwrap(), trg_t);
        // the triggers copy came from the type the triggers anchor carried
        assert_eq!(
            find_chat_watch(&c, "sp", &stores.triggers, &stores.triggers_ds).unwrap(),
            Some(CHAT_WATCH_ID.to_string())
        );
        // a run summary writes through the rewired runs anchor
        c.upsert_record(
            "sp",
            &stores.runs,
            &stores.runs_ds,
            "run_2",
            &json!({"status": "ok"}),
        )
        .unwrap();
    }

    #[test]
    fn a_stop_between_the_set_type_and_the_copy_is_completed_by_the_next_start() {
        let c = fake_client();
        let old = plain_account(&c, "sp", 1);
        let old_cfg = old["agent_config"][0].clone();
        // the state a stop leaves: the store type installed, the anchor
        // already on it, the pending row written, nothing copied
        let cfg_t = ensure_store_type(&c, "sp", &CONFIG_TYPE).unwrap();
        let anchor = c
            .bundle_child("sp", "bao/v1", "bao/config/v1", &cfg_t, &[])
            .unwrap()["objectId"]
            .as_str()
            .unwrap()
            .to_string();
        let coll = Client::local_coll("sp", REWIRE_COLL);
        c.local_ensure(&coll, &[]).unwrap();
        c.local_upsert(
            &coll,
            &[json!({"id": anchor, "from": old_cfg, "key": CONFIG_KEY})],
        )
        .unwrap();
        c.set_object_type("sp", &anchor, &cfg_t).unwrap();
        let stores = provision_agent_stores(&c, "sp").unwrap();
        let cfg = c
            .query("sp", &stores.config, &stores.config_ds, &json!({}))
            .unwrap();
        assert_eq!(cfg.len(), 1, "the pending copy ran");
        // and the pending row is gone
        assert!(c.local_get(&coll, &anchor).is_err());
    }

    #[test]
    fn a_plain_type_minted_after_the_install_is_retired_on_the_next_start() {
        let c = fake_client();
        let stores = provision_agent_stores(&c, "sp").unwrap();
        let root = types_by_xkey(&c, "sp", "agent_config").remove(0);
        // a device on an older runtime mints a plain type: park the
        // store type's handle, create, put the handle back
        c.rename_type_xkey("sp", &root, "parked").unwrap();
        let late = c
            .create_type(
                "sp",
                &json!({"name": "Agent Config", "xKey": "agent_config", "hidden": true}),
            )
            .unwrap()["typeId"]
            .as_str()
            .unwrap()
            .to_string();
        c.rename_type_xkey("sp", &root, "agent_config").unwrap();
        assert_eq!(types_by_xkey(&c, "sp", "agent_config").len(), 2);
        let again = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!(again.config_ds, stores.config_ds);
        assert_eq!(types_by_xkey(&c, "sp", "agent_config"), vec![root]);
        assert_eq!(
            types_by_xkey(&c, "sp", &CONFIG_TYPE.retired_xkey(&late)),
            vec![late]
        );
    }

    #[test]
    fn declared_grants_fail_closed_on_a_list_this_runtime_cannot_read() {
        let about = json!({"label": "X", "hosts": ["api.x.test"]});
        // no `grants`: the ref keeps its one token (ADR-036 §1)
        assert!(declared_grants("connector.oauth.x", &about, &Value::Null).is_none());
        let read = json!([{"name": "read", "scopes": ["s"],
                           "admit": [{"methods": ["GET"], "host": "api.x.test"}]}]);
        let got = declared_grants("connector.oauth.x", &about, &read).unwrap();
        assert_eq!(got[0].name, "read");
        // a rule field from a newer deploy: no grant, so no request is admitted
        let newer = json!([{"name": "read", "scopes": ["s"],
                            "admit": [{"methods": ["GET"], "query": "q"}]}]);
        assert_eq!(
            declared_grants("connector.oauth.x", &about, &newer),
            Some(vec![])
        );
    }

    #[test]
    fn copy_value_drops_meta_and_undeclared_fields_and_converts_nothing() {
        let rec = json!({"id": "k", "_ver": {"id": "v"}, "_addSeq": 3,
                         "key": "k", "at": {"$date": "2026-01-01T00:00:00Z"},
                         "n": 1.8e9, "extra": true});
        assert_eq!(
            copy_value(&rec, None),
            json!({"key": "k", "at": {"$date": "2026-01-01T00:00:00Z"}, "n": 1.8e9, "extra": true})
        );
        let declared = vec!["key".to_string(), "at".to_string()];
        assert_eq!(
            copy_value(&rec, Some(&declared)),
            json!({"key": "k", "at": {"$date": "2026-01-01T00:00:00Z"}})
        );
    }

    #[test]
    fn a_run_resolves_the_config_store_and_installs_nothing() {
        let c = fake_client();
        // no bao/v1: not an agent space
        assert_eq!(resolve_config_store(&c, "sp").unwrap(), None);
        // a plain account no current serve has started on: the run
        // reads the collection of the type the anchor carries
        let old = plain_account(&c, "sp", 1);
        let (anchor, ds, llm_ds) = resolve_config_store(&c, "sp").unwrap().unwrap();
        assert_eq!(llm_ds, None);
        assert_eq!(ds, format!("{}_agent_config", old["agent_config"][0]));
        assert_eq!(c.query("sp", &anchor, &ds, &json!({})).unwrap().len(), 1);
        assert!(
            c.get_bundle("sp", CONFIG_TYPE.bundle).is_err(),
            "nothing installed"
        );
        assert_eq!(types_by_xkey(&c, "sp", "agent_config"), old["agent_config"]);
        // after a serve start it reads the store type's collection
        let stores = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!(
            resolve_config_store(&c, "sp").unwrap(),
            Some((
                stores.config.clone(),
                stores.config_ds.clone(),
                stores.llm_ds.clone()
            ))
        );
    }

    // --- LLM configs (ADR-040) ---

    fn llm_store(c: &Arc<Client>, stores: &AgentStores) -> ServeConfigStore {
        ServeConfigStore::new(
            c.clone(),
            "sp",
            &stores.config,
            &stores.config_ds,
            stores.llm_ds.as_deref(),
        )
    }

    #[test]
    fn the_parts_of_the_config_type_stay_as_installed() {
        // the server derives ids from these bytes (ADR-040 §2): a change
        // of an existing part splits it between devices
        let parts = CONFIG_TYPE.install_body()["parts"].clone();
        assert_eq!(
            parts[0],
            json!({"key": "agent_config", "datasets": [{
                "key": "agent_config", "displayName": "Agent Config",
                "idRule": "user", "deleteBy": "none", "skipHistory": true, "dynamic": true,
                "fields": [{"key": "key", "kind": "string", "mutableBy": "any"}]}]})
        );
        assert_eq!(
            parts[1],
            json!({"key": "llm_configs", "datasets": [{
            "key": "llm_configs", "displayName": "LLM Configs",
            "idRule": "user", "deleteBy": "none", "skipHistory": true, "dynamic": true,
            "fields": [
                {"key": "name", "kind": "string", "mutableBy": "any"},
                {"key": "kind", "kind": "string", "mutableBy": "any"},
                {"key": "owner", "kind": "string", "mutableBy": "any"},
                {"key": "group", "kind": "string", "mutableBy": "any"},
                {"key": "provider", "kind": "string", "mutableBy": "any"},
                {"key": "model", "kind": "string", "mutableBy": "any"},
                {"key": "base_url", "kind": "string", "mutableBy": "any"},
                {"key": "api_key_ref", "kind": "string", "mutableBy": "any"},
                {"key": "backend", "kind": "string", "mutableBy": "any"},
                {"key": "profile", "kind": "string", "mutableBy": "any"},
                {"key": "traits", "kind": "object", "mutableBy": "any"},
                {"key": "options", "kind": "object", "mutableBy": "any"},
                {"key": "stream", "kind": "boolean", "mutableBy": "any"},
                {"key": "pairs", "kind": "object", "mutableBy": "any"},
                {"key": "listed", "kind": "boolean", "mutableBy": "any"},
                {"key": "pos", "kind": "number", "mutableBy": "any"},
                {"key": "note", "kind": "string", "mutableBy": "any"},
                {"key": "archived", "kind": "boolean", "mutableBy": "any"},
                {"key": "catalogVersion", "kind": "number", "mutableBy": "any"},
                {"key": "updatedAt", "kind": "datetime", "mutableBy": "any"}
            ]}]})
        );
        assert_eq!(parts.as_array().unwrap().len(), 2);
    }

    #[test]
    fn an_installed_config_type_gains_the_llm_configs_and_keeps_its_rows() {
        let c = Arc::new(fake_client());
        space_without_llm_configs(&c);
        let (anchor, ds, llm_ds) = resolve_config_store(&c, "sp").unwrap().unwrap();
        assert_eq!(llm_ds, None);
        let row = json!({"provider": "anthropic", "model": "claude-sonnet-5",
                         "base_url": "https://api.anthropic.com",
                         "api_key_ref": "llm.key.anthropic"});
        upsert_config_row(&c, "sp", &anchor, &ds, "llm.tier.codegen", &row).unwrap();

        let stores = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!((&stores.config, &stores.config_ds), (&anchor, &ds));
        let store = llm_store(&c, &stores);
        use crate::broker::ConfigStore as _;
        assert_eq!(store.read("llm.tier.codegen").unwrap(), Some(row.clone()));

        store.write_catalog().unwrap();
        let stored = store.llm_records().unwrap();
        assert_eq!(stored.len(), crate::config::llm_catalog().len());
        assert!(stored.iter().all(|r| r["kind"] == "system"));
        // the row gets its pointer and keeps its copy
        store.link_roles(&BTreeSet::new()).unwrap();
        let mut linked = row;
        linked["config"] = json!("claude.sonnet-5");
        assert_eq!(store.read("llm.tier.codegen").unwrap(), Some(linked));
    }

    /// A space an older runtime set up: the config type has its one part.
    fn space_without_llm_configs(c: &Client) {
        let mut body = CONFIG_TYPE.install_body();
        body["parts"].as_array_mut().unwrap().truncate(1);
        c.ensure_bundle_body("sp", &body).unwrap();
        ensure_harness_bundle(c, "sp").unwrap();
    }

    #[test]
    fn a_server_that_adds_no_part_leaves_the_built_in_configs() {
        use crate::broker::ConfigStore as _;
        let fake = crate::testutil::FakeSpace::new();
        fake.adopt_as_is();
        let c = Arc::new(Client::with_transport(Box::new(fake)));
        space_without_llm_configs(&c);
        // every store is there, this one dataset is not
        let stores = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!(stores.llm_ds, None);
        let store = llm_store(&c, &stores);
        let configs = store.llm_configs().unwrap();
        assert_eq!(configs.len(), crate::config::llm_catalog().len());
        let fields = json!({"model": "m"});
        let err = store
            .llm_set("mine", fields.as_object().unwrap())
            .unwrap_err();
        assert!(err.contains("cannot be saved"), "{err}");
        // the rows work as before
        store
            .set("llm.tier.codegen", &json!({"model": "m"}))
            .unwrap();
        assert!(store.read("llm.tier.codegen").unwrap().is_some());
    }

    #[test]
    fn only_the_active_device_in_sync_writes_the_catalog_and_the_links() {
        use crate::broker::ConfigStore as _;
        let row = json!({"provider": "anthropic", "model": "claude-sonnet-5",
                         "base_url": "https://api.anthropic.com",
                         "api_key_ref": "llm.key.anthropic"});
        let set_up = |state: &str, devices: usize| {
            let fake = crate::testutil::FakeSpace::new();
            fake.set_sync_state(state);
            (1..devices).for_each(|_| fake.add_other_device());
            let c = Arc::new(Client::with_transport(Box::new(fake)));
            let stores = provision_agent_stores(&c, "sp").unwrap();
            let store = llm_store(&c, &stores);
            store.set("llm.tier.codegen", &row).unwrap();
            store
        };
        let none = BTreeSet::new();
        let count = |s: &ServeConfigStore| s.llm_records().unwrap().len();
        let config =
            |s: &ServeConfigStore| s.read("llm.tier.codegen").unwrap().unwrap()["config"].clone();

        for state in ["syncing", "offline", "no_such_state"] {
            let behind = set_up(state, 1);
            assert!(!tend_llm_configs(&behind, &none, true, true).unwrap());
            assert_eq!((count(&behind), config(&behind)), (0, Value::Null));
        }
        // no sync plan: the catalog on any account, the links with one device
        for (devices, linked) in [(1, json!("claude.sonnet-5")), (2, Value::Null)] {
            let store = set_up("plan_required", devices);
            assert!(tend_llm_configs(&store, &none, true, true).unwrap());
            assert_eq!(count(&store), crate::config::llm_catalog().len());
            assert_eq!(config(&store), linked, "{devices} devices");
        }

        let store = set_up("synced", 2);
        assert!(!tend_llm_configs(&store, &none, false, true).unwrap());
        assert_eq!((count(&store), config(&store)), (0, Value::Null));
        // the catalog first, the links once their time has come
        assert!(tend_llm_configs(&store, &none, true, false).unwrap());
        assert_eq!(count(&store), crate::config::llm_catalog().len());
        assert_eq!(config(&store), Value::Null);
        assert!(tend_llm_configs(&store, &none, true, true).unwrap());
        assert_eq!(config(&store), json!("claude.sonnet-5"));
    }

    #[test]
    fn a_user_config_is_saved_read_and_archived_and_a_role_protects_it() {
        let c = Arc::new(fake_client());
        let stores = provision_agent_stores(&c, "sp").unwrap();
        let store = llm_store(&c, &stores);
        use crate::broker::ConfigStore as _;
        let fields = |v: Value| v.as_object().unwrap().clone();
        store
            .llm_set("mine", &fields(json!({"name": "Mine", "model": "m"})))
            .unwrap();
        let mine = |s: &ServeConfigStore| {
            crate::llmconfig::find(&s.llm_configs().unwrap(), "mine").unwrap()
        };
        assert_eq!(mine(&store)["kind"], "user");
        // other fields stay; null unsets
        store
            .llm_set("mine", &fields(json!({"name": null, "model": "m2"})))
            .unwrap();
        assert_eq!(
            (&mine(&store)["model"], mine(&store).get("name")),
            (&json!("m2"), None)
        );
        store
            .set_many(&[("llm.tier.classify".into(), json!({"config": "mine"}))])
            .unwrap();
        let archive = fields(json!({"archived": true}));
        let err = store.llm_set("mine", &archive).unwrap_err();
        assert!(err.contains("llm.tier.classify"), "{err}");
        store.set("llm.tier.classify", &Value::Null).unwrap();
        store.llm_set("mine", &archive).unwrap();
        assert_eq!(mine(&store)["archived"], json!(true));
        // a built-in config is the runtime's, with a record or without
        assert!(store.llm_set("claude.sonnet-5", &archive).is_err());
        store.write_catalog().unwrap();
        assert!(store.llm_set("claude.sonnet-5", &archive).is_err());
    }

    #[test]
    fn only_a_device_that_holds_every_write_links() {
        let devices = |n: usize| json!({"devices": vec![json!({"id": "d"}); n]});
        for (state, n, want) in [
            ("synced", 2, true),
            ("plan_required", 1, true),
            ("plan_required", 2, false),
            ("syncing", 1, false),
            ("offline", 1, false),
        ] {
            let (c, _) = scripted(&[(200, devices(n))]);
            assert_eq!(holds_every_write(&c, state).unwrap(), want, "{state} {n}");
        }
    }

    // --- the bootstrap (ADR-006 §0) ---

    #[test]
    fn agent_trace_space_is_the_agent_space_and_creates_nothing() {
        let c = fake_client();
        let cfg = Config::default();
        let err = agent_trace_space(&c, &cfg).unwrap_err();
        assert!(format!("{err:#}").contains("anyrt bootstrap"), "{err:#}");
        assert!(c.list_spaces(None).unwrap().is_empty());
        let space = c.create_agent_space(AGENT_SPACE_NAME).unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string();
        assert_eq!(agent_trace_space(&c, &cfg).unwrap(), space);
    }

    #[test]
    fn bootstrap_creates_the_marked_space_and_seeds_it_once() {
        let c = fake_client();
        let cfg = Config::default();
        assert_eq!(resolve_agent_space(&c, None).unwrap(), None);
        let space = bootstrap_with(&c, &cfg).unwrap();
        assert_eq!(resolve_agent_space(&c, None).unwrap(), Some(space.clone()));
        let row = &c.list_spaces(None).unwrap()[0];
        assert_eq!(row["name"], json!(AGENT_SPACE_NAME));
        assert_eq!(row["anySpaceType"], json!(AGENT_SPACE_TYPE));
        // the soft config seeds and the chat responder are there
        let stores = provision_agent_stores(&c, &space).unwrap();
        let rows = c
            .query(&space, &stores.config, &stores.config_ds, &json!({}))
            .unwrap();
        assert_eq!(rows.len(), crate::config::config_defaults().len());
        assert_eq!(
            find_chat_watch(&c, &space, &stores.triggers, &stores.triggers_ds).unwrap(),
            Some(CHAT_WATCH_ID.to_string())
        );
        assert_eq!(
            fake_claims(&c),
            1,
            "the device that sets bao up holds the role"
        );
        // a second bootstrap creates nothing, claims nothing and says so
        let err = bootstrap_with(&c, &cfg).unwrap_err();
        assert!(format!("{err:#}").contains("already set up"), "{err:#}");
        assert_eq!(c.list_spaces(None).unwrap().len(), 1);
        assert_eq!(fake_claims(&c), 1);
    }

    #[test]
    fn the_first_boot_after_a_bootstrap_is_active() {
        let c = fake_client();
        bootstrap_with(&c, &Config::default()).unwrap();
        let e = crate::election::boot(&c, "0.1.0").unwrap();
        assert!(e.enabled && e.verdict.active);
    }

    #[test]
    fn a_bootstrap_whose_claim_fails_still_completes_and_the_boot_is_standby() {
        // no holder is a state the UI has a way out of; a space with no
        // responder record is not
        let fake = crate::testutil::FakeSpace::new();
        fake.fail_next_claim();
        let c = Client::with_transport(Box::new(fake));
        let space = bootstrap_with(&c, &Config::default()).unwrap();
        let stores = provision_agent_stores(&c, &space).unwrap();
        assert!(
            find_chat_watch(&c, &space, &stores.triggers, &stores.triggers_ds)
                .unwrap()
                .is_some()
        );
        assert_eq!(fake_claims(&c), 0);
        let e = crate::election::boot(&c, "0.1.0").unwrap();
        assert!(e.enabled && !e.verdict.active);
    }

    #[test]
    fn bootstrap_completes_a_space_that_holds_no_chat_responder() {
        // a bootstrap that stopped after the create: the space is
        // marked, nothing else is there
        let c = fake_client();
        let space = c.create_agent_space(AGENT_SPACE_NAME).unwrap()["id"]
            .as_str()
            .unwrap()
            .to_string();
        assert_eq!(bootstrap_with(&c, &Config::default()).unwrap(), space);
        let stores = provision_agent_stores(&c, &space).unwrap();
        assert!(
            find_chat_watch(&c, &space, &stores.triggers, &stores.triggers_ds)
                .unwrap()
                .is_some()
        );
    }

    #[test]
    fn bootstrap_writes_the_catalog_beside_the_soft_seeds() {
        // the sync state does not matter: this device sets the space up
        let fake = crate::testutil::FakeSpace::new();
        fake.set_sync_state("offline");
        let c = Arc::new(Client::with_transport(Box::new(fake)));
        let space = bootstrap_with(&c, &Config::default()).unwrap();
        let stores = provision_agent_stores(&c, &space).unwrap();
        let rows = c
            .query(
                &space,
                &stores.config,
                stores.llm_ds.as_ref().unwrap(),
                &json!({}),
            )
            .unwrap();
        assert_eq!(rows.len(), crate::config::llm_catalog().len());
    }

    #[test]
    fn bootstrap_on_an_account_with_the_derived_space_creates_nothing() {
        // the list shows the derived row without its mark for a
        // moment; the create is refused and names the space
        let fake = crate::testutil::FakeSpace::new();
        fake.seed_space(
            json!({"id": "derived-bao", "name": "bao", "status": "active",
                               "derived": true}),
        );
        fake.hold_derived_bao("derived-bao");
        let c = Client::with_transport(Box::new(fake));
        assert_eq!(
            bootstrap_with(&c, &Config::default()).unwrap(),
            "derived-bao"
        );
        assert_eq!(c.list_spaces(None).unwrap().len(), 1);
        // no seed was written: the space holds no bao/v1 bundle
        assert!(c.get_bundle("derived-bao", "bao/v1").is_err());
        // and the role stays where it is
        assert_eq!(fake_claims(&c), 0);
    }

    #[test]
    fn a_start_writes_hard_seeds_only_and_a_missing_key_reads_its_default() {
        let c = Arc::new(fake_client());
        let stores = provision_agent_stores(&c, "sp").unwrap();
        let mut hard = BTreeMap::new();
        hard.insert("search.provider.websearch".to_string(), json!("rig"));
        seed_config(&c, "sp", &stores.config, &stores.config_ds, &hard, false);
        let rows = c
            .query("sp", &stores.config, &stores.config_ds, &json!({}))
            .unwrap();
        assert_eq!(rows.len(), 1, "no soft seed on a start");
        let store = ServeConfigStore::new(
            c.clone(),
            "sp",
            &stores.config,
            &stores.config_ds,
            stores.llm_ds.as_deref(),
        );
        use crate::broker::ConfigStore as _;
        assert_eq!(
            store.read("search.provider.websearch").unwrap(),
            Some(json!("rig"))
        );
        // a key with no row reads the built-in default
        let defaults = crate::config::config_defaults();
        let (key, value) = defaults
            .iter()
            .find(|(k, _)| *k != "search.provider.websearch")
            .unwrap();
        assert_eq!(store.read(key).unwrap(), Some(value.clone()));
        assert_eq!(store.read("no.such.key").unwrap(), None);
        // an explicit unset (value null) stays an unset
        store.set(key, &Value::Null).unwrap();
        assert_eq!(store.read(key).unwrap(), Some(Value::Null));
    }

    #[test]
    fn the_supervisor_control_answers_state_before_any_loop_runs() {
        let sup = Supervisor {
            cfg: Config::default(),
            client: Arc::new(fake_client()),
            state: Mutex::new(AgentState::Checking),
            last_error: Mutex::new(None),
            running: Mutex::new(None),
        };
        sup.set_state(AgentState::NoSpace);
        let reply = supervisor_control(&sup, "GET", "/state", "").unwrap();
        assert_eq!(reply["state"], json!("no_space"));
        assert_eq!(reply["space"], Value::Null);
        // every other route needs the loop
        let err = supervisor_control(&sup, "GET", "/status", "").unwrap_err();
        assert!(err.to_string().contains("no_space"), "{err}");
    }

    #[test]
    fn the_state_hook_gets_each_change_once() {
        let seen = Arc::new(Mutex::new(Vec::new()));
        let sink = seen.clone();
        let cfg = Config {
            state_hook: Some(StateHook(Arc::new(move |s| sink.lock().unwrap().push(s)))),
            ..Default::default()
        };
        let sup = Supervisor {
            cfg,
            client: Arc::new(fake_client()),
            state: Mutex::new(AgentState::Checking),
            last_error: Mutex::new(None),
            running: Mutex::new(None),
        };
        sup.set_state(AgentState::Checking);
        sup.set_state(AgentState::Waiting);
        sup.set_state(AgentState::Waiting);
        sup.set_state(AgentState::Running);
        assert_eq!(
            *seen.lock().unwrap(),
            vec![AgentState::Waiting, AgentState::Running]
        );
    }

    #[test]
    fn provisioning_declares_parts_and_reads_collections_back() {
        // ADR-027 §1/§2 end to end over the in-memory server: the chat
        // is the catalog's derived root; every store is a part of its
        // hidden type; the collection is read back, never composed;
        // a second boot adopts everything
        let c = Client::with_transport(Box::new(crate::testutil::FakeSpace::new()));
        assert_eq!(general_chat(&c, "sp").unwrap(), "chat-sp");
        let stores = provision_agent_stores(&c, "sp").unwrap();
        for (ds, key) in [
            (&stores.config_ds, "_agent_config"),
            (&stores.secrets_ds, "_agent_secrets"),
            (&stores.triggers_ds, "_agent_triggers"),
            (&stores.runs_ds, "_agent_runs"),
        ] {
            assert!(ds.ends_with(key), "{ds}");
        }
        // triggers and runs share the trigger type's collection prefix
        assert_eq!(
            stores.triggers_ds.trim_end_matches("_agent_triggers"),
            stores.runs_ds.trim_end_matches("_agent_runs")
        );
        for t in c.list_types("sp").unwrap() {
            if t["xKey"].as_str().unwrap_or("").starts_with("agent_") {
                assert_eq!(t["hidden"], json!(true), "{t}");
            }
        }
        // a write by the resolved collection lands; by the bare key it
        // is refused (the server knows no such records dataset)
        c.upsert_record(
            "sp",
            &stores.config,
            &stores.config_ds,
            "k",
            &json!({"key": "k"}),
        )
        .unwrap();
        let err = c
            .upsert_record(
                "sp",
                &stores.config,
                "agent_config",
                "k",
                &json!({"key": "k"}),
            )
            .unwrap_err();
        assert_eq!(err.code, "dataset.unknown");
        let again = provision_agent_stores(&c, "sp").unwrap();
        assert_eq!(again.config, stores.config);
        assert_eq!(again.config_ds, stores.config_ds);
        assert_eq!(again.runs_ds, stores.runs_ds);
        // the chat's log child derives under the catalog bundle; it
        // carries its one type from the first change
        let child = c
            .bundle_child("sp", "system:general-chat/v1", "bao/log/v1", "page", &[])
            .unwrap();
        assert!(child["objectId"].as_str().is_some_and(|s| !s.is_empty()));
    }

    fn chat_setup_reply(installed: bool) -> (u16, Value) {
        (
            200,
            json!({"usecase": "general-chat", "bundles": [{
                "usecase": "general-chat", "id": "system:general-chat/v1",
                "bundle": {"id": "system:general-chat/v1", "rootId": "chat-root",
                           "roots": ["chat-root"], "derived": true},
                "installed": installed, "typeId": "chat-root",
                "miniapp": {"bundle": "system:general-chat/v1"}}]}),
        )
    }

    #[test]
    fn general_chat_is_the_catalog_setup_root() {
        // one call, adopt or install alike (ADR-027 §1)
        for installed in [true, false] {
            let (c, log) = scripted(&[chat_setup_reply(installed)]);
            assert_eq!(general_chat(&c, "sp").unwrap(), "chat-root");
            let calls = log.lock().unwrap();
            assert_eq!(calls.len(), 1);
            assert_eq!(
                (calls[0].0.as_str(), calls[0].1.as_str(), calls[0].2.clone()),
                (
                    "POST",
                    "/v1/catalog/general-chat/setup",
                    Some(json!({"spaceId": "sp"}))
                )
            );
        }
    }

    #[test]
    fn general_chat_retries_not_ready_then_lands() {
        // a winner's tree still syncing to this device: retried, never
        // installed around
        let (c, log) = scripted(&[
            (
                409,
                json!({"error": {"code": "bundle.not_ready", "message": "syncing"}}),
            ),
            chat_setup_reply(false),
        ]);
        assert_eq!(general_chat(&c, "sp").unwrap(), "chat-root");
        assert_eq!(log.lock().unwrap().len(), 2);
    }

    #[test]
    fn general_chat_rejects_a_non_derived_root() {
        // a created root under the catalog id is not a general chat:
        // stop, name the object, never fall back to it
        let (c, log) = scripted(&[(
            200,
            json!({"usecase": "general-chat", "bundles": [{
                "id": "system:general-chat/v1",
                "bundle": {"id": "system:general-chat/v1", "rootId": "old-root"},
                "installed": false}]}),
        )]);
        let err = general_chat(&c, "sp").unwrap_err().to_string();
        assert!(
            err.starts_with("derived general chat not found in space sp"),
            "{err}"
        );
        assert!(err.contains("old-root"), "{err}");
        assert_eq!(log.lock().unwrap().len(), 1);
    }

    #[test]
    fn chat_watch_seeds_once_and_leaves_an_existing_record_alone() {
        // fresh space: one read, one write of the bare id
        let (c, log) = scripted(&[(200, json!({"records": []})), (200, json!({}))]);
        let (id, seeded) =
            seed_chat_watch(&c, "sp", "anchor", "t_agent_triggers", "chat-1", "peer-A").unwrap();
        assert_eq!(id, "chat-watch");
        let t = seeded.expect("this boot created it");
        assert_eq!((t.kind.as_str(), t.owner.as_str()), ("event", "peer-A"));
        assert_eq!(t.spec["objectId"], json!("chat-1"));
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 2);
        assert_eq!(calls[1].1, "/v1/spaces/sp/modify");
        assert_eq!(
            calls[1].2.as_ref().unwrap()["records"][0]["id"],
            json!("chat-watch")
        );
        drop(calls);

        // an existing (even generation-suffixed) record is user state:
        // owner/enabled untouched, no write
        let (c, log) = scripted(&[(
            200,
            json!({"records": [{"id": "rollup"}, {"id": "chat-watch-g2", "owner": "peer-B",
                                "enabled": false}]}),
        )]);
        let (id, seeded) =
            seed_chat_watch(&c, "sp", "anchor", "t_agent_triggers", "chat-1", "peer-A").unwrap();
        assert_eq!(id, "chat-watch-g2");
        assert!(seeded.is_none());
        assert_eq!(log.lock().unwrap().len(), 1);
    }

    #[test]
    fn chat_watch_reseeds_under_a_generation_when_tombstoned() {
        let (c, log) = scripted(&[
            (200, json!({"records": []})),
            (
                200,
                json!({"rejections": [{"recordId": "chat-watch",
                                          "reason": "upsert.record_deleted"}]}),
            ),
            (200, json!({})),
        ]);
        let (id, seeded) =
            seed_chat_watch(&c, "sp", "anchor", "t_agent_triggers", "chat-1", "").unwrap();
        assert_eq!(id, "chat-watch-g2");
        assert_eq!(seeded.unwrap().owner, ""); // standby boot: unassigned
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 3);
        assert_eq!(
            calls[2].2.as_ref().unwrap()["records"][0]["id"],
            json!("chat-watch-g2")
        );
    }

    #[test]
    fn general_chat_requires_the_catalog_route() {
        // no-backcompat: a server without the catalog is unsupported —
        // error, never a registry or SpaceInfo-field fallback
        let (c, log) = scripted(&[(
            404,
            json!({"error": {"code": "request.not_found", "message": "Not Found"}}),
        )]);
        assert!(general_chat(&c, "sp").is_err());
        assert_eq!(log.lock().unwrap().len(), 1);
    }

    #[test]
    fn probe_member_when_space_active_in_list() {
        // membership is a LOCAL space-list read — never a single-space
        // GET (which remote-loads never-tracked ids server-side)
        let (c, log) = scripted(&[spaces_reply(json!([{"id": "repo", "status": "active"}]))]);
        let m = probe_or_join_overlay(&c, "agent", &overlay("repo", None)).unwrap();
        assert_eq!(m, OverlayMembership::Member);
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 1);
        assert_eq!(calls[0].1, "/v1/spaces");
    }

    #[test]
    fn probe_pending_when_tracked_but_loading() {
        // a prior join / guest load in progress: tracked, not active —
        // nothing to send, just wait
        let (c, log) = scripted(&[spaces_reply(json!([{"id": "repo", "status": "loading"}]))]);
        let m = probe_or_join_overlay(&c, "agent", &overlay("repo", Some("tok"))).unwrap();
        assert_eq!(m, OverlayMembership::Pending);
        assert_eq!(log.lock().unwrap().len(), 1); // no join call
    }

    #[test]
    fn probe_joins_and_proceeds_pending() {
        // untracked → join 202 → PENDING, no polling (ADR-009 §8)
        let (c, log) = scripted(&[
            spaces_reply(json!([])),
            (202, json!({"id": "repo", "status": "joining"})),
        ]);
        let m = probe_or_join_overlay(&c, "agent", &overlay("repo", Some("tok"))).unwrap();
        assert_eq!(m, OverlayMembership::Pending);
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 2); // list + join — nothing else
        assert_eq!(calls[1].1, "/v1/spaces/join");
        assert_eq!(calls[1].2.as_ref().unwrap()["inviteToken"], json!("tok"));
    }

    #[test]
    fn probe_tolerates_already_tracked_409() {
        // guest-token join racing the list read: 409 space.already_member
        // — pending, not a boot failure (ADR-009 §8)
        let (c, _) = scripted(&[
            spaces_reply(json!([])),
            (
                409,
                json!({"error": {"code": "space.already_member",
                                 "message": "already tracks the space"}}),
            ),
        ]);
        let m = probe_or_join_overlay(&c, "agent", &overlay("repo", Some("guestTok"))).unwrap();
        assert_eq!(m, OverlayMembership::Pending);
    }

    #[test]
    fn probe_without_invite_names_the_fix() {
        let (c, _) = scripted(&[spaces_reply(json!([]))]);
        let err = probe_or_join_overlay(&c, "agent", &overlay("repo", None)).unwrap_err();
        assert!(err.to_string().contains("no invite"), "{err}");
        assert!(err.to_string().contains("[overlays]"), "{err}");
    }

    // --- the wait set (ADR-009 §8): ensure_ready minus RunCtx plumbing
    // (a real Cage needs wasm) — the probes are closures here, the
    // space-list read and the resolver in serve.

    fn overlay_wait() -> WaitSet {
        WaitSet::overlays([("agent".to_string(), "repo".to_string())].into())
    }

    fn missed(space: &str, spec: &str) -> Vec<(String, String)> {
        vec![(space.to_string(), spec.to_string())]
    }

    #[test]
    fn readiness_reports_pending_overlay_status() {
        let mut w = overlay_wait();
        let err = w
            .settle(|_| false, |_, _| true, Instant::now())
            .expect_err("must be pending");
        assert!(err.to_string().contains("overlay `agent`"), "{err}");
        assert!(err.to_string().contains("still joining/syncing"), "{err}");
    }

    #[test]
    fn readiness_clears_once_spaces_are_visible() {
        let mut w = overlay_wait();
        w.settle(|sid| sid == "repo", |_, _| true, Instant::now())
            .unwrap();
        assert!(w.is_empty());
    }

    #[test]
    fn a_missed_program_holds_the_loop_until_it_resolves() {
        // BOB-133: the space is active but `llm@v1` hasn't landed —
        // the run's miss is a wait, cleared the moment it resolves
        let mut w = WaitSet::default();
        let t0 = Instant::now();
        assert_eq!(w.wait_for_programs(&missed("repo", "llm@v1"), t0), 1);
        assert_eq!(w.wait_for_programs(&missed("repo", "llm@v1"), t0), 0); // dedup
        let err = w.settle(|_| true, |_, _| false, t0).expect_err("must wait");
        assert!(err.to_string().contains("program `llm@v1`"), "{err}");
        assert!(err.to_string().contains("hasn't synced"), "{err}");
        w.settle(
            |_| true,
            |space, spec| space == "repo" && spec == "llm@v1",
            t0,
        )
        .unwrap();
        assert!(w.is_empty());
    }

    #[test]
    fn a_program_wait_gives_up_after_patience() {
        // a phantom `use()` must not wedge serve: the wait is bounded,
        // and the next run fails on it like any error
        let mut w = WaitSet::default();
        let t0 = Instant::now();
        w.wait_for_programs(&missed("repo", "ghost@v9"), t0);
        let just_before = t0 + PROGRAM_MISS_PATIENCE - Duration::from_secs(1);
        assert!(w.settle(|_| true, |_, _| false, just_before).is_err());
        w.settle(|_| true, |_, _| false, t0 + PROGRAM_MISS_PATIENCE)
            .unwrap();
        assert!(w.is_empty());
    }

    #[test]
    fn readiness_status_lists_overlays_and_programs() {
        let mut w = overlay_wait();
        w.wait_for_programs(&missed("other", "x@v1"), Instant::now());
        let err = w
            .settle(|_| false, |_, _| false, Instant::now())
            .expect_err("both pending");
        let text = err.to_string();
        assert!(text.contains("overlay `agent`"), "{text}");
        assert!(text.contains("program `x@v1`"), "{text}");
    }

    fn msg(id: &str, text: &str, agent: bool) -> Value {
        // server stamps are instants (ADR-019); the backlog cut reads
        // authorship, never the stamp, so an older peer's bare seconds
        // (see `msg_legacy`) must walk the same
        let mut m = json!({"id": id, "text": text,
            "createdAt": {"$date": "2026-08-25T16:00:00.000Z"}});
        if agent {
            m["agent"] = json!({"name": "bao", "done": true});
        }
        m
    }

    #[test]
    fn records_in_takes_added_only_a_reaction_or_edit_is_not_input() {
        // a reaction toggle / text edit on an old message arrives as an
        // `updated` entry; it must never reach the watcher as a message
        // (it would Start a run for a message the agent already
        // answered — the seen-set only knows the unanswered backlog)
        let data = json!([{
            "versionId": "v9",
            "added": [{"id": "u7", "doc": {"text": "new question"},
                "ops": [{"type": "$set", "path": ["text"], "payload": "new question"}]}],
            "updated": [{"id": "u1", "doc": {"text": "old question",
                "reactions": {"👍": {"acct": {"$date": "2026-09-10T10:00:00.000Z"}}}}}]
        }]);
        let recs = records_in(&data);
        let ids: Vec<&str> = recs.iter().map(|r| r["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["u7"]);
        assert_eq!(recs[0]["text"], "new question");
    }

    #[test]
    fn records_in_skips_an_added_without_ops_the_row_promoted_past_the_limit() {
        // BOB-204: a visible row is deleted and the server slides the row
        // past the limit into view — the frame the server sent on staging
        // (limit 2, delete the newest): the promoted `added` ships the
        // stored doc and no ops, the deletion rides as `removed`. A
        // 6-day-old answered message entered a live run this way.
        let data = json!([{
            "versionId": "",
            "added": [{"id": "fWsk9MrCjT", "doc": {"id": "fWsk9MrCjT",
                "text": "another 15 book recommendations in Alpha",
                "createdAt": {"$date": "2026-10-14T08:56:53.000Z"}}}],
            "removed": [{"id": "b9570", "reason": "deleted"}]
        }]);
        assert!(records_in(&data).is_empty());
        // empty ops is the same signal; a written record in the same
        // frame still comes through
        let data = json!([{
            "versionId": "!!7}",
            "added": [
                {"id": "old", "doc": {"text": "promoted"}, "ops": []},
                {"id": "new", "doc": {"text": "typed just now"},
                 "ops": [{"type": "$set", "path": ["createdAt"],
                          "payload": {"$date": "2026-10-20T10:38:10.000Z"}}]}
            ]
        }]);
        let ids: Vec<String> = records_in(&data)
            .iter()
            .map(|r| r["id"].as_str().unwrap().to_string())
            .collect();
        assert_eq!(ids, ["new"]);
    }

    #[test]
    fn snapshot_backlog_stops_at_the_agents_last_reply() {
        // newest-first window: two unanswered user messages, then the
        // agent's reply, then answered history — backlog is the two,
        // oldest first
        let data = json!({"records": [
            msg("u3", "third", false),
            msg("u2", "second", false),
            msg("a1", "reply", true),
            msg("u1", "answered", false),
        ]});
        let backlog = snapshot_backlog(&data);
        let ids: Vec<&str> = backlog.iter().map(|r| r["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["u2", "u3"]);
    }

    #[test]
    fn snapshot_backlog_ignores_names() {
        // ADR-009 §8: a reminder signed with an earlier name still ends
        // the backlog; a job's result waits for its answer
        let data = json!({"records": [
            {"id": "n1", "text": "job done", "agent": {"name": "Nova", "done": true, "react": true}},
            {"id": "r1", "text": "⏰", "agent": {"name": "Momo", "done": true}},
            {"id": "u1", "text": "old"},
        ]});
        let backlog = snapshot_backlog(&data);
        let ids: Vec<&str> = backlog.iter().map(|r| r["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["n1"]);
    }

    #[test]
    fn snapshot_backlog_empty_when_reply_is_newest() {
        let data = json!({"records": [
            msg("a1", "reply", true),
            msg("u1", "answered", false),
        ]});
        assert!(snapshot_backlog(&data).is_empty());
    }

    #[test]
    fn snapshot_backlog_keeps_control_records_and_scans_past_progress_bubbles() {
        // a Stop pressed during a feed gap arrives text-less in the
        // snapshot; a done:false progress bubble posted by the live
        // run must not cut the scan before it (review)
        let brk = json!({"id": "b1", "text": "",
            "control": {"kind": "break", "hard": true},
            "createdAt": {"$date": "2026-08-25T16:00:01.000Z"}});
        let mut progress = msg("a2", "working on it…", true);
        progress["agent"]["done"] = json!(false);
        let data = json!({"records": [
            progress,
            brk,
            msg("u2", "do the thing", false),
            msg("a1", "reply", true),
        ]});
        let out = snapshot_backlog(&data);
        assert_eq!(out.len(), 2);
        assert_eq!(out[0]["id"], "u2"); // oldest first
        assert_eq!(out[1]["id"], "b1");
        assert!(crate::triggers::is_control(&out[1]));
    }

    #[test]
    fn snapshot_backlog_takes_whole_window_without_a_reply() {
        // fresh chat / reply scrolled out of the window: everything
        // visible is unanswered
        let data = json!({"records": [msg("u2", "b", false), msg("u1", "a", false)]});
        let backlog = snapshot_backlog(&data);
        let ids: Vec<&str> = backlog.iter().map(|r| r["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["u1", "u2"]);
    }

    #[test]
    fn snapshot_backlog_skips_contentless_but_keeps_attachment_only() {
        // null docs and empty messages can't start a run; a message
        // that is ONLY an attachment (no caption) is real input
        let mut with_atts = msg("u3", "", false);
        with_atts["attachments"] = json!({"a0": {"type": "link", "link": "any://o/sp1/obj1"}});
        let data = json!({"records": [
            msg("u2", "real", false),
            with_atts,
            null,
            msg("u1", "", false),
        ]});
        let backlog = snapshot_backlog(&data);
        let ids: Vec<&str> = backlog.iter().map(|r| r["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["u3", "u2"]);
    }

    #[test]
    fn preview_respects_char_boundaries() {
        let s = "é".repeat(80); // 2 bytes per char — byte-60 is mid-codepoint
        assert_eq!(preview(&s).chars().count(), 60);
    }

    #[test]
    fn alias_map_defaults_agent_to_working_space() {
        let m = alias_map(&BTreeMap::new(), "ws1");
        assert_eq!(m.get("agent").map(String::as_str), Some("ws1"));
    }

    #[test]
    fn alias_map_keeps_configured_overlays_verbatim() {
        let mut overlays = BTreeMap::new();
        overlays.insert(
            "agent".to_string(),
            crate::config::Overlay {
                space: "codeSpace".to_string(),
                invite: None,
            },
        );
        overlays.insert(
            "std".to_string(),
            crate::config::Overlay {
                space: "stdSpace".to_string(),
                invite: Some("tok".to_string()),
            },
        );
        let m = alias_map(&overlays, "ws1");
        assert_eq!(m.get("agent").map(String::as_str), Some("codeSpace"));
        assert_eq!(m.get("std").map(String::as_str), Some("stdSpace"));
        assert_eq!(m.len(), 2);
    }

    #[test]
    fn bootstrap_config_seeds_defaults_only_where_no_row() {
        // ADR-006 §3: soft seeds persist-if-missing; a stored row is
        // left alone (the json default never rewrites a space)
        let defaults = crate::config::config_defaults();
        let n = defaults.len();
        let stored_ws = json!({"provider": "gemini", "model": "custom-model"});
        let mut replies = vec![(
            200,
            json!({"records": [{"id": "search.provider.websearch",
                                "key": "search.provider.websearch",
                                "value": stored_ws}]}),
        )];
        for _ in 0..n - 1 {
            replies.push((200, json!({})));
        }
        let (c, log) = scripted(&replies);
        seed_config(
            &c,
            "s1",
            "cfgobj",
            "t1_agent_config",
            &BTreeMap::new(),
            true,
        );
        let calls = log.lock().unwrap();
        // one query + one upsert per missing default (the stored key skipped)
        assert_eq!(calls.len(), n);
        let written: Vec<&str> = calls[1..]
            .iter()
            .map(|c| c.2.as_ref().unwrap()["records"][0]["id"].as_str().unwrap())
            .collect();
        assert!(!written.contains(&"search.provider.websearch"));
        assert!(written.contains(&"llm.tier.codegen"));
        assert!(calls[1].1.ends_with("/modify"));
    }

    #[test]
    fn hard_seeded_open_refs_rebind_their_rows_to_the_seeded_host() {
        // ADR-021 §8.4 hard-seed rule: the toml moved a self-hosted
        // tier's base_url from localhost to 127.0.0.1 — the key row
        // follows at boot instead of failing secret_host_mismatch
        let rows = json!({"records": [
            {"id": "llm.key.llamacpp", "key": "llm.key.llamacpp", "secret": true,
             "hosts": ["localhost:11434"], "status": "set"},
            {"id": "llm.key.anthropic", "key": "llm.key.anthropic", "secret": true,
             "hosts": ["api.anthropic.com"], "status": "set"},
            {"id": "mcp.key.docs", "key": "mcp.key.docs", "secret": true, "status": "set"},
        ]});
        let (c, log) = scripted(&[(200, rows), (200, json!({})), (200, json!({}))]);
        let tier = |ref_: &str| {
            json!({"provider": "openai-compat", "model": "m",
                   "base_url": "http://127.0.0.1:11434/v1", "api_key_ref": ref_})
        };
        let mut hard = BTreeMap::new();
        // two tiers on one open ref, one host: one re-bind
        hard.insert("llm.tier.codegen".to_string(), tier("llm.key.llamacpp"));
        hard.insert("llm.tier.classify".to_string(), tier("llm.key.llamacpp"));
        // a declared ref: the boot stamp owns it — a proxy base_url never moves it
        hard.insert(
            "llm.tier.vision".to_string(),
            json!({"provider": "anthropic", "model": "m", "base_url": "https://proxy.example",
                   "api_key_ref": "llm.key.anthropic"}),
        );
        // an open ref whose row has a value and no hosts yet: bound at boot
        hard.insert(
            "mcp.server.docs".to_string(),
            json!({"transport": "http", "url": "https://mcp.example:8443/mcp",
                   "api_key_ref": "mcp.key.docs"}),
        );
        // a ref with no row: nothing to re-bind, the first use binds
        hard.insert(
            "llm.tier.judge".to_string(),
            json!({"provider": "typesafe", "model": "m", "base_url": "http://10.0.0.1:9000",
                   "api_key_ref": "llm.key.other"}),
        );
        // not a provider row
        hard.insert("myProgram.threshold".to_string(), json!(3));
        let mut declared = BTreeMap::new();
        declared.insert(
            "llm.key.anthropic".to_string(),
            json!({"hosts": ["api.anthropic.com"]}),
        );
        rebind_hard_seeded_hosts(&c, "s1", "secobj", "t1_agent_secrets", &hard, &declared);
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 3, "one query + two re-binds");
        let patched: Vec<(String, Value)> = calls[1..]
            .iter()
            .map(|c| {
                assert!(c.1.ends_with("/modify"));
                let rec = &c.2.as_ref().unwrap()["records"][0];
                let ops = rec["ops"].as_array().unwrap();
                let hosts = ops.iter().find(|op| op["path"] == "hosts").unwrap()["value"].clone();
                (rec["id"].as_str().unwrap().to_string(), hosts)
            })
            .collect();
        assert!(patched.contains(&("llm.key.llamacpp".to_string(), json!(["127.0.0.1:11434"]))));
        assert!(patched.contains(&("mcp.key.docs".to_string(), json!(["mcp.example:8443"]))));
    }

    #[test]
    fn hard_seeded_hosts_already_bound_write_nothing() {
        let rows = json!({"records": [
            {"id": "llm.key.llamacpp", "key": "llm.key.llamacpp", "secret": true,
             "hosts": ["127.0.0.1:11434"], "status": "set"}]});
        let (c, log) = scripted(&[(200, rows)]);
        let mut hard = BTreeMap::new();
        hard.insert(
            "llm.tier.codegen".to_string(),
            json!({"provider": "openai-compat", "model": "m",
                   "base_url": "http://127.0.0.1:11434/v1", "api_key_ref": "llm.key.llamacpp"}),
        );
        rebind_hard_seeded_hosts(
            &c,
            "s1",
            "secobj",
            "t1_agent_secrets",
            &hard,
            &BTreeMap::new(),
        );
        assert_eq!(log.lock().unwrap().len(), 1, "the query only");
        // no open ref seeded at all: not even the query
        let (c, log) = scripted(&[]);
        let mut none = BTreeMap::new();
        none.insert(
            "search.provider.websearch".to_string(),
            json!({"provider": "gemini"}),
        );
        rebind_hard_seeded_hosts(
            &c,
            "s1",
            "secobj",
            "t1_agent_secrets",
            &none,
            &BTreeMap::new(),
        );
        assert!(log.lock().unwrap().is_empty());
    }

    #[test]
    fn bootstrap_config_hard_seed_overwrites_a_differing_row() {
        let defaults = crate::config::config_defaults();
        let rows: Vec<Value> = defaults
            .iter()
            .map(|(k, v)| json!({"id": k, "key": k, "value": v}))
            .collect();
        let (c, log) = scripted(&[(200, json!({"records": rows})), (200, json!({}))]);
        let mut hard = BTreeMap::new();
        let forced = json!({"provider": "gemini", "model": "rig-model"});
        hard.insert("search.provider.deepresearch".to_string(), forced.clone());
        seed_config(&c, "s1", "cfgobj", "t1_agent_config", &hard, true);
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 2);
        let rec = &calls[1].2.as_ref().unwrap()["records"][0];
        assert_eq!(rec["id"], "search.provider.deepresearch");
        assert_eq!(rec["upsert"], true);
        assert_eq!(
            rec["ops"][1],
            json!({"type": "$set", "path": "value", "value": forced})
        );
    }

    #[test]
    fn bootstrap_config_store_unreachable_writes_nothing() {
        let (c, log) = scripted(&[(500, json!({"error": "boom"}))]);
        seed_config(
            &c,
            "s1",
            "cfgobj",
            "t1_agent_config",
            &BTreeMap::new(),
            true,
        );
        assert_eq!(log.lock().unwrap().len(), 1);
    }

    #[test]
    fn model_setup_marker_needs_the_codegen_key_and_untouched_seed_rows() {
        let defaults = crate::config::config_defaults();
        let seeded = |key: &str| defaults.get(key).cloned();
        // a fresh space asking for the seeded model key → chooser
        assert!(is_model_setup("llm.key.anthropic", seeded));
        // extra inferred keys / a trailing slash on a row keep equality
        let decorated = |key: &str| {
            defaults.get(key).cloned().map(|mut v| {
                v["backend"] = json!("anthropic");
                v["base_url"] = json!("https://api.anthropic.com/");
                v
            })
        };
        assert!(is_model_setup("llm.key.anthropic", decorated));
        // a different missing ref (a connector key) → plain card
        assert!(!is_model_setup("connector.key.github", seeded));
        // a chosen provider (rows differ from the seed) → plain card
        let chosen = |key: &str| {
            defaults.get(key).cloned().map(|mut v| {
                v["model"] = json!("z-ai/glm-5.3");
                v["api_key_ref"] = json!("llm.key.openrouter");
                v
            })
        };
        assert!(!is_model_setup("llm.key.openrouter", chosen));
        // no store rows at all → plain card
        assert!(!is_model_setup("llm.key.anthropic", |_| None));
    }

    #[test]
    fn run_config_store_binds_nothing_without_a_bao_bundle() {
        // a space that is not a bao space (or was never served): a
        // one-shot run provisions nothing — locked read, no writes
        let (c, log) = scripted(&[(200, json!({"bundles": [], "synced": true}))]);
        let store = run_config_store(&Arc::new(c), "s1", BTreeMap::new()).unwrap();
        assert!(store.is_none());
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 1);
        assert_eq!(calls[0].0, "GET");
        assert!(calls[0].1.ends_with("/spaces/s1/bundles"));
    }

    #[test]
    fn shadowed_config_store_reads_overrides_first_and_writes_through() {
        use crate::broker::ConfigStore as _;
        let (c, log) = scripted(&[
            (
                200,
                json!({"records": [{"id": "llm.tier.codegen", "key": "llm.tier.codegen",
                                      "value": {"model": "space"}}]}),
            ),
            (200, json!({"ok": true})),
        ]);
        let mut overrides = BTreeMap::new();
        overrides.insert("llm.tier.classify".to_string(), json!({"model": "shadow"}));
        let store = ShadowedConfigStore {
            inner: ServeConfigStore::new(Arc::new(c), "s1", "cfgobj", "t1_agent_config", None),
            overrides,
        };
        // shadowed key: answered locally, no wire call
        assert_eq!(
            store.read("llm.tier.classify").unwrap(),
            Some(json!({"model": "shadow"}))
        );
        assert_eq!(log.lock().unwrap().len(), 0);
        // other keys read through to the space
        assert_eq!(
            store.read("llm.tier.codegen").unwrap(),
            Some(json!({"model": "space"}))
        );
        // writes always land in the space — even for a shadowed key
        store
            .set("llm.tier.classify", &json!({"model": "m2"}))
            .unwrap();
        let calls = log.lock().unwrap();
        assert_eq!(calls.len(), 2);
        assert_eq!(calls[1].0, "POST");
    }

    #[test]
    fn serve_config_store_reads_through_by_key() {
        let (c, log) = scripted(&[(
            200,
            json!({"records": [{"id": "llm.tier.codegen", "key": "llm.tier.codegen",
                                "value": {"model": "m"}}]}),
        )]);
        let store = ServeConfigStore {
            client: Arc::new(c),
            space: "s1".into(),
            obj: "cfgobj".into(),
            dataset: "t1_agent_config".into(),
            llm_dataset: None,
        };
        use crate::broker::ConfigStore as _;
        assert_eq!(
            store.read("llm.tier.codegen").unwrap(),
            Some(json!({"model": "m"}))
        );
        let calls = log.lock().unwrap();
        assert!(calls[0].1.ends_with("/query"));
        // the resolved collection, never the bare key (ADR-027 §2)
        assert_eq!(calls[0].2.as_ref().unwrap()["dataset"], "t1_agent_config");
    }
}
