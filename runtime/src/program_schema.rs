//! The `program` type as a harness-declared USER type (ADR-010 §5,
//! ADR-017 §1, ADR-027 §2/§3, ADR-029 §7): one LISTED type per space
//! keyed by xKey `program` — a class with a body that a picker may
//! offer; a hand-made object is inert — four properties (`name`, `version`, `any_tool`,
//! `summary` — none indexed) plus the optional `credentials` that
//! deploy ensures, a canonical editor part (`body` — the
//! program object's docs body, held through the type) and two records
//! datasets, `program_source` and `program_manifest` (single record
//! "main"; declared WITHOUT a `search` mapping, so the server never
//! indexes them — source is code, not knowledge). Their collections
//! are read off the declaration (`source` / `manifest`), never
//! composed.
//!
//! A program is also FILED UNDER collections (ADR-010 §4a): the closed
//! set `connector` / `plugin` / `any_ui`, declared here beside the
//! type (`PROGRAM_COLLECTIONS`, `ProgramCollections`).
//!
//! Deploy is the writer that ENSURES the store (`ensure`, idempotent);
//! the module resolver only LOOKS it up (`lookup` — a space that never
//! had a program deployed has no type, which is a plain miss, never an
//! ensure). The raw host client keys property groups and filter paths
//! by `<typeId>.<propId>` (only builtins have id == xKey), so every
//! caller goes through `path`/`group`/`read` instead of literals.

use crate::anyapi::{AnyError, Client};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;

/// The type's xKey — the stable handle clients (guest `any@v1`,
/// any-ui) resolve by; never a valid type id.
pub const PROGRAM_TYPE_XKEY: &str = "program";
pub const PROGRAM_TYPE_NAME: &str = "Program";
/// The two stores' dataset KEYS on the type; the collections are
/// `ProgramSchema::source` / `::manifest`.
pub const SOURCE_KEY: &str = "program_source";
pub const MANIFEST_KEY: &str = "program_manifest";
pub const MAIN_RECORD: &str = "main";

/// (xKey, display name, kind) — the declared property set a space
/// must carry to resolve at all.
const PROPS: [(&str, &str, &str); 4] = [
    ("name", "Name", "string"),
    ("version", "Version", "string"),
    ("any_tool", "Any Tool", "boolean"),
    ("summary", "Summary", "string"),
];

/// The credentials a program declares (ADR-021 §8.1): the JSON text of
/// its `__any_credentials__` list, derived by deploy — the host's only
/// source for a declared ref's label and hosts. Ensured by deploy,
/// OPTIONAL at lookup: a space deployed before this property still
/// resolves (its programs simply declare nothing until redeployed).
pub const CREDENTIALS_PROP: (&str, &str, &str) = ("credentials", "Credentials", "string");

/// One collection a program may be filed under (ADR-010 §4a): its
/// xKey, its display name, and the properties its members carry as
/// (xKey, display name, kind).
pub struct CollectionDecl {
    pub xkey: &'static str,
    pub name: &'static str,
    pub props: &'static [(&'static str, &'static str, &'static str)],
}

/// The closed set (ADR-010 §4a). `connector` and `plugin` say what a
/// program is, so a program names at most one of them (`KIND_XKEYS`);
/// `any_ui` holds display values for any-ui. `programs@v1` carries
/// the same declaration for the working space.
pub const PROGRAM_COLLECTIONS: [CollectionDecl; 3] = [
    CollectionDecl {
        xkey: "connector",
        name: "Connector",
        props: &[],
    },
    CollectionDecl {
        xkey: "plugin",
        name: "Plugin",
        props: &[("name", "Name", "string")],
    },
    CollectionDecl {
        xkey: "any_ui",
        name: "any-ui",
        props: &[("hidden", "Hidden", "boolean")],
    },
];

/// The two collections that say what a program IS.
pub const KIND_XKEYS: [&str; 2] = ["connector", "plugin"];

pub fn collection_decl(xkey: &str) -> Option<&'static CollectionDecl> {
    PROGRAM_COLLECTIONS.iter().find(|d| d.xkey == xkey)
}

/// The parts the type declares: the canonical body first (the docs body
/// every program object holds through its type — no per-object
/// attach), then one part per records store.
fn part_drafts() -> [Value; 3] {
    [
        json!({"key": "body", "datasets": [{"module": "editor"}]}),
        json!({"key": SOURCE_KEY, "datasets": [{
            "key": SOURCE_KEY, "displayName": "Program Source",
            "idRule": "user", "deleteBy": "anyone", "dynamic": true,
            "fields": [{"key": "code", "kind": "string", "mutableBy": "any"}]}]}),
        json!({"key": MANIFEST_KEY, "datasets": [{
            "key": MANIFEST_KEY, "displayName": "Program Manifest",
            "idRule": "user", "deleteBy": "anyone", "dynamic": true,
            "fields": [{"key": "manifest", "kind": "object", "mutableBy": "any"}]}]}),
    ]
}

/// One space's resolved `program` schema: the type id, the
/// xKey→propId map and the two stores' collections.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProgramSchema {
    pub type_id: String,
    props: BTreeMap<String, String>,
    /// the `program_source` collection (`<typeId>_program_source`)
    pub source: String,
    /// the `program_manifest` collection
    pub manifest: String,
}

impl ProgramSchema {
    /// Read-only resolve: `Ok(None)` when the space has no `program`
    /// type (or the type lacks a declared property).
    pub fn lookup(c: &Client, space: &str) -> Result<Option<Self>, AnyError> {
        let Some(tid) = find_type(c, space)?.and_then(|t| t["id"].as_str().map(str::to_string))
        else {
            return Ok(None);
        };
        let props = prop_map(c, space, &tid)?;
        if PROPS.iter().any(|(k, _, _)| !props.contains_key(*k)) {
            return Ok(None);
        }
        let colls = collections(c, space, &tid)?;
        let (Some(source), Some(manifest)) = (colls.get(SOURCE_KEY), colls.get(MANIFEST_KEY))
        else {
            return Ok(None);
        };
        Ok(Some(ProgramSchema {
            type_id: tid,
            props,
            source: source.clone(),
            manifest: manifest.clone(),
        }))
    }

    /// Ensure type + properties + datasets, idempotently, and return
    /// the resolved schema. Only MISSING pieces are created.
    pub fn ensure(c: &Client, space: &str) -> anyhow::Result<Self> {
        let tid = match find_type(c, space)? {
            Some(row) => listed_type_id(c, space, &row)?,
            None => {
                // listed: a class with a body, offered like any user
                // type (ADR-029 §7)
                let res = c.create_type(
                    space,
                    &json!({"name": PROGRAM_TYPE_NAME, "xKey": PROGRAM_TYPE_XKEY}),
                )?;
                res["typeId"]
                    .as_str()
                    .or_else(|| res["id"].as_str())
                    .ok_or_else(|| anyhow::anyhow!("create_type reply has no typeId: {res}"))?
                    .to_string()
            }
        };
        let mut props = prop_map(c, space, &tid)?;
        for (xkey, name, kind) in PROPS.iter().copied().chain([CREDENTIALS_PROP]) {
            if props.contains_key(xkey) {
                continue;
            }
            // none of the four is a search target (ADR-010 §5)
            let res = c.add_property(
                space,
                &tid,
                &json!({"name": name, "xKey": xkey, "kind": kind,
                        "meta": {"index": "none"}}),
            )?;
            let pid = res["propId"]
                .as_str()
                .ok_or_else(|| anyhow::anyhow!("add_property reply has no propId: {res}"))?;
            props.insert(xkey.to_string(), pid.to_string());
        }
        // idempotent by dataset KEY; the body part has none of its own
        // (a keyless editor dataset lists under the canonical key)
        let mut have = collections(c, space, &tid)?;
        for draft in part_drafts() {
            let ds = &draft["datasets"][0];
            let key = ds["key"].as_str().unwrap_or(crate::anyapi::EDITOR_BLOCKS);
            if !have.contains_key(key) {
                c.add_part(space, &tid, &draft)?;
            }
        }
        have = collections(c, space, &tid)?;
        let (Some(source), Some(manifest)) = (have.get(SOURCE_KEY), have.get(MANIFEST_KEY)) else {
            anyhow::bail!("program stores declared but not listed on {tid}");
        };
        Ok(ProgramSchema {
            type_id: tid,
            props,
            source: source.clone(),
            manifest: manifest.clone(),
        })
    }

    /// Property id for a declared xKey (panics on an undeclared key —
    /// a programming error, the set is static).
    pub fn prop(&self, xkey: &str) -> &str {
        self.props
            .get(xkey)
            .unwrap_or_else(|| panic!("program schema has no property {xkey}"))
    }

    /// Filter/sort path `<typeId>.<propId>`.
    pub fn path(&self, xkey: &str) -> String {
        format!("{}.{}", self.type_id, self.prop(xkey))
    }

    /// The optional `credentials` property's id (None on a space
    /// deployed before ADR-021 §8.1 — nothing declared there).
    pub fn credentials_prop(&self) -> Option<&str> {
        self.props.get(CREDENTIALS_PROP.0).map(String::as_str)
    }

    /// The id-keyed property group `{propId: value}` for a write.
    pub fn group(&self, fields: &[(&str, Value)]) -> Value {
        let mut m = Map::new();
        for (k, v) in fields {
            m.insert(self.prop(k).to_string(), v.clone());
        }
        Value::Object(m)
    }

    /// The xKey-keyed `program` group read back from an objects row
    /// (`{name, version, any_tool, summary, credentials?}`;
    /// missing → `{}`).
    pub fn read(&self, row: &Value) -> Value {
        let mut m = Map::new();
        if let Some(g) = row.get(&self.type_id).and_then(Value::as_object) {
            for (xkey, pid) in &self.props {
                if let Some(v) = g.get(pid) {
                    m.insert(xkey.clone(), v.clone());
                }
            }
        }
        Value::Object(m)
    }
}

/// One of the program collections as a space holds it: its id and
/// the xKey→propId map of its properties.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedCollection {
    pub id: String,
    props: BTreeMap<String, String>,
}

/// The program collections of one space (ADR-010 §4a): those of the
/// closed set that the space HAS. A collection enters a space only
/// when a program names it (`ensure`); `lookup` creates nothing.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ProgramCollections {
    by_xkey: BTreeMap<String, ResolvedCollection>,
}

impl ProgramCollections {
    pub fn lookup(c: &Client, space: &str) -> Result<Self, AnyError> {
        let mut by_xkey = BTreeMap::new();
        for row in c.list_collections(space)? {
            let (Some(xkey), Some(id)) = (row["xKey"].as_str(), row["id"].as_str()) else {
                continue;
            };
            if row["builtIn"] == json!(true) || collection_decl(xkey).is_none() {
                continue;
            }
            let props = collection_prop_map(c, space, id)?;
            by_xkey.insert(
                xkey.to_string(),
                ResolvedCollection {
                    id: id.to_string(),
                    props,
                },
            );
        }
        Ok(ProgramCollections { by_xkey })
    }

    pub fn get(&self, xkey: &str) -> Option<&ResolvedCollection> {
        self.by_xkey.get(xkey)
    }

    /// Ensure one collection of the set and its declared properties;
    /// only MISSING pieces are created. A handle that a type of the
    /// space holds is refused with that type named (one namespace,
    /// ADR-029 §2).
    pub fn ensure(&mut self, c: &Client, space: &str, xkey: &str) -> anyhow::Result<()> {
        let decl = collection_decl(xkey)
            .ok_or_else(|| anyhow::anyhow!("{xkey:?} is not a program collection"))?;
        if !self.by_xkey.contains_key(xkey) {
            if let Some(t) = c.list_types(space)?.into_iter().find(|t| t["xKey"] == xkey) {
                anyhow::bail!(
                    "the handle {xkey:?} is held by the type {} ({}) of this space — a \
                     program collection needs it; rename or remove that type (ADR-010 §4a)",
                    t["name"],
                    t["id"].as_str().unwrap_or("?")
                );
            }
            let res = c.create_collection(space, &json!({"name": decl.name, "xKey": xkey}))?;
            let id = res["collectionId"]
                .as_str()
                .or_else(|| res["id"].as_str())
                .ok_or_else(|| anyhow::anyhow!("create_collection reply has no id: {res}"))?
                .to_string();
            self.by_xkey.insert(
                xkey.to_string(),
                ResolvedCollection {
                    id,
                    props: BTreeMap::new(),
                },
            );
        }
        let coll = self.by_xkey.get_mut(xkey).expect("inserted above");
        for (pkey, name, kind) in decl.props {
            if coll.props.contains_key(*pkey) {
                continue;
            }
            // a display value, never a search target
            let res = c.add_collection_property(
                space,
                &coll.id,
                &json!({"name": name, "xKey": pkey, "kind": kind,
                        "meta": {"index": "none"}}),
            )?;
            let pid = res["propId"]
                .as_str()
                .ok_or_else(|| anyhow::anyhow!("add property reply has no propId: {res}"))?;
            coll.props.insert(pkey.to_string(), pid.to_string());
        }
        Ok(())
    }

    /// What an objects row holds in the set, as the declaration reads:
    /// `{xKey: {property xKey: value}}` for each collection the row is
    /// filed under. An unset or null value is absent.
    pub fn read(&self, row: &Value) -> Value {
        let filed: Vec<&str> = row["any"]["collections"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .collect();
        let mut out = Map::new();
        for (xkey, coll) in &self.by_xkey {
            if !filed.contains(&coll.id.as_str()) {
                continue;
            }
            let mut values = Map::new();
            if let Some(g) = row.get(&coll.id).and_then(Value::as_object) {
                for (pkey, pid) in &coll.props {
                    match g.get(pid) {
                        None | Some(Value::Null) => {}
                        Some(v) => {
                            values.insert(pkey.clone(), v.clone());
                        }
                    }
                }
            }
            out.insert(xkey.clone(), Value::Object(values));
        }
        Value::Object(out)
    }
}

impl ResolvedCollection {
    /// Property id for a declared xKey of this collection.
    pub fn prop(&self, xkey: &str) -> Option<&str> {
        self.props.get(xkey).map(String::as_str)
    }

    pub fn prop_xkeys(&self) -> impl Iterator<Item = (&str, &str)> {
        self.props.iter().map(|(k, v)| (k.as_str(), v.as_str()))
    }
}

fn collection_prop_map(
    c: &Client,
    space: &str,
    cid: &str,
) -> Result<BTreeMap<String, String>, AnyError> {
    let mut out = BTreeMap::new();
    for p in c.list_collection_properties(space, cid)? {
        if let (Some(x), Some(id)) = (p["xKey"].as_str(), p["id"].as_str()) {
            out.insert(x.to_string(), id.to_string());
        }
    }
    Ok(out)
}

/// The `program` type's row, by xKey (hidden rows included).
fn find_type(c: &Client, space: &str) -> Result<Option<Value>, AnyError> {
    Ok(c.list_types(space)?
        .into_iter()
        .find(|t| t["xKey"] == PROGRAM_TYPE_XKEY))
}

/// The id of a found harness type that must be LISTED (`program`,
/// `agent_skill` — ADR-029 §7): a row minted hidden by an older
/// writer is healed with one PATCH; a listed one is left alone.
pub(crate) fn listed_type_id(c: &Client, space: &str, row: &Value) -> Result<String, AnyError> {
    let tid = row["id"].as_str().unwrap_or_default().to_string();
    if row["hidden"] == json!(true) {
        c.patch_type(space, &tid, &json!({"hidden": false}))?;
    }
    Ok(tid)
}

/// dataset key → collection, read off the type's declarations.
fn collections(c: &Client, space: &str, tid: &str) -> Result<BTreeMap<String, String>, AnyError> {
    Ok(c.list_datasets(space, tid)?
        .iter()
        .filter_map(|d| {
            Some((
                d["key"].as_str()?.to_string(),
                d["collection"].as_str()?.to_string(),
            ))
        })
        .collect())
}

fn prop_map(c: &Client, space: &str, tid: &str) -> Result<BTreeMap<String, String>, AnyError> {
    let mut out = BTreeMap::new();
    for p in c.list_properties(space, tid)? {
        if let (Some(x), Some(id)) = (p["xKey"].as_str(), p["id"].as_str()) {
            out.insert(x.to_string(), id.to_string());
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::FakeSpace;

    fn client() -> Client {
        Client::with_transport(Box::new(FakeSpace::new()))
    }

    #[test]
    fn lookup_misses_then_ensure_creates_once() {
        let c = client();
        assert_eq!(ProgramSchema::lookup(&c, "sp").unwrap(), None);
        let s = ProgramSchema::ensure(&c, "sp").unwrap();
        assert_ne!(s.type_id, PROGRAM_TYPE_XKEY); // a real (generated) id
        assert_eq!(ProgramSchema::lookup(&c, "sp").unwrap(), Some(s.clone()));
        // idempotent: same ids, no duplicate type/props/datasets
        assert_eq!(ProgramSchema::ensure(&c, "sp").unwrap(), s);
        let user_types: Vec<Value> = c
            .list_types("sp")
            .unwrap()
            .into_iter()
            .filter(|t| t["builtIn"] != json!(true))
            .collect();
        assert_eq!(user_types.len(), 1);
        // the four required props + the optional `credentials` (ADR-021
        // §8.1)
        assert_eq!(c.list_properties("sp", &s.type_id).unwrap().len(), 5);
        assert!(s.credentials_prop().is_some());
        let ds = c.list_datasets("sp", &s.type_id).unwrap();
        let keys: Vec<&str> = ds.iter().filter_map(|d| d["key"].as_str()).collect();
        // the canonical body (held through the type) + the two stores
        assert_eq!(keys, vec!["editor_blocks", SOURCE_KEY, MANIFEST_KEY]);
        // never a search target
        assert!(ds.iter().all(|d| d.get("search").is_none()));
        // the collections are the server's, read back — never composed
        assert_eq!(s.source, format!("{}_{SOURCE_KEY}", s.type_id));
        assert_eq!(s.manifest, format!("{}_{MANIFEST_KEY}", s.type_id));
        // listed from the first change (ADR-029 §7)
        assert_ne!(user_types[0]["hidden"], json!(true));
    }

    #[test]
    fn ensure_lists_a_program_type_minted_hidden() {
        // a row an older writer minted hidden is healed once (ADR-029
        // §7), and a listed one is not re-patched
        let c = client();
        c.create_type(
            "sp",
            &json!({"name": "Program", "xKey": PROGRAM_TYPE_XKEY, "hidden": true}),
        )
        .unwrap();
        let s = ProgramSchema::ensure(&c, "sp").unwrap();
        let row = |c: &Client| {
            c.list_types("sp")
                .unwrap()
                .into_iter()
                .find(|t| t["id"] == s.type_id)
                .unwrap()
        };
        assert_eq!(row(&c)["hidden"], json!(false));
        assert_eq!(ProgramSchema::ensure(&c, "sp").unwrap(), s);
        assert_eq!(row(&c)["hidden"], json!(false));
    }

    #[test]
    fn path_group_read_round_trip() {
        let c = client();
        let s = ProgramSchema::ensure(&c, "sp").unwrap();
        assert_eq!(s.path("name"), format!("{}.{}", s.type_id, s.prop("name")));
        let row = json!({"id": "o1", s.type_id.clone():
            s.group(&[("name", json!("t")), ("any_tool", json!(true))])});
        assert_eq!(s.read(&row), json!({"name": "t", "any_tool": true}));
        assert_eq!(s.read(&json!({"id": "o2"})), json!({}));
    }
}
