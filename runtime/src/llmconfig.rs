//! LLM config records (ADR-040): what the store holds, what the shipped
//! catalog adds, and which writes a start makes. Pure — the store calls
//! are `serve.rs`, the effects `broker.rs`.

use crate::config::{llm_catalog, valid_llm_config_id, LLM_ENDPOINT_FIELDS, LLM_META_FIELDS};
use regex::Regex;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::LazyLock;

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

/// What key material looks like (ADR-040 §1). `llm@v1` holds the same
/// patterns under the same names (a test keeps them equal); this check
/// is the one a direct effect call cannot pass by.
/// `<namespace>.key.<name>`: the NAME of a credential (ADR-021).
const KEY_REF: &str = r"[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*\.key\.[A-Za-z0-9_.-]+";
const KEY_NAME: &str = concat!(
    r"(api[_-]?key|authorization|secret|password|passwd|credential|bearer",
    r"|(access|auth|refresh|session)[_-]?token)s?$|^token$",
);
const KEY_TEXT: &str = concat!(
    r"\b(sk|rk|pk|tgp)[-_][A-Za-z0-9_-]{12,}|\b(gsk|xai|pplx)[-_][A-Za-z0-9]{20,}",
    r"|\b(hf|fw|r8|ghp)_[A-Za-z0-9]{16,}|\b(nvapi|csk|glpat)-[A-Za-z0-9_-]{16,}",
    r"|\bAIza[A-Za-z0-9_-]{20,}|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+",
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{16,}|//[^/@\s]+@",
    r"|[?&;#][^=&;#\s]*(key|token|secret|password|auth|authorization|sig|signature)=",
);
/// A long run of letters and digits: no name, in the fields that are names.
const KEY_RUN: &str = r"[A-Za-z0-9]{32,}";

static KEY_REF_RE: LazyLock<Regex> = LazyLock::new(|| regex(&format!("^(?:{KEY_REF})$")));
static KEY_NAME_RE: LazyLock<Regex> = LazyLock::new(|| regex(&format!("(?i){KEY_NAME}")));
static KEY_TEXT_RE: LazyLock<Regex> = LazyLock::new(|| regex(&format!("(?i){KEY_TEXT}")));
static KEY_RUN_RE: LazyLock<Regex> = LazyLock::new(|| regex(KEY_RUN));

fn regex(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a constant pattern")
}

/// Does any string or field name of `v` look like key material?
fn holds_key(v: &Value) -> bool {
    match v {
        Value::String(s) => KEY_TEXT_RE.is_match(s),
        Value::Array(a) => a.iter().any(holds_key),
        Value::Object(o) => o
            .iter()
            .any(|(k, v)| KEY_NAME_RE.is_match(k) || KEY_TEXT_RE.is_match(k) || holds_key(v)),
        _ => false,
    }
}

/// The same for the whole write: the id, and the fields that are names,
/// take no long run of letters and digits either.
fn writes_key(id: &str, fields: &Map<String, Value>) -> bool {
    let names = ["name", "owner", "api_key_ref"]
        .iter()
        .filter_map(|f| fields.get(*f)?.as_str())
        .chain([id]);
    KEY_TEXT_RE.is_match(id)
        || names.into_iter().any(|n| KEY_RUN_RE.is_match(n))
        || fields
            .iter()
            .any(|(k, v)| KEY_TEXT_RE.is_match(k) || holds_key(v))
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
    if writes_key(id, fields) {
        return Err(
            "the config holds text that looks like a key; name the key in `api_key_ref`, \
             the user enters it in Settings → Credentials"
                .into(),
        );
    }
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
        if k == "api_key_ref" && !v.is_null() && !v.as_str().is_some_and(|r| KEY_REF_RE.is_match(r))
        {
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
    changes_to(&llm_catalog(), stored, rows)
}

fn changes_to(catalog: &[Value], stored: &[Value], rows: &BTreeMap<String, Value>) -> Vec<Value> {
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
    for entry in catalog {
        let id = entry["id"].as_str().unwrap_or_default();
        let have = by_id.get(id);
        if have.is_some_and(|r| !older(r)) {
            continue;
        }
        // every field, also the ones the entry does not have: the store
        // merges per field, so of two catalog versions written apart one
        // wins whole
        let ops: Vec<Value> = LLM_ENDPOINT_FIELDS
            .iter()
            .chain(&LLM_META_FIELDS)
            .map(|k| match &entry[*k] {
                Value::Null => json!({"type": "$unset", "path": k}),
                v => json!({"type": "$set", "path": k, "value": v}),
            })
            .collect();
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
        // key material anywhere, and no message quotes it
        let key = format!("sk-ant-api03-{}", "0".repeat(20));
        for held in [
            json!({"api_key_ref": key}),
            json!({"api_key_ref": format!("llm.key.{key}")}),
            json!({"api_key_ref": format!("llm.key.{}", "a1".repeat(16))}),
            json!({"name": key}),
            json!({"name": "a1".repeat(20)}),
            json!({"owner": key}),
            json!({"note": format!("use {key}")}),
            json!({"note": format!("xai-{}", "a1".repeat(12))}),
            json!({"note": "Authorization is Bearer abcdef0123456789"}),
            json!({"model": key}),
            json!({"options": {"api_key": "x"}}),
            json!({"options": {"extra": [{"Authorization": "x"}]}}),
            json!({"options": {"headers": {"x-api-key": "x"}}}),
            json!({"options": {"user": key}}),
            json!({"options": {&key: 1}}),
            json!({"traits": {"deep": {"client_secret": "x"}}}),
            json!({"base_url": "https://u:pw@h/v1"}),
            json!({"base_url": "https://h/v1?key=abc"}),
            json!({"base_url": "https://h/v1?v=1&access_token=abc"}),
            json!({&key: 1}),
        ] {
            let err = set("a", held.clone(), None, &[]).unwrap_err();
            assert!(err.contains("looks like a key"), "{held}: {err}");
            assert!(!err.contains("000000") && !err.contains("a1a1"), "{err}");
        }
        assert!(!set(&key, json!({}), None, &[]).unwrap_err().contains(&key));
        // what a config does hold
        let fine = json!({"name": "My Qwen 3 (32B)", "group": "xai-grok-4-fast-reasoning",
            "note": "needs bearer authentication; see pplx-embed-context-v1-4b", "api_key_ref": "llm.key.my-proxy",
            "model": "ft:gpt-6-sol:org::a1B2c3", "options": {"max_tokens": 10,
            "prompt_cache_key": "k", "stop_token_ids": [1]},
            "base_url": "https://h/client/v4/accounts/0123456789abcdef0123456789abcdef/v1?api-version=2"});
        assert!(set("a", fine, None, &[]).is_ok());
        for entry in llm_catalog() {
            let mut fields = entry.as_object().unwrap().clone();
            let id = fields.remove("id").unwrap();
            assert!(!writes_key(id.as_str().unwrap(), &fields), "{id}");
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
        let unset_time = json!({"type": "$unset", "path": "updatedAt"});
        assert!(fresh
            .iter()
            .all(|c| c["ops"].as_array().unwrap().contains(&unset_time)));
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
    fn two_catalog_versions_written_apart_end_as_the_newer_entry() {
        let none = BTreeMap::new();
        let v1 = [
            json!({"id": "a", "kind": "system", "catalogVersion": 1, "model": "m1",
                            "note": "old", "timeout": 90, "pairs": {"vision": "b"}}),
        ];
        let v2 = [
            json!({"id": "a", "kind": "system", "catalogVersion": 2, "model": "m2",
                            "options": {"top_p": 1}}),
        ];
        // each device wrote before it saw the other's record
        let (w1, w2) = (changes_to(&v1, &[], &none), changes_to(&v2, &[], &none));
        let paths = |w: &[Value]| -> Vec<Value> {
            let ops = w[0]["ops"].as_array().unwrap();
            ops.iter().map(|op| op["path"].clone()).collect()
        };
        assert_eq!(paths(&w1), paths(&w2));
        // the store: per field, the write that the order puts last wins
        let apply = |rec: &mut Value, w: &[Value]| {
            for op in w[0]["ops"].as_array().unwrap() {
                let path = op["path"].as_str().unwrap();
                match op["type"].as_str().unwrap() {
                    "$set" => rec[path] = op["value"].clone(),
                    _ => drop(rec.as_object_mut().unwrap().remove(path)),
                }
            }
        };
        for (first, last, kept) in [(&w1, &w2, &v2[0]), (&w2, &w1, &v1[0])] {
            let mut rec = json!({"id": "a"});
            apply(&mut rec, first);
            apply(&mut rec, last);
            assert_eq!(&rec, kept, "one version whole");
            // an older runtime leaves the newer record, a newer one repairs
            let next = changes_to(&v2, std::slice::from_ref(&rec), &none);
            if !next.is_empty() {
                apply(&mut rec, &next);
            }
            assert_eq!(rec, v2[0]);
            assert!(changes_to(&v1, std::slice::from_ref(&rec), &none).is_empty());
        }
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
