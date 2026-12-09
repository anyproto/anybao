//! Credential grants and `admit` rules (ADR-036). A managed credential
//! declares its grants beside `about` in `__any_credentials__`: each
//! grant is one set of scopes, one token, and the requests that token
//! may ride. This module owns the declared form (the parse, and the
//! validation deploy runs) and the check: one request view, read by the
//! rules, selects the grant (ADR-036 §2).

use serde_json::{Map, Value};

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

/// A credentialed request as the checks read it (ADR-036 §2): built
/// once, from what goes on the wire.
pub struct RequestView<'a> {
    /// Upper case.
    pub method: &'a str,
    /// The `url` crate's parse: the form the client sends.
    pub url: &'a url::Url,
    /// The guest's headers. The credential's header is not in them.
    pub headers: Option<&'a Map<String, Value>>,
    /// The wire body as text. None = no body, or bytes that are not text.
    pub body: Option<&'a str>,
    /// The credential the request names.
    pub cred_ref: &'a str,
    /// The account of that credential the request names (ADR-011
    /// §11.1). None = the default account.
    pub account: Option<&'a str>,
}

/// Headers that ask the server to run another method than the one on
/// the request line. A rule gates the method, so no rule admits them.
const METHOD_OVERRIDES: [&str; 3] = [
    "x-http-method-override",
    "x-http-method",
    "x-method-override",
];

/// What a `*` matches in a rule that admits a write: no percent-escape,
/// so nothing can carry a `/` or a `..` past the pattern (ADR-036 §3).
fn plain_segment(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._@-".contains(&b))
}

impl<'a> RequestView<'a> {
    fn header(&self, name: &str) -> Option<&'a str> {
        self.headers?
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .and_then(|(_, v)| v.as_str())
    }

    fn overrides_method(&self) -> bool {
        self.headers.is_some_and(|h| {
            h.keys()
                .any(|k| METHOD_OVERRIDES.iter().any(|o| k.eq_ignore_ascii_case(o)))
        })
    }
}

impl AdmitRule {
    /// The rule admits a method that can change state.
    fn writes(&self) -> bool {
        self.methods.iter().any(|m| m != "GET" && m != "HEAD")
    }

    pub fn admits(&self, view: &RequestView) -> bool {
        if !self.methods.iter().any(|m| m == view.method) {
            return false;
        }
        let writes = self.writes();
        // no v1 rule reads the query: a write goes out with none
        if writes && view.url.query().is_some_and(|q| !q.is_empty()) {
            return false;
        }
        if let Some(host) = &self.host {
            if !crate::broker::host_allowed(view.url.as_str(), std::slice::from_ref(host)) {
                return false;
            }
        }
        if let Some(pattern) = &self.path {
            let path = view.url.path();
            let segments: Vec<&str> = path.strip_prefix('/').unwrap_or(path).split('/').collect();
            let fits = segments.len() == pattern.len()
                && pattern.iter().zip(&segments).all(|(want, got)| match want {
                    Seg::Literal(lit) => lit == got,
                    Seg::Any => !writes || plain_segment(got),
                    Seg::Prefix(prefix) => {
                        got.starts_with(prefix.as_str()) && (!writes || plain_segment(got))
                    }
                });
            if !fits {
                return false;
            }
        }
        if !self.json_forbid.is_empty() {
            // the server must read the body as the JSON this check read
            let json_type = view.header("content-type").is_none_or(|t| {
                t.split(';')
                    .next()
                    .is_some_and(|m| m.trim().eq_ignore_ascii_case("application/json"))
            });
            let object = view
                .body
                .and_then(|b| serde_json::from_str::<Value>(b).ok())
                .and_then(|v| v.as_object().cloned());
            let clean = object.is_some_and(|o| {
                !o.keys()
                    .any(|k| self.json_forbid.iter().any(|f| f.eq_ignore_ascii_case(k)))
            });
            if !json_type || !clean {
                return false;
            }
        }
        true
    }
}

/// The first grant with a rule that admits the request, and its place in
/// the declaration (0 = the base grant). None: no token rides this
/// request (ADR-036 §2). This is the one call site a predicate replaces
/// later (§6).
pub fn select<'g>(grants: &'g [CredGrant], view: &RequestView) -> Option<(usize, &'g CredGrant)> {
    if view.overrides_method() {
        return None;
    }
    grants
        .iter()
        .enumerate()
        .find(|(_, g)| g.admit.iter().any(|rule| rule.admits(view)))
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

    fn sample() -> Vec<CredGrant> {
        parse_grants(
            &hosts(),
            &json!([
                {"name": "read", "scopes": ["s.read"],
                 "admit": [{"methods": ["GET", "HEAD"]},
                           {"methods": ["POST"], "host": "mail.example.com",
                            "path": "/batch/v1"}]},
                {"name": "drafts", "scopes": ["s.compose"],
                 "admit": [
                    {"methods": ["POST"], "host": "mail.example.com",
                     "path": "/v1/users/me/drafts"},
                    {"methods": ["POST"], "host": "api.example.com",
                     "path": "/v3/calendars/*/events", "json_forbid": ["attendees"]},
                    {"methods": ["PATCH"], "host": "api.example.com",
                     "path": "/v3/calendars/*/events/baodraft*",
                     "json_forbid": ["attendees"]},
                    {"methods": ["DELETE"], "host": "api.example.com",
                     "path": "/v3/calendars/*/events/baodraft*"}]}
            ]),
        )
        .unwrap()
    }

    /// The name of the grant that admits the request, if one does.
    fn pick(method: &str, url: &str, headers: Value, body: Option<&str>) -> Option<String> {
        let grants = sample();
        let url = url::Url::parse(url).unwrap();
        let view = RequestView {
            method,
            url: &url,
            headers: headers.as_object(),
            body,
            cred_ref: "connector.oauth.x",
            account: None,
        };
        select(&grants, &view).map(|(_, g)| g.name.clone())
    }

    #[test]
    fn the_first_grant_that_admits_is_selected() {
        let none = || json!({});
        let read = Some("read".to_string());
        let drafts = Some("drafts".to_string());
        // a read rides the base token, whatever the path and the query
        assert_eq!(
            pick("GET", "https://api.example.com/v1/x?q=a%2Fb", none(), None),
            read
        );
        assert_eq!(
            pick(
                "HEAD",
                "https://mail.example.com/any/%2e%2e/thing",
                none(),
                None
            ),
            read
        );
        // the batch POST is admitted by the base grant, so it can only
        // ever carry the read token
        assert_eq!(
            pick(
                "POST",
                "https://mail.example.com/batch/v1",
                none(),
                Some("--b")
            ),
            read
        );
        assert_eq!(
            pick(
                "POST",
                "https://mail.example.com/v1/users/me/drafts",
                none(),
                Some("{}")
            ),
            drafts
        );
        assert_eq!(
            pick(
                "POST",
                "https://MAIL.example.com:443/v1/users/me/drafts",
                none(),
                None
            ),
            drafts
        );
        let event = Some(r#"{"summary": "Lunch", "status": "tentative"}"#);
        assert_eq!(
            pick(
                "POST",
                "https://api.example.com/v3/calendars/primary/events",
                none(),
                event
            ),
            drafts
        );
        assert_eq!(
            pick(
                "POST",
                "https://api.example.com/v3/calendars/u@example.com/events",
                json!({"Content-Type": "application/json; charset=utf-8"}),
                event
            ),
            drafts
        );
        let own = "https://api.example.com/v3/calendars/primary/events/baodraft0a1b";
        assert_eq!(pick("PATCH", own, none(), event), drafts);
        assert_eq!(pick("DELETE", own, none(), None), drafts);
    }

    #[test]
    fn a_request_no_rule_admits_gets_no_grant() {
        let none = || json!({});
        let refused = |method: &str, url: &str, headers: Value, body: Option<&str>| {
            assert_eq!(pick(method, url, headers, body), None, "{method} {url}");
        };
        let event = Some(r#"{"summary": "Lunch"}"#);
        // the send endpoints the same scope would permit
        for url in [
            "https://mail.example.com/v1/users/me/drafts/send",
            "https://mail.example.com/v1/users/me/messages/send",
            "https://mail.example.com/upload/v1/users/me/drafts",
            "https://mail.example.com/v1/users/me/drafts/",
            "https://mail.example.com/v1/users/me/drafts%2Fsend",
            "https://mail.example.com/v1/users/me/Drafts",
            "https://mail.example.com/v1/users/x/../me/drafts/send",
            // the right path on a host the rule does not name
            "https://api.example.com/v1/users/me/drafts",
            // a write goes out with no query
            "https://mail.example.com/v1/users/me/drafts?uploadType=media",
        ] {
            refused("POST", url, none(), Some("{}"));
        }
        // other methods on the drafts collection
        for method in ["PUT", "PATCH", "DELETE"] {
            refused(
                method,
                "https://mail.example.com/v1/users/me/drafts",
                none(),
                None,
            );
        }
        // a header that turns the method into another one
        for name in [
            "X-HTTP-Method-Override",
            "x-http-method",
            "X-Method-Override",
        ] {
            refused(
                "POST",
                "https://mail.example.com/v1/users/me/drafts",
                json!({name: "PUT"}),
                Some("{}"),
            );
            refused(
                "GET",
                "https://api.example.com/v1/x",
                json!({name: "DELETE"}),
                None,
            );
        }
        // an event with guests, in any spelling of the key
        let events = "https://api.example.com/v3/calendars/primary/events";
        for body in [
            r#"{"summary": "x", "attendees": [{"email": "a@b.c"}]}"#,
            r#"{"summary": "x", "attendees": []}"#,
            r#"{"Attendees": []}"#,
            r#"{"attendees": []}"#,
            r#"{"summary": "x", "attendees": [], "attendees": null}"#,
            // not a JSON object: the check cannot read it
            r#"[{"summary": "x"}]"#,
            "summary=x&attendees=a",
            "",
        ] {
            refused("POST", events, none(), Some(body));
        }
        refused("POST", events, none(), None);
        // a body the server would not read as JSON
        refused(
            "POST",
            events,
            json!({"content-type": "multipart/related"}),
            event,
        );
        // an event bao did not make, and a path that only looks like one
        for url in [
            "https://api.example.com/v3/calendars/primary/events/abc123",
            "https://api.example.com/v3/calendars/primary/events/baodraft1/move",
            "https://api.example.com/v3/calendars/primary/events/baodraft1%2F..%2Fabc",
            "https://api.example.com/v3/calendars/a%2Fb/events/baodraft1",
            "https://api.example.com/v3/calendars/primary/events/BAODRAFT1",
        ] {
            refused("PATCH", url, none(), event);
            refused("DELETE", url, none(), None);
        }
        refused(
            "PATCH",
            "https://api.example.com/v3/calendars/primary/events/baodraft1",
            none(),
            Some(r#"{"attendees": [{"email": "a@b.c"}]}"#),
        );
        // an empty grant list (a declaration this runtime cannot read)
        let url = url::Url::parse("https://api.example.com/v1/x").unwrap();
        let view = RequestView {
            method: "GET",
            url: &url,
            headers: None,
            body: None,
            cred_ref: "connector.oauth.x",
            account: None,
        };
        assert!(select(&[], &view).is_none());
    }

    /// The name of the Google grant that admits the request, from the
    /// declaration `googleAuth@v1` ships, read as deploy reads it.
    fn google(method: &str, url: &str, body: Option<&str>) -> Option<String> {
        let source = include_str!("../../repos/_connectors/programs/googleAuth@v1/program.py");
        let entries = crate::deploy::declared_credentials(source).unwrap();
        let hosts: Vec<String> = entries[0]["about"]["hosts"]
            .as_array()
            .unwrap()
            .iter()
            .map(|h| h.as_str().unwrap().to_string())
            .collect();
        let grants = parse_grants(&hosts, &entries[0]["grants"]).unwrap();
        let url = url::Url::parse(url).unwrap();
        let view = RequestView {
            method,
            url: &url,
            headers: None,
            body,
            cred_ref: "connector.oauth.google",
            account: None,
        };
        select(&grants, &view).map(|(_, g)| g.name.clone())
    }

    /// ADR-011 §12.1: bao reads, creates drafts and tentative events. It
    /// cannot send mail or invite people, though `gmail.compose` could.
    #[test]
    fn the_google_declaration_admits_drafts_and_refuses_send() {
        const GMAIL: &str = "https://gmail.googleapis.com";
        const WWW: &str = "https://www.googleapis.com";
        let read = Some("read".to_string());
        let drafts = Some("drafts".to_string());
        let event = Some(r#"{"summary": "Lunch", "status": "tentative"}"#);
        let guests = Some(r#"{"summary": "Lunch", "attendees": [{"email": "a@b.c"}]}"#);
        let own = "/calendar/v3/calendars/primary/events/baodraft0a1b2c";

        for url in [
            format!("{GMAIL}/gmail/v1/users/me/messages?q=is%3Aunread&maxResults=20"),
            format!("{GMAIL}/gmail/v1/users/me/drafts"),
            format!("{WWW}/calendar/v3/calendars/primary/events?timeMin=2026-12-01T00%3A00%3A00Z"),
            format!("{WWW}/drive/v3/files?q=name%20contains%20%27x%27"),
            "https://sheets.googleapis.com/v4/spreadsheets/abc/values/A1%3AB2".to_string(),
        ] {
            assert_eq!(google("GET", &url, None), read, "{url}");
        }
        // gmailSync's batch read rides the read token, never the other
        assert_eq!(
            google("POST", &format!("{GMAIL}/batch/gmail/v1"), Some("--b")),
            read
        );

        let message = Some(r#"{"message": {"raw": "RnJvbTo"}}"#);
        assert_eq!(
            google(
                "POST",
                &format!("{GMAIL}/gmail/v1/users/me/drafts"),
                message
            ),
            drafts
        );
        for calendar in ["primary", "u@example.com"] {
            let url = format!("{WWW}/calendar/v3/calendars/{calendar}/events");
            assert_eq!(google("POST", &url, event), drafts, "{url}");
        }
        assert_eq!(google("PATCH", &format!("{WWW}{own}"), event), drafts);
        assert_eq!(google("DELETE", &format!("{WWW}{own}"), None), drafts);

        let refused = |method: &str, url: String, body: Option<&str>| {
            assert_eq!(google(method, &url, body), None, "{method} {url}");
        };
        // mail leaves the account only through these
        for path in [
            "/gmail/v1/users/me/drafts/send",
            "/gmail/v1/users/me/messages/send",
            "/upload/gmail/v1/users/me/drafts",
            "/upload/gmail/v1/users/me/drafts/send",
            "/upload/gmail/v1/users/me/messages/send",
            "/gmail/v1/users/me/messages",
            "/gmail/v1/users/me/messages/import",
            "/gmail/v1/users/me/settings/sendAs",
            "/gmail/v1/users/me/settings/forwardingAddresses",
            "/gmail/v1/users/u@example.com/drafts",
            "/gmail/v1/users/me/drafts?uploadType=multipart",
            "/batch",
        ] {
            refused("POST", format!("{GMAIL}{path}"), message);
            // the same paths on the legacy host
            refused("POST", format!("{WWW}{path}"), message);
        }
        refused("POST", format!("{WWW}/batch/gmail/v1"), Some("--b"));
        // a draft is created, never changed or removed (ADR-011 §12.1)
        for method in ["PUT", "PATCH", "DELETE"] {
            refused(
                method,
                format!("{GMAIL}/gmail/v1/users/me/drafts/r123"),
                message,
            );
            refused(
                method,
                format!("{GMAIL}/gmail/v1/users/me/messages/m123"),
                None,
            );
        }
        // no guests, by any route
        let events = format!("{WWW}/calendar/v3/calendars/primary/events");
        refused("POST", events.clone(), guests);
        refused("POST", format!("{events}?sendUpdates=all"), event);
        refused("PATCH", format!("{WWW}{own}"), guests);
        refused("PUT", format!("{WWW}{own}"), event);
        for path in [
            "/calendar/v3/calendars/primary/events/quickAdd",
            "/calendar/v3/calendars/primary/events/import",
            "/calendar/v3/calendars/primary/events/baodraft0a1b2c/move",
            "/calendar/v3/calendars/primary/acl",
            "/calendar/v3/calendars",
        ] {
            refused("POST", format!("{WWW}{path}"), event);
        }
        // an event bao did not make stays as it is
        let theirs = format!("{WWW}/calendar/v3/calendars/primary/events/abc123");
        refused("PATCH", theirs.clone(), event);
        refused("DELETE", theirs, None);
        refused(
            "DELETE",
            format!("{WWW}/calendar/v3/calendars/primary"),
            None,
        );
        // the rest of the family stays read-only
        refused("POST", format!("{WWW}/drive/v3/files"), event);
        refused(
            "POST",
            "https://sheets.googleapis.com/v4/spreadsheets/abc/values/A1:append".to_string(),
            event,
        );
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
