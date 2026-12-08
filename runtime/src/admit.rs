//! Credential grants and `admit` rules (ADR-036). A managed credential
//! declares its grants beside `about` in `__any_credentials__`: each
//! grant is one set of scopes, one token, and the requests that token
//! may ride. This module owns the declared form: the parse, and the
//! validation deploy runs (ADR-036 §5).

use serde_json::Value;

/// The methods a rule may name.
const METHODS: [&str; 6] = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"];

/// A grant name is one stored key part (`<handle>.<grant>.refresh`,
/// ADR-036 §4): these parts already mean something under a handle.
const RESERVED_NAMES: [&str; 6] = [
    "refresh",
    "account",
    "granted_scopes",
    "client_id",
    "client_secret",
    "default",
];

#[derive(Debug, Clone, PartialEq)]
pub struct CredGrant {
    pub name: String,
    pub label: Option<String>,
    pub scopes: Vec<String>,
    pub admit: Vec<AdmitRule>,
}

/// One `admit` rule (ADR-036 §3). An absent field admits anything.
#[derive(Debug, Clone, PartialEq)]
pub struct AdmitRule {
    pub methods: Vec<String>,
    pub host: Option<String>,
    pub path: Option<Vec<Seg>>,
    pub json_forbid: Vec<String>,
}

/// One segment of a path pattern.
#[derive(Debug, Clone, PartialEq)]
pub enum Seg {
    Literal(String),
    /// `*`: one segment.
    Any,
    /// `abc*`: one segment with this prefix.
    Prefix(String),
}

fn literal_ok(s: &str) -> bool {
    !s.is_empty()
        && s != "."
        && s != ".."
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._~@:+-".contains(&b))
}

fn parse_path(pattern: &str) -> Result<Vec<Seg>, String> {
    let Some(rest) = pattern.strip_prefix('/') else {
        return Err(format!("path {pattern:?} must start with \"/\""));
    };
    rest.split('/')
        .map(|seg| {
            if seg == "*" {
                return Ok(Seg::Any);
            }
            match seg.strip_suffix('*') {
                Some(prefix) if literal_ok(prefix) => Ok(Seg::Prefix(prefix.to_string())),
                None if literal_ok(seg) => Ok(Seg::Literal(seg.to_string())),
                _ => Err(format!(
                    "path {pattern:?}: segment {seg:?} must be a literal, \"*\", or a literal \
                     that ends in \"*\""
                )),
            }
        })
        .collect()
}

fn strings(v: Option<&Value>, what: &str) -> Result<Vec<String>, String> {
    let list = v
        .and_then(Value::as_array)
        .filter(|a| !a.is_empty())
        .ok_or_else(|| format!("{what} must be a non-empty list of strings"))?;
    list.iter()
        .map(|x| {
            x.as_str()
                .filter(|s| !s.is_empty() && !s.contains(char::is_whitespace))
                .map(str::to_string)
                .ok_or_else(|| format!("{what} must be a non-empty list of strings"))
        })
        .collect()
}

fn unknown_field(obj: &serde_json::Map<String, Value>, known: &[&str]) -> Option<String> {
    obj.keys().find(|k| !known.contains(&k.as_str())).cloned()
}

fn parse_rule(v: &Value, hosts: &[String]) -> Result<AdmitRule, String> {
    let obj = v.as_object().ok_or("a rule must be an object")?;
    if let Some(k) = unknown_field(obj, &["methods", "host", "path", "json_forbid"]) {
        return Err(format!(
            "unknown rule field {k:?} (the fields are methods, host, path, json_forbid)"
        ));
    }
    let methods = strings(obj.get("methods"), "methods")?;
    if let Some(m) = methods.iter().find(|m| !METHODS.contains(&m.as_str())) {
        return Err(format!("method {m:?} is not one of {}", METHODS.join(", ")));
    }
    let host = match obj.get("host") {
        None => None,
        Some(h) => {
            let h = h.as_str().unwrap_or("");
            // a host outside `about.hosts` could never match: `hosts` is
            // the outer bound (ADR-036 §1)
            if !hosts.iter().any(|x| x.eq_ignore_ascii_case(h)) {
                return Err(format!("host {h:?} is not one of about.hosts"));
            }
            Some(h.to_ascii_lowercase())
        }
    };
    let path = match obj.get("path") {
        None => None,
        Some(p) => Some(parse_path(p.as_str().ok_or("path must be a string")?)?),
    };
    let json_forbid = match obj.get("json_forbid") {
        None => vec![],
        some => strings(some, "json_forbid")?,
    };
    Ok(AdmitRule {
        methods,
        host,
        path,
        json_forbid,
    })
}

/// The `grants` of one declared ref, validated (ADR-036 §1, §3). `hosts`
/// is the ref's `about.hosts`. Err is the message deploy prints.
pub fn parse_grants(hosts: &[String], grants: &Value) -> Result<Vec<CredGrant>, String> {
    let list = grants
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or("grants must be a non-empty list")?;
    let mut out: Vec<CredGrant> = Vec::with_capacity(list.len());
    for (i, g) in list.iter().enumerate() {
        let obj = g
            .as_object()
            .ok_or_else(|| format!("grants[{i}] must be an object"))?;
        let name = obj.get("name").and_then(Value::as_str).unwrap_or("");
        let at = |m: String| format!("grants[{i}] ({name}): {m}");
        let name_ok = name.starts_with(|c: char| c.is_ascii_lowercase())
            && name
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_');
        if !name_ok || RESERVED_NAMES.contains(&name) {
            return Err(format!(
                "grants[{i}]: name {name:?} must match [a-z][a-z0-9_]* and not be one of {}",
                RESERVED_NAMES.join(", ")
            ));
        }
        if out.iter().any(|g| g.name == name) {
            return Err(format!("grants[{i}]: name {name:?} is declared twice"));
        }
        if let Some(k) = unknown_field(obj, &["name", "label", "scopes", "admit"]) {
            return Err(at(format!(
                "unknown field {k:?} (the fields are name, label, scopes, admit)"
            )));
        }
        let label = match obj.get("label") {
            None => None,
            Some(l) => Some(
                l.as_str()
                    .filter(|s| !s.is_empty())
                    .ok_or_else(|| at("label must be a non-empty string".into()))?
                    .to_string(),
            ),
        };
        let scopes = strings(obj.get("scopes"), "scopes").map_err(at)?;
        let rules = obj
            .get("admit")
            .and_then(Value::as_array)
            .filter(|a| !a.is_empty())
            .ok_or_else(|| at("admit must be a non-empty list of rules".into()))?;
        let admit = rules
            .iter()
            .enumerate()
            .map(|(j, r)| parse_rule(r, hosts).map_err(|m| at(format!("admit[{j}]: {m}"))))
            .collect::<Result<Vec<_>, _>>()?;
        out.push(CredGrant {
            name: name.to_string(),
            label,
            scopes,
            admit,
        });
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn hosts() -> Vec<String> {
        vec!["api.example.com".into(), "Mail.Example.com".into()]
    }

    #[test]
    fn parses_grants_and_rules() {
        let got = parse_grants(
            &hosts(),
            &json!([
                {"name": "read", "scopes": ["s.read"],
                 "admit": [{"methods": ["GET", "HEAD"]}]},
                {"name": "drafts", "label": "Create drafts", "scopes": ["s.compose"],
                 "admit": [
                    {"methods": ["POST"], "host": "mail.example.com",
                     "path": "/v1/users/me/drafts"},
                    {"methods": ["PATCH"], "path": "/v3/calendars/*/events/baodraft*",
                     "json_forbid": ["attendees"]}]}
            ]),
        )
        .unwrap();
        assert_eq!(got.len(), 2);
        assert_eq!(got[0].name, "read");
        assert_eq!(got[0].admit[0].path, None);
        assert_eq!(got[1].label.as_deref(), Some("Create drafts"));
        assert_eq!(got[1].admit[0].host.as_deref(), Some("mail.example.com"));
        assert_eq!(
            got[1].admit[1].path,
            Some(vec![
                Seg::Literal("v3".into()),
                Seg::Literal("calendars".into()),
                Seg::Any,
                Seg::Literal("events".into()),
                Seg::Prefix("baodraft".into()),
            ])
        );
        assert_eq!(got[1].admit[1].json_forbid, ["attendees"]);
    }

    #[test]
    fn refuses_a_bad_declaration() {
        let err = |g: Value| parse_grants(&hosts(), &g).unwrap_err();
        let rule = |r: Value| json!([{"name": "read", "scopes": ["s"], "admit": [r]}]);
        assert!(err(json!([])).contains("non-empty list"));
        assert!(err(json!([{"name": "Read"}])).contains("[a-z][a-z0-9_]*"));
        assert!(err(json!([{"name": "refresh"}])).contains("not be one of"));
        assert!(err(json!([
            {"name": "a", "scopes": ["s"], "admit": [{"methods": ["GET"]}]},
            {"name": "a", "scopes": ["s"], "admit": [{"methods": ["GET"]}]}
        ]))
        .contains("declared twice"));
        assert!(err(json!([{"name": "a", "admit": [{"methods": ["GET"]}]}])).contains("scopes"));
        assert!(err(json!([{"name": "a", "scopes": ["s"], "admit": []}])).contains("admit"));
        assert!(err(
            json!([{"name": "a", "scopes": ["s"], "admit": [{"methods": ["GET"]}],
                    "hosts": ["x"]}])
        )
        .contains("unknown field \"hosts\""));
        assert!(err(rule(json!({"methods": ["GET"], "query": "x"})))
            .contains("unknown rule field \"query\""));
        assert!(err(rule(json!({"methods": ["get"]}))).contains("is not one of GET"));
        assert!(err(rule(json!({"path": "/x"}))).contains("methods"));
        assert!(
            err(rule(json!({"methods": ["GET"], "host": "evil.example"})))
                .contains("not one of about.hosts")
        );
        for bad in [
            "x", "/a//b", "/a/../b", "/a/*b", "/a/b**", "/a/b%2Fc", "/a/",
        ] {
            assert!(
                err(rule(json!({"methods": ["GET"], "path": bad}))).contains("path"),
                "{bad} must be refused"
            );
        }
        assert!(err(rule(json!({"methods": ["POST"], "json_forbid": []}))).contains("json_forbid"));
    }
}
