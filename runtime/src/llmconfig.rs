//! LLM config records (ADR-040): what the store holds, what the shipped
//! catalog adds, and which writes a start makes. Pure — the store calls
//! are `serve.rs`, the effects `broker.rs`.

use crate::config::{llm_catalog, valid_llm_config_id, LLM_ENDPOINT_FIELDS, LLM_META_FIELDS};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

pub const ROLE_PREFIX: &str = "llm.tier.";
const SYSTEM: &str = "system";
/// Fields the host alone writes (ADR-040 §5).
const STAMPED: [&str; 3] = ["kind", "catalogVersion", "updatedAt"];
const DEFAULT_ROLE_KEY: &str = "llm.tier.codegen";

fn known(field: &str) -> bool {
    LLM_ENDPOINT_FIELDS.contains(&field) || LLM_META_FIELDS.contains(&field)
}

/// The store returns numbers as floats; `context_window: 64000.0` is no
/// integer to the guest's trait check nor to a provider.
fn whole_numbers(v: &Value) -> Value {
    match v {
        Value::Number(n) => match n.as_f64() {
            Some(f) if n.is_f64() && f.fract() == 0.0 && f.abs() < 9e15 => json!(f as i64),
            _ => v.clone(),
        },
        Value::Array(a) => Value::Array(a.iter().map(whole_numbers).collect()),
        Value::Object(o) => o
            .iter()
            .map(|(k, v)| (k.clone(), whole_numbers(v)))
            .collect(),
        _ => v.clone(),
    }
}

/// A stored record as a reader gets it: the id and the fields of
/// ADR-040 §1, nothing else that may sit on it.
fn public(rec: &Value) -> Value {
    rec.as_object()
        .into_iter()
        .flatten()
        .filter(|(k, v)| (*k == "id" || known(k)) && !v.is_null())
        .map(|(k, v)| (k.clone(), whole_numbers(v)))
        .collect::<Map<_, _>>()
        .into()
}

/// The stored records, and each catalog entry that has none.
pub fn merged(stored: &[Value]) -> Vec<Value> {
    let ids: BTreeSet<&str> = stored.iter().filter_map(|r| r["id"].as_str()).collect();
    let mut out: Vec<Value> = stored.iter().map(public).collect();
    out.extend(
        llm_catalog()
            .into_iter()
            .filter(|c| !c["id"].as_str().is_some_and(|id| ids.contains(id))),
    );
    out
}

/// One config by id: the record, else the catalog entry.
pub fn find(stored: &[Value], id: &str) -> Option<Value> {
    merged(stored).into_iter().find(|r| r["id"] == id)
}

/// `<namespace>.key.<name>`: the NAME of a credential (ADR-021).
fn is_key_ref(v: &str) -> bool {
    v.split_once(".key.").is_some_and(|(ns, name)| {
        ns.starts_with(|c: char| c.is_ascii_lowercase())
            && !name.is_empty()
            && v.chars()
                .all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
    })
}

/// The ops of one `llmconfig.set`, or why it is refused (ADR-040 §5).
/// No message quotes a value: it could be a key.
pub fn set_ops(
    id: &str,
    fields: &Map<String, Value>,
    current: Option<&Value>,
    roles: &[String],
    now: &str,
) -> Result<Vec<Value>, String> {
    if !valid_llm_config_id(id) {
        return Err(format!(
            "{id:?} is no config id: [a-z][a-z0-9_.-]*, at most 64 characters"
        ));
    }
    if current.is_some_and(|c| c["kind"] == SYSTEM) {
        return Err(format!(
            "{id:?} is a built-in config and cannot change; save a copy under another id"
        ));
    }
    let mut ops = Vec::new();
    for (k, v) in fields {
        if !known(k) || STAMPED.contains(&k.as_str()) {
            return Err(format!("{k:?} is no field a config can set"));
        }
        if k == "api_key_ref" && !v.is_null() && !v.as_str().is_some_and(is_key_ref) {
            return Err(
                "api_key_ref is the name of a credential (`llm.key.<name>`), \
                        never the key itself"
                    .into(),
            );
        }
        ops.push(if v.is_null() {
            json!({"type": "$unset", "path": k})
        } else {
            json!({"type": "$set", "path": k, "value": v})
        });
    }
    if fields.get("archived") == Some(&json!(true)) && !roles.is_empty() {
        return Err(format!(
            "{id:?} is in use by {}; point it at another config first",
            roles.join(", ")
        ));
    }
    ops.push(json!({"type": "$set", "path": "kind", "value": "user"}));
    ops.push(json!({"type": "$set", "path": "updatedAt", "value": {"$date": now}}));
    Ok(ops)
}

/// The role rows that point at `id`.
pub fn roles_of(rows: &BTreeMap<String, Value>, id: &str) -> Vec<String> {
    rows.iter()
        .filter(|(k, v)| k.starts_with(ROLE_PREFIX) && v["config"] == id)
        .map(|(k, _)| k.clone())
        .collect()
}

/// The record changes that bring the stored system records to this
/// runtime's catalog (ADR-040 §3); empty = nothing to write.
pub fn catalog_changes(stored: &[Value], rows: &BTreeMap<String, Value>) -> Vec<Value> {
    let catalog = llm_catalog();
    let version = catalog
        .first()
        .and_then(|c| c["catalogVersion"].as_f64())
        .unwrap_or(0.0);
    let by_id: BTreeMap<&str, &Value> = stored
        .iter()
        .filter_map(|r| Some((r["id"].as_str()?, r)))
        .collect();
    let older =
        |r: &Value| r["kind"] == SYSTEM && r["catalogVersion"].as_f64().unwrap_or(0.0) < version;
    let mut out = Vec::new();
    for entry in &catalog {
        let id = entry["id"].as_str().unwrap_or_default();
        let have = by_id.get(id);
        if have.is_some_and(|r| !older(r)) {
            continue;
        }
        let entry = entry.as_object().expect("a catalog entry is an object");
        let mut ops: Vec<Value> = entry
            .iter()
            .filter(|(k, _)| *k != "id")
            .map(|(k, v)| json!({"type": "$set", "path": k, "value": v}))
            .collect();
        ops.extend(
            have.and_then(|r| r.as_object())
                .into_iter()
                .flatten()
                .filter(|(k, _)| known(k) && !entry.contains_key(*k))
                .map(|(k, _)| json!({"type": "$unset", "path": k})),
        );
        out.push(json!({"id": id, "upsert": true, "ops": ops}));
    }
    for (id, rec) in by_id {
        if older(rec)
            && rec["archived"] != json!(true)
            && !catalog.iter().any(|c| c["id"] == id)
            && roles_of(rows, id).is_empty()
        {
            out.push(json!({"id": id, "upsert": true, "ops": [
                {"type": "$set", "path": "archived", "value": true}]}));
        }
    }
    out
}

/// A row is an entry when every endpoint field agrees — a row with
/// options of its own would lose them behind a pointer.
fn same_endpoint(row: &Value, entry: &Value) -> bool {
    LLM_ENDPOINT_FIELDS.iter().all(|f| {
        let (a, b) = (&row[*f], &entry[*f]);
        match (f, a.as_str(), b.as_str()) {
            (&"base_url", Some(a), Some(b)) => a.trim_end_matches('/') == b.trim_end_matches('/'),
            _ => whole_numbers(a) == whole_numbers(b),
        }
    })
}

/// The role rows a start links to their catalog entry (ADR-040 §4,
/// "Linking"): `(key, the row with its pointer)`.
pub fn links(rows: &BTreeMap<String, Value>, hard: &BTreeSet<String>) -> Vec<(String, Value)> {
    let catalog = llm_catalog();
    let entry = |id: &Value| catalog.iter().find(|c| c["id"] == *id);
    let find = |row: &Value| catalog.iter().find(|c| same_endpoint(row, c));
    let linkable = |key: &str| {
        rows.get(key)
            .filter(|r| r.is_object() && r.get("config").is_none() && !hard.contains(key))
    };
    // the config the default names decides which of two equal companions
    let main = rows.get(DEFAULT_ROLE_KEY).and_then(|r| match &r["config"] {
        Value::Null => find(r),
        id => entry(id),
    });
    ["codegen", "classify", "vision"]
        .into_iter()
        .filter_map(|role| {
            let key = format!("{ROLE_PREFIX}{role}");
            let row = linkable(&key)?;
            let paired = main
                .map(|m| entry(&m["pairs"][role]).unwrap_or(m))
                .filter(|c| same_endpoint(row, c));
            let found = paired.or_else(|| find(row))?;
            let mut row = row.clone();
            row["config"] = found["id"].clone();
            Some((key, row))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(id: &str) -> Value {
        llm_catalog().into_iter().find(|c| c["id"] == id).unwrap()
    }

    /// The endpoint of a catalog entry as a row without a pointer.
    fn legacy(id: &str) -> Value {
        let e = entry(id);
        LLM_ENDPOINT_FIELDS
            .iter()
            .filter(|f| !e[**f].is_null())
            .map(|f| (f.to_string(), e[*f].clone()))
            .collect::<Map<_, _>>()
            .into()
    }

    fn rows(roles: &[(&str, Value)]) -> BTreeMap<String, Value> {
        roles
            .iter()
            .map(|(r, v)| (format!("{ROLE_PREFIX}{r}"), v.clone()))
            .collect()
    }

    fn linked(rows: &BTreeMap<String, Value>, hard: &[&str]) -> Vec<(String, String)> {
        links(rows, &hard.iter().map(|s| s.to_string()).collect())
            .into_iter()
            .map(|(k, v)| (k, v["config"].as_str().unwrap().to_string()))
            .collect()
    }

    #[test]
    fn a_read_drops_stray_fields_and_repairs_whole_numbers() {
        let got = find(
            &[
                json!({"id": "x", "_ver": 1, "api_key": "k", "createdAt": 1, "model": "m",
                     "note": null, "timeout": {"idle": 60.0, "total": 90.5},
                     "traits": {"context_window": 64000.0}}),
            ],
            "x",
        );
        assert_eq!(
            got.unwrap(),
            json!({"id": "x", "model": "m", "timeout": {"idle": 60, "total": 90.5},
                   "traits": {"context_window": 64000}})
        );
    }

    #[test]
    fn a_catalog_entry_without_a_record_reads_from_the_catalog() {
        assert_eq!(find(&[], "claude.sonnet-5"), Some(entry("claude.sonnet-5")));
        assert_eq!(find(&[], "nope"), None);
        let stored = json!({"id": "claude.sonnet-5", "kind": "system", "model": "m"});
        let all = merged(&[stored]);
        assert_eq!(all.len(), llm_catalog().len());
        assert_eq!(all[0]["model"], "m");
    }

    #[test]
    fn a_set_refuses_what_a_user_config_may_not_be() {
        let set = |id: &str, fields: Value, current: Option<Value>, roles: &[String]| {
            set_ops(
                id,
                fields.as_object().unwrap(),
                current.as_ref(),
                roles,
                "T",
            )
        };
        for id in ["", "X", "1a", "a b", &"a".repeat(65)] {
            assert!(set(id, json!({}), None, &[]).is_err(), "{id:?}");
        }
        assert!(set(
            "a",
            json!({"model": "m"}),
            Some(entry("claude.sonnet-5")),
            &[]
        )
        .is_err());
        for bad in [
            json!({"api_key": "k"}),
            json!({"kind": "system"}),
            json!({"catalogVersion": 9}),
            json!({"api_key_ref": "sk-0000"}),
            json!({"api_key_ref": 7}),
        ] {
            assert!(set("a", bad.clone(), None, &[]).is_err(), "{bad}");
        }
        let err = set("a", json!({"api_key_ref": "sk-0000"}), None, &[]).unwrap_err();
        assert!(!err.contains("sk-0000"));
        let used = ["llm.tier.codegen".to_string()];
        let err = set("a", json!({"archived": true}), None, &used).unwrap_err();
        assert!(err.contains("llm.tier.codegen"));
        // an edit of a config in use is fine
        let ops = set(
            "a",
            json!({"api_key_ref": "google.key.gemini", "note": null}),
            None,
            &used,
        )
        .unwrap();
        assert_eq!(
            ops,
            vec![
                json!({"type": "$set", "path": "api_key_ref", "value": "google.key.gemini"}),
                json!({"type": "$unset", "path": "note"}),
                json!({"type": "$set", "path": "kind", "value": "user"}),
                json!({"type": "$set", "path": "updatedAt", "value": {"$date": "T"}}),
            ]
        );
    }

    #[test]
    fn the_catalog_is_written_by_version_and_never_over_a_user_record() {
        let none = BTreeMap::new();
        let fresh = catalog_changes(&[], &none);
        assert_eq!(fresh.len(), llm_catalog().len());
        // no time in the write: two devices write the same records
        assert!(!json!(fresh).to_string().contains("updatedAt"));
        assert!(catalog_changes(&llm_catalog(), &none).is_empty());
        // the store returns the version as a float
        let mut stored = llm_catalog();
        for r in &mut stored {
            r["catalogVersion"] = json!(r["catalogVersion"].as_f64().unwrap());
        }
        assert!(catalog_changes(&stored, &none).is_empty());
        // newer: an older runtime does not take it back
        stored[0]["catalogVersion"] = json!(99);
        stored[0]["model"] = json!("newer");
        // older: rewritten, and a field the entry lost is unset
        stored[1]["catalogVersion"] = json!(0);
        stored[1]["archived"] = json!(true);
        // a user record under a catalog id
        stored[2]["kind"] = json!("user");
        stored[2]["catalogVersion"] = Value::Null;
        let got = catalog_changes(&stored, &none);
        assert_eq!(got.len(), 1);
        assert_eq!(got[0]["id"], stored[1]["id"]);
        assert!(got[0]["ops"]
            .as_array()
            .unwrap()
            .contains(&json!({"type": "$unset", "path": "archived"})));
    }

    #[test]
    fn a_config_that_left_the_catalog_is_archived_once_no_role_needs_it() {
        let mut stored = llm_catalog();
        stored.push(json!({"id": "claude.gone", "kind": "system", "catalogVersion": 0}));
        let used = rows(&[("vision", json!({"config": "claude.gone"}))]);
        assert!(catalog_changes(&stored, &used).is_empty());
        let got = catalog_changes(&stored, &BTreeMap::new());
        assert_eq!(got.len(), 1);
        assert_eq!(got[0]["ops"][0]["path"], "archived");
    }

    #[test]
    fn a_row_links_to_the_entry_with_the_same_endpoint() {
        let choice = |codegen: &str, classify: &str, vision: &str| {
            rows(&[
                ("codegen", legacy(codegen)),
                ("classify", legacy(classify)),
                ("vision", legacy(vision)),
            ])
        };
        let ids = |r: &BTreeMap<String, Value>| -> Vec<String> {
            linked(r, &[]).into_iter().map(|(_, id)| id).collect()
        };
        // every shipped choice links to itself and its own companions,
        // also where two companions are one endpoint
        for c in llm_catalog() {
            let id = c["id"].as_str().unwrap();
            if id.ends_with(".classify") || id.ends_with(".vision") {
                continue;
            }
            let pair = |role: &str| c["pairs"][role].as_str().unwrap_or(id).to_string();
            let (classify, vision) = (pair("classify"), pair("vision"));
            assert_eq!(
                ids(&choice(id, &classify, &vision)),
                [id, &classify, &vision],
                "{id}"
            );
        }
    }

    #[test]
    fn a_row_of_its_own_is_never_linked() {
        let mut own = legacy("claude.sonnet-5");
        own["stream"] = json!(false);
        let mut slash = legacy("claude.sonnet-5");
        slash["base_url"] = json!("https://api.anthropic.com/");
        let mut pointer = legacy("claude.sonnet-5");
        pointer["config"] = json!("mine");
        let r = rows(&[
            ("codegen", own),
            ("classify", slash.clone()),
            ("vision", pointer),
            ("brain.extractor", legacy("claude.sonnet-5")),
        ]);
        // only the slash row: an endpoint is its host and path
        assert_eq!(
            linked(&r, &[]),
            [(
                "llm.tier.classify".to_string(),
                "claude.sonnet-5".to_string()
            )]
        );
        // the config file writes its rows back on every start
        assert!(linked(&r, &["llm.tier.classify"]).is_empty());
        // the rest of the row stays
        let (_, v) = links(&r, &BTreeSet::new()).remove(0);
        assert_eq!(v["base_url"], slash["base_url"]);
        // an unset row (null) is no endpoint
        assert!(linked(&rows(&[("codegen", Value::Null)]), &[]).is_empty());
    }
}
