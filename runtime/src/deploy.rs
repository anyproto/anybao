//! Deploy tool — the generic program/skill publisher (plan §4). Reads
//! a source dir and writes to a TARGET space (the agent overlay, a std
//! overlay, any package space). Hash-gated: unchanged programs skip
//! all writes.
//!
//! A source dir may also hold `oauth-clients/<provider>.json`: the
//! OAuth client of a connectors space, one `oauth_client` object per
//! provider (ADR-011 §3a). Such a folder is never in git.
//!
//! Program storage (ADR-010 §5/§6): a `program`-typed object per
//! program — `program` is a harness-declared USER type that deploy
//! ensures per target space (`program_schema`, xKey `program`) —
//! source in `program_source`/"main"/{code} — docs live in the
//! source's docstrings, there are no doc datasets. Deploy DERIVES the cached
//! properties from a static source scan (ADR-010 §4): `summary` = the
//! module docstring's first line; `any_tool` = the source declares
//! `__any_tool__ = True`, validated to carry the tool shape (docstring
//! within budget + ≥1 public `@span`-tagged def). The source also
//! states the collections the program is filed under
//! (`__any_collections__`, ADR-010 §4a); deploy ensures them, files
//! the program and writes the member values. A program is
//! `<name>@<version>` (filename `name@vN.py` or `name@vN/program.py`).
//! Optional capability manifest (sidecar `name@vN.manifest.json`) is
//! stored in `program_manifest`/"main" and mixed into the fingerprint —
//! manifest = request, grants bind to the content hash (00-plan
//! "Capabilities & trust").

// the ported surface IS the contract; the bin grows into it
#![allow(dead_code)]

use crate::anyapi::{AnyError, Client};
use crate::program_schema::{
    collection_decl, ProgramCollections, ProgramSchema, KIND_XKEYS, PROGRAM_COLLECTIONS,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::fmt;
use std::fmt::Write as _;
use std::path::Path;

/// Python-truthiness of a JSON value (`if manifest:`) — the manifest is
/// only mixed into the fingerprint when truthy, keeping no-manifest
/// fingerprints identical to the pre-manifest era.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// `json.dumps(v, sort_keys=True, separators=(",", ":"))` — byte-exact,
/// including ensure_ascii's \uXXXX escapes (surrogate pairs for astral
/// chars). serde_json's Map is a BTreeMap, so keys are already sorted.
fn python_canonical_json(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => out.push_str(&n.to_string()),
        Value::String(s) => python_json_string(s, out),
        Value::Array(a) => {
            out.push('[');
            for (i, item) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                python_canonical_json(item, out);
            }
            out.push(']');
        }
        Value::Object(o) => {
            out.push('{');
            for (i, (k, item)) in o.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                python_json_string(k, out);
                out.push(':');
                python_canonical_json(item, out);
            }
            out.push('}');
        }
    }
}

fn python_json_string(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\u{20}'..='\u{7e}' => out.push(c),
            _ => {
                let cp = c as u32;
                if cp < 0x10000 {
                    let _ = write!(out, "\\u{cp:04x}");
                } else {
                    // ensure_ascii encodes astral chars as surrogate pairs
                    let v = cp - 0x10000;
                    let _ = write!(
                        out,
                        "\\u{:04x}\\u{:04x}",
                        0xd800 + (v >> 10),
                        0xdc00 + (v & 0x3ff)
                    );
                }
            }
        }
    }
    out.push('"');
}

// --- static source scan (ADR-010 §4): a convention check, not a parser ---

/// The module docstring: the source's first statement when it is a
/// string literal (shebang/encoding/comment/blank lines skipped).
/// Triple- or single-quoted; the quotes are stripped.
pub fn module_docstring(code: &str) -> Option<String> {
    let mut rest = code;
    loop {
        let line_end = rest.find('\n').map(|i| i + 1).unwrap_or(rest.len());
        let line = rest[..line_end].trim();
        if line.is_empty() || line.starts_with('#') {
            if line_end == rest.len() {
                return None;
            }
            rest = &rest[line_end..];
            continue;
        }
        break;
    }
    for q in ["\"\"\"", "'''", "\"", "'"] {
        if let Some(body) = rest.trim_start().strip_prefix(q) {
            let end = body.find(q)?;
            return Some(body[..end].to_string());
        }
    }
    None
}

/// First non-empty docstring line, trimmed — the cached one-liner.
pub fn summary_of(docstring: &str) -> String {
    docstring
        .lines()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("")
        .trim()
        .to_string()
}

/// The source declares itself an agent tool (ADR-010 §4).
/// The refs a module declares it sends (ADR-021 §8.1): a module-level
/// `__any_credentials__ = [{"ref", "about": {"label", "hosts", "help"?,
/// "note"?}, "grants"?}]` (`grants`: ADR-036 §1, managed refs only)
/// written as a JSON literal (double quotes, no trailing
/// comma — Python reads it, and so does this scanner without a Python).
/// Ok(vec![]) when the module declares nothing; Err names the fix.
/// `local.key.*` is the open namespace and is never declared.
pub fn declared_credentials(code: &str) -> anyhow::Result<Vec<Value>> {
    const MARKER: &str = "__any_credentials__";
    let mut lines = code.lines();
    let Some(first) = lines.find(|l| l.starts_with(MARKER)) else {
        return Ok(vec![]);
    };
    let Some(rest) = first[MARKER.len()..].trim_start().strip_prefix('=') else {
        anyhow::bail!("{MARKER} must be assigned a JSON list literal (ADR-021 §8.1)");
    };
    // accumulate the literal until brackets balance — strings skipped,
    // trailing Python comments (`# noqa: E501` on a long note) dropped
    let (mut text, mut depth) = strip_comment(rest.trim_start(), 0);
    while depth > 0 {
        let Some(line) = lines.next() else {
            anyhow::bail!("{MARKER}: unbalanced brackets — the list literal never closes");
        };
        let (code, d) = strip_comment(line, depth);
        text.push('\n');
        text.push_str(&code);
        depth = d;
    }
    let parsed: Value = serde_json::from_str(text.trim()).map_err(|e| {
        anyhow::anyhow!(
            "{MARKER} must be a JSON literal — double-quoted strings, no trailing \
             comma, true/false/null, no names or concatenation ({e}; ADR-021 §8.1)"
        )
    })?;
    let Some(entries) = parsed.as_array() else {
        anyhow::bail!("{MARKER} must be a list of {{\"ref\", \"about\"}} objects");
    };
    for (i, e) in entries.iter().enumerate() {
        let r = e.get("ref").and_then(Value::as_str).unwrap_or("");
        if r.is_empty() {
            anyhow::bail!("{MARKER}[{i}]: \"ref\" is required (a dotted credential ref)");
        }
        if r.starts_with(LOCAL_KEY_PREFIX) {
            anyhow::bail!(
                "{MARKER}[{i}]: {r:?} — `{LOCAL_KEY_PREFIX}*` is the open namespace and is \
                 never declared (ADR-021 §8.1)"
            );
        }
        let about = e
            .get("about")
            .and_then(Value::as_object)
            .ok_or_else(|| anyhow::anyhow!("{MARKER}[{i}] ({r}): \"about\" object is required"))?;
        if about
            .get("label")
            .and_then(Value::as_str)
            .is_none_or(str::is_empty)
        {
            anyhow::bail!("{MARKER}[{i}] ({r}): about.label is required");
        }
        let hosts = about.get("hosts").and_then(Value::as_array);
        let ok = hosts.is_some_and(|h| {
            !h.is_empty()
                && h.iter()
                    .all(|x| x.as_str().is_some_and(|s| !s.trim().is_empty()))
        });
        if !ok {
            anyhow::bail!(
                "{MARKER}[{i}] ({r}): about.hosts must be a non-empty list of host[:port] \
                 strings — the only destinations the secret is ever sent to (ADR-021 §7)"
            );
        }
        for k in ["help", "note"] {
            if about.get(k).is_some_and(|v| !v.is_string()) {
                anyhow::bail!("{MARKER}[{i}] ({r}): about.{k} must be a string");
            }
        }
        // ADR-036 §1: the grants of a managed ref, a sibling of `about`
        if let Some(grants) = e.get("grants") {
            if !r.starts_with(crate::oauth::OAUTH_REF_PREFIX) {
                anyhow::bail!(
                    "{MARKER}[{i}] ({r}): \"grants\" belongs to a managed ref \
                     (`{}*`, ADR-036 §1)",
                    crate::oauth::OAUTH_REF_PREFIX
                );
            }
            let hosts: Vec<String> = hosts
                .into_iter()
                .flatten()
                .filter_map(|h| h.as_str().map(str::to_string))
                .collect();
            crate::admit::parse_grants(&hosts, grants)
                .map_err(|m| anyhow::anyhow!("{MARKER}[{i}] ({r}): {m} (ADR-036)"))?;
        }
    }
    Ok(entries.clone())
}

/// The open credential namespace (ADR-021 §8.1).
pub const LOCAL_KEY_PREFIX: &str = "local.key.";

/// One line of the literal without its trailing Python comment, and
/// the bracket depth after it (from `depth`); string contents, with
/// escapes, count for neither.
fn strip_comment(line: &str, mut depth: i32) -> (String, i32) {
    let mut in_str = false;
    let mut escape = false;
    let mut out = String::with_capacity(line.len());
    for c in line.chars() {
        if in_str {
            if escape {
                escape = false;
            } else if c == '\\' {
                escape = true;
            } else if c == '"' {
                in_str = false;
            }
            out.push(c);
            continue;
        }
        match c {
            '"' => in_str = true,
            '[' | '{' => depth += 1,
            ']' | '}' => depth -= 1,
            '#' => break,
            _ => {}
        }
        out.push(c);
    }
    (out, depth)
}

pub fn has_any_tool_marker(code: &str) -> bool {
    code.lines()
        .any(|l| l.trim_start().starts_with("__any_tool__ = True"))
}

const COLLECTIONS_MARKER: &str = "__any_collections__";
/// The marker ADR-010 §4a replaced; a source that still has it is
/// refused, so that no label is lost without a word.
const CATEGORY_MARKER: &str = "__any_category__";

/// `True` / `False` outside a string become the JSON booleans: the
/// literal is Python that the kernel executes, and JSON for this scan.
fn python_bools_to_json(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let (mut in_str, mut escape) = (false, false);
    let mut word = String::new();
    let flush = |word: &mut String, out: &mut String| {
        match word.as_str() {
            "True" => out.push_str("true"),
            "False" => out.push_str("false"),
            // JSON's own words are names the kernel does not have:
            // keep them out of the parse, so the error says so
            "true" | "false" | "null" => {
                out.push('?');
                out.push_str(word);
            }
            w => out.push_str(w),
        }
        word.clear();
    };
    for c in text.chars() {
        if in_str {
            if escape {
                escape = false;
            } else if c == '\\' {
                escape = true;
            } else if c == '"' {
                in_str = false;
            }
            out.push(c);
        } else if c.is_ascii_alphanumeric() || c == '_' {
            word.push(c);
        } else {
            flush(&mut word, &mut out);
            in_str = c == '"';
            out.push(c);
        }
    }
    flush(&mut word, &mut out);
    out
}

/// The collections a module states (ADR-010 §4a): a module-level
/// `__any_collections__ = {"<collection>": {"<property>": value}}`,
/// a JSON object literal in which `True` / `False` are the booleans.
/// The set of collections and properties is closed
/// (`PROGRAM_COLLECTIONS`). → the object, `{}` when the module states
/// nothing; Err names the fix. A collection is a label for clients,
/// never a behavior switch.
pub fn declared_collections(code: &str) -> anyhow::Result<Value> {
    const MARKER: &str = COLLECTIONS_MARKER;
    if code.lines().any(|l| l.starts_with(CATEGORY_MARKER)) {
        anyhow::bail!(
            "{CATEGORY_MARKER} is gone — state the collections instead, e.g. \
             `{MARKER} = {{\"plugin\": {{\"name\": \"brain\"}}}}` (ADR-010 §4a)"
        );
    }
    let mut lines = code.lines();
    let Some(first) = lines.find(|l| l.starts_with(MARKER)) else {
        return Ok(json!({}));
    };
    let Some(rest) = first[MARKER.len()..].trim_start().strip_prefix('=') else {
        anyhow::bail!("{MARKER} must be assigned a JSON object literal (ADR-010 §4a)");
    };
    let (mut text, mut depth) = strip_comment(rest.trim_start(), 0);
    while depth > 0 {
        let Some(line) = lines.next() else {
            anyhow::bail!("{MARKER}: unbalanced brackets — the object literal never closes");
        };
        let (code, d) = strip_comment(line, depth);
        text.push('\n');
        text.push_str(&code);
        depth = d;
    }
    let parsed: Value = serde_json::from_str(&python_bools_to_json(text.trim())).map_err(|e| {
        anyhow::anyhow!(
            "{MARKER} must be a JSON object literal — double-quoted strings, no trailing \
             comma, True/False for booleans ({e}; ADR-010 §4a)"
        )
    })?;
    let Some(named) = parsed.as_object() else {
        anyhow::bail!(
            "{MARKER} must be an object: {{\"<collection>\": {{\"<property>\": value}}}}"
        );
    };
    let set = || {
        PROGRAM_COLLECTIONS
            .iter()
            .map(|d| d.xkey)
            .collect::<Vec<_>>()
            .join(", ")
    };
    for (xkey, values) in named {
        let Some(decl) = collection_decl(xkey) else {
            anyhow::bail!(
                "{MARKER}: {xkey:?} is not a program collection — the set is {} (ADR-010 §4a)",
                set()
            );
        };
        let Some(values) = values.as_object() else {
            anyhow::bail!("{MARKER}: {xkey:?} takes an object of its properties, `{{}}` for none");
        };
        for (pkey, v) in values {
            let Some((_, _, kind)) = decl.props.iter().find(|(k, _, _)| k == pkey) else {
                let known: Vec<&str> = decl.props.iter().map(|(k, _, _)| *k).collect();
                anyhow::bail!(
                    "{MARKER}: {xkey:?} has no property {pkey:?} — {} (ADR-010 §4a)",
                    if known.is_empty() {
                        "it has none".to_string()
                    } else {
                        format!("it has {}", known.join(", "))
                    }
                );
            };
            let ok = match *kind {
                "string" => v.is_string(),
                "boolean" => v.is_boolean(),
                "number" => v.is_number(),
                _ => false,
            };
            if !ok {
                anyhow::bail!("{MARKER}: {xkey}.{pkey} takes a {kind}, not {v}");
            }
        }
    }
    if KIND_XKEYS.iter().all(|k| named.contains_key(*k)) {
        anyhow::bail!(
            "{MARKER}: a program is a {} or a {}, not both (ADR-010 §4a)",
            KIND_XKEYS[0],
            KIND_XKEYS[1]
        );
    }
    Ok(parsed)
}

/// ≥1 `@span(...)`-decorated def whose name is public — any nesting
/// (class methods count). Comments/blank lines between decorator and
/// def are tolerated; any other statement resets the pending state.
pub fn has_public_span_def(code: &str) -> bool {
    let mut pending = false;
    for line in code.lines() {
        let t = line.trim_start();
        if t.starts_with("@span(") {
            pending = true;
        } else if t.starts_with('@') || t.starts_with('#') || t.is_empty() {
            // another decorator / comment / blank: keep the pending span
        } else if let Some(rest) = t.strip_prefix("def ") {
            if pending && !rest.starts_with('_') {
                return true;
            }
            pending = false;
        } else {
            pending = false;
        }
    }
    false
}

/// ADR-010 §1 hard caps for a tool's module docstring.
const SUMMARY_MAX_CHARS: usize = 80;
const DOCSTRING_MAX_LINES: usize = 12;
const DOCSTRING_MAX_CHARS: usize = 800;

/// Fingerprint over code + the derived properties + manifest. The
/// derived values are hashed too so a derivation-logic change (new
/// scan rules) re-deploys even when the code bytes are identical.
pub fn fingerprint(
    code: &str,
    summary: &str,
    any_tool: bool,
    collections: &Value,
    manifest: &Value,
) -> String {
    let mut h = Sha256::new();
    h.update(code.as_bytes());
    h.update(b"\x00s\x00");
    h.update(summary.as_bytes());
    h.update(b"\x00t\x00");
    h.update(if any_tool { b"1" } else { b"0" });
    // only a program that is filed somewhere mixes it in, so the
    // fingerprint of every other program stays what it was
    if truthy(collections) {
        h.update(b"\x00col\x00");
        let mut canon = String::new();
        python_canonical_json(collections, &mut canon);
        h.update(canon.as_bytes());
    }
    if truthy(manifest) {
        h.update(b"\x00man\x00");
        let mut canon = String::new();
        python_canonical_json(manifest, &mut canon);
        h.update(canon.as_bytes());
    }
    hex::encode(h.finalize())
}

#[derive(Debug, Clone)]
pub struct ProgramSource {
    pub name: String,
    pub version: String,
    pub code: String,
    /// optional capability manifest sidecar (CapBAC request half):
    /// {"capabilities": [...], "publisher": ..., "attestation": {...}?}
    pub manifest: Value,
    /// the program's picture (ADR-034 §2): its own `icon.*`, else the
    /// repo's; None = the program object carries no picture
    pub icon: Option<ProgramIcon>,
}

/// An inline file (any doc 17) rides in the synced row itself — no
/// file node, no backup wait. A picture must fit: under this size.
pub const ICON_MAX_BYTES: usize = 4095;

/// The extensions an icon file may have, with their media types.
const ICON_TYPES: [(&str, &str); 3] = [
    ("png", "image/png"),
    ("svg", "image/svg+xml"),
    ("webp", "image/webp"),
];

/// A program's picture: a small image attached to the program object
/// and set as its `any.icon`, so every client shows the program the
/// way it shows any object (ADR-034 §2 — a run's steps name their
/// program by link).
#[derive(Debug, Clone, PartialEq)]
pub struct ProgramIcon {
    pub ext: String,
    pub bytes: Vec<u8>,
}

impl ProgramIcon {
    /// `<dir>/<stem>.{png,svg,webp}`, the first that exists.
    fn load(dir: &Path, stem: &str) -> anyhow::Result<Option<Self>> {
        for (ext, _) in ICON_TYPES {
            let path = dir.join(format!("{stem}.{ext}"));
            if path.is_file() {
                return Ok(Some(ProgramIcon {
                    ext: ext.to_string(),
                    bytes: std::fs::read(&path)?,
                }));
            }
        }
        Ok(None)
    }

    /// The attached file's name carries the content hash: the name on
    /// the object's current picture says if it is this one (a FileInfo
    /// has no hash to compare).
    pub fn file_name(&self) -> String {
        let hash = hex::encode(Sha256::digest(&self.bytes));
        format!("icon-{}.{}", &hash[..16], self.ext)
    }

    fn mime(&self) -> &'static str {
        ICON_TYPES
            .iter()
            .find(|(ext, _)| *ext == self.ext)
            .map_or("application/octet-stream", |(_, mime)| mime)
    }
}

impl ProgramSource {
    pub fn new(name: &str, version: &str, code: &str) -> Self {
        ProgramSource {
            name: name.to_string(),
            version: version.to_string(),
            code: code.to_string(),
            manifest: json!({}),
            icon: None,
        }
    }

    pub fn with_icon(mut self, ext: &str, bytes: &[u8]) -> Self {
        self.icon = Some(ProgramIcon {
            ext: ext.to_string(),
            bytes: bytes.to_vec(),
        });
        self
    }

    pub fn with_manifest(mut self, manifest: Value) -> Self {
        self.manifest = manifest;
        self
    }

    pub fn spec(&self) -> String {
        format!("{}@{}", self.name, self.version)
    }

    pub fn summary(&self) -> String {
        module_docstring(&self.code)
            .map(|d| summary_of(&d))
            .unwrap_or_default()
    }

    pub fn any_tool(&self) -> bool {
        has_any_tool_marker(&self.code)
    }

    /// The collections the source states, `{}` when none (a bad
    /// declaration is `validate()`'s to refuse).
    pub fn collections(&self) -> Value {
        declared_collections(&self.code).unwrap_or_else(|_| json!({}))
    }

    /// The `credentials` property value: the declared list as JSON text
    /// (`"[]"` when none) — what serve reads into the declared table.
    pub fn credentials_json(&self) -> String {
        let list = declared_credentials(&self.code).unwrap_or_default();
        serde_json::to_string(&Value::Array(list)).unwrap_or_else(|_| "[]".into())
    }

    /// ADR-010 §4: a program marked `__any_tool__ = True` must carry
    /// the tool shape — module docstring within §1's caps and ≥1
    /// public `@span`-tagged def. Errors say what to fix.
    pub fn validate(&self) -> anyhow::Result<()> {
        let spec = self.spec();
        // ADR-021 §8.1: a declared credential is validated for every
        // program, tool or not — a bad declaration never reaches a space
        declared_credentials(&self.code).map_err(|e| anyhow::anyhow!("{spec}: {e}"))?;
        declared_collections(&self.code).map_err(|e| anyhow::anyhow!("{spec}: {e}"))?;
        if let Some(icon) = &self.icon {
            if icon.bytes.len() > ICON_MAX_BYTES {
                anyhow::bail!(
                    "{spec}: icon.{} is {} bytes — a program picture is an inline file, \
                     at most {ICON_MAX_BYTES} bytes (48 px is enough)",
                    icon.ext,
                    icon.bytes.len()
                );
            }
        }
        if !self.any_tool() {
            return Ok(());
        }
        let Some(doc) = module_docstring(&self.code) else {
            anyhow::bail!(
                "{spec} declares __any_tool__ but has no module docstring — \
                 write a short one (first line = the one-liner, ADR-010 §1)"
            );
        };
        let summary = summary_of(&doc);
        if summary.is_empty() {
            anyhow::bail!("{spec}: module docstring has no content (ADR-010 §1)");
        }
        if summary.chars().count() > SUMMARY_MAX_CHARS {
            anyhow::bail!(
                "{spec}: docstring first line is {} chars — the one-liner \
                 caps at {SUMMARY_MAX_CHARS} (ADR-010 §1)",
                summary.chars().count()
            );
        }
        let lines = doc.trim().lines().count();
        if lines > DOCSTRING_MAX_LINES || doc.chars().count() > DOCSTRING_MAX_CHARS {
            anyhow::bail!(
                "{spec}: module docstring is {lines} lines / {} chars — it is \
                 standing prompt, cap {DOCSTRING_MAX_LINES} lines / \
                 {DOCSTRING_MAX_CHARS} chars (ADR-010 §1; move depth into \
                 method docstrings)",
                doc.chars().count()
            );
        }
        if !has_public_span_def(&self.code) {
            anyhow::bail!(
                "{spec} declares __any_tool__ but no public @span-tagged def — \
                 span every tool method (ADR-010 §1)"
            );
        }
        Ok(())
    }

    pub fn fingerprint(&self) -> String {
        fingerprint(
            &self.code,
            &self.summary(),
            self.any_tool(),
            &self.collections(),
            &self.manifest,
        )
    }
}

/// `^(.+)@(v\d+)$` over the file stem → (name, version).
fn parse_name_version(stem: &str) -> Option<(&str, &str)> {
    let at = stem.rfind('@')?;
    let (name, version) = (&stem[..at], &stem[at + 1..]);
    let digits = version.strip_prefix('v')?;
    if name.is_empty() || digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    Some((name, version))
}

/// Read program sources from `src_dir`. Two layouts, mixed freely:
///   - **flat**: `<name>@vN.py` (+ optional `<name>@vN.manifest.json`,
///     `<name>@vN.icon.png`).
///   - **folder**: `<name>@vN/` holding `program.py` + optional
///     `manifest.json` and `icon.png`. Anything else in the folder
///     (tests, fixtures) is ignored.
///
/// A program with no picture of its own takes the repo's: `icon.png`
/// beside the programs dir (`.svg` and `.webp` work the same).
///
/// Docs are the source's docstrings (ADR-010 §1) — there are no doc
/// sidecar files.
pub fn load_programs(src_dir: &Path) -> anyhow::Result<Vec<ProgramSource>> {
    let mut paths: Vec<std::path::PathBuf> = std::fs::read_dir(src_dir)?
        .filter_map(|e| e.ok().map(|e| e.path()))
        .collect();
    paths.sort();
    let repo_icon = match src_dir.parent() {
        Some(repo) => ProgramIcon::load(repo, "icon")?,
        None => None,
    };
    let mut out = Vec::new();
    for p in paths {
        let src = if p.is_dir() {
            load_program_dir(&p)?
        } else if p.extension().and_then(|e| e.to_str()) == Some("py") {
            load_flat_program(&p)?
        } else {
            None
        };
        if let Some(mut src) = src {
            if src.icon.is_none() {
                src.icon = repo_icon.clone();
            }
            out.push(src);
        }
    }
    Ok(out)
}

fn read_opt(p: &Path) -> anyhow::Result<String> {
    Ok(if p.exists() {
        std::fs::read_to_string(p)?
    } else {
        String::new()
    })
}

fn load_flat_program(py: &Path) -> anyhow::Result<Option<ProgramSource>> {
    let stem = py.file_stem().and_then(|s| s.to_str()).unwrap_or("");
    let Some((name, version)) = parse_name_version(stem) else {
        return Ok(None);
    };
    let mf = py.with_extension("manifest.json");
    Ok(Some(ProgramSource {
        name: name.to_string(),
        version: version.to_string(),
        code: std::fs::read_to_string(py)?,
        manifest: load_manifest(&mf)?,
        icon: ProgramIcon::load(
            py.parent().unwrap_or(Path::new(".")),
            &format!("{stem}.icon"),
        )?,
    }))
}

fn load_program_dir(dir: &Path) -> anyhow::Result<Option<ProgramSource>> {
    let stem = dir.file_name().and_then(|s| s.to_str()).unwrap_or("");
    let Some((name, version)) = parse_name_version(stem) else {
        return Ok(None); // not a program folder (e.g. a shared helper dir)
    };
    let code_path = dir.join("program.py");
    if !code_path.exists() {
        return Ok(None);
    }
    Ok(Some(ProgramSource {
        name: name.to_string(),
        version: version.to_string(),
        code: std::fs::read_to_string(&code_path)?,
        manifest: load_manifest(&dir.join("manifest.json"))?,
        icon: ProgramIcon::load(dir, "icon")?,
    }))
}

fn load_manifest(p: &Path) -> anyhow::Result<Value> {
    Ok(if p.exists() {
        serde_json::from_str(&std::fs::read_to_string(p)?)?
    } else {
        json!({})
    })
}

/// Published overlay versions never mutate — edits bump `name@vN`.
#[derive(Debug)]
pub struct FrozenVersionError(pub String);

impl fmt::Display for FrozenVersionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{} is published in a frozen overlay — bump the version",
            self.0
        )
    }
}

impl std::error::Error for FrozenVersionError {}

pub struct Deployer<'a> {
    client: &'a Client,
    space: String,
    frozen: bool,
    /// the target space's ensured `program` schema (lazy, once)
    schema: RefCell<Option<ProgramSchema>>,
    /// the program collections the target space has (lazy; a named
    /// one is ensured on the first program that names it)
    collections: RefCell<Option<ProgramCollections>>,
}

impl<'a> Deployer<'a> {
    pub fn new(client: &'a Client, space: &str) -> Self {
        Deployer {
            client,
            space: space.to_string(),
            frozen: false,
            schema: RefCell::new(None),
            collections: RefCell::new(None),
        }
    }

    /// The target space's `program` schema, ensured once per deployer
    /// (type + properties + the two datasets — ADR-010 §5).
    fn schema(&self) -> anyhow::Result<ProgramSchema> {
        if self.schema.borrow().is_none() {
            *self.schema.borrow_mut() = Some(ProgramSchema::ensure(self.client, &self.space)?);
        }
        Ok(self.schema.borrow().clone().expect("ensured above"))
    }

    /// The program collections the target space has (ADR-010 §4a),
    /// looked up once; nothing is created here.
    fn collections(&self) -> anyhow::Result<ProgramCollections> {
        if self.collections.borrow().is_none() {
            *self.collections.borrow_mut() =
                Some(ProgramCollections::lookup(self.client, &self.space)?);
        }
        Ok(self.collections.borrow().clone().expect("looked up above"))
    }

    /// Ensure the collections a source names, BEFORE the program is
    /// written: a handle that a type of the space holds refuses the
    /// whole write (ADR-010 §4a).
    fn ensure_collections(&self, declared: &Value) -> anyhow::Result<()> {
        let mut colls = self.collections()?;
        for xkey in declared.as_object().into_iter().flat_map(|o| o.keys()) {
            colls
                .ensure(self.client, &self.space, xkey)
                .map_err(|e| anyhow::anyhow!("space {}: {e}", self.space))?;
        }
        *self.collections.borrow_mut() = Some(colls);
        Ok(())
    }

    /// Make the object's membership and values in the program
    /// collections what the source states (ADR-010 §4a): file each
    /// named collection, write the stated values, clear the others,
    /// unfile the collections of the set that the source does not
    /// name. `row` is the object as it was before this deploy.
    fn sync_collections(
        &self,
        oid: &str,
        row: Option<&Value>,
        declared: &Value,
    ) -> anyhow::Result<()> {
        let colls = self.collections()?;
        let held = row.map(|r| colls.read(r)).unwrap_or_else(|| json!({}));
        for decl in &PROGRAM_COLLECTIONS {
            let Some(coll) = colls.get(decl.xkey) else {
                continue; // the space has none and no program names it
            };
            let Some(values) = declared.get(decl.xkey).and_then(Value::as_object) else {
                if held.get(decl.xkey).is_some() {
                    self.client.file_object(&self.space, oid, &coll.id, false)?;
                }
                continue;
            };
            if held.get(decl.xkey).is_none() {
                self.client.file_object(&self.space, oid, &coll.id, true)?;
            }
            let mut patch = serde_json::Map::new();
            for (pkey, v) in values {
                if let Some(pid) = coll.prop(pkey) {
                    patch.insert(pid.to_string(), v.clone());
                }
            }
            if !patch.is_empty() {
                self.client
                    .set_properties(&self.space, oid, &coll.id, &Value::Object(patch))?;
            }
            // a value the source no longer states — also one that an
            // earlier filing left behind — must not stay in force
            for (pkey, pid) in coll.prop_xkeys() {
                let stored = row.and_then(|r| r.get(&coll.id)).and_then(|g| g.get(pid));
                if values.contains_key(pkey) || matches!(stored, None | Some(Value::Null)) {
                    continue;
                }
                self.client.modify(
                    &self.space,
                    &json!({
                        "objectId": oid, "dataset": "objects",
                        "records": [{"id": oid, "upsert": false, "ops": [
                            {"type": "$unset", "path": format!("{}.{pid}", coll.id)}]}]}),
                )?;
            }
        }
        Ok(())
    }

    pub fn frozen(mut self, frozen: bool) -> Self {
        self.frozen = frozen;
        self
    }

    /// Existing program object by name+version: (id, its row) — the
    /// row's properties and collections feed the in-space fingerprint.
    fn find_program(&self, name: &str, version: &str) -> anyhow::Result<Option<(String, Value)>> {
        let s = self.schema()?;
        let recs = self.client.query_objects(
            &self.space,
            &json!({"filter": {s.path("name"): name, s.path("version"): version},
                    "limit": 1}),
        )?;
        Ok(recs
            .first()
            .and_then(|r| r["id"].as_str().map(|id| (id.to_string(), r.clone()))))
    }

    fn in_space_fingerprint(&self, object_id: &str, row: &Value) -> anyhow::Result<Option<String>> {
        let s = self.schema()?;
        let props = &s.read(row);
        let src = self
            .client
            .query(&self.space, object_id, &s.source, &json!({}))?;
        let Some(main) = src.first() else {
            return Ok(None);
        };
        let code = main["code"].as_str().unwrap_or("");
        let summary = props["summary"].as_str().unwrap_or("");
        let any_tool = props["any_tool"].as_bool().unwrap_or(false);
        let collections = self.collections()?.read(row);
        let man_recs = self
            .client
            .query(&self.space, object_id, &s.manifest, &json!({}))?;
        let manifest = man_recs
            .first()
            .and_then(|r| r.get("manifest"))
            .cloned()
            .unwrap_or(json!({}));
        Ok(Some(fingerprint(
            code,
            summary,
            any_tool,
            &collections,
            &manifest,
        )))
    }

    /// Create-or-update one program. Returns "created" | "updated" |
    /// "unchanged" (hash-gated). Validates the ADR-010 §1/§4 tool
    /// contract before any write.
    pub fn deploy_one(&self, p: &ProgramSource) -> anyhow::Result<&'static str> {
        p.validate()?;
        let (oid, status) = self.deploy_source(p)?;
        // the picture is gated on its own: a program whose code did
        // not change still gets a new or changed picture, and a frozen
        // version too — a picture is not the program
        let pictured = match &p.icon {
            Some(icon) => self.ensure_icon(&oid, icon)?,
            None => false,
        };
        Ok(if status == "unchanged" && pictured {
            "updated"
        } else {
            status
        })
    }

    /// Attach `icon` to the program object and set it as the object's
    /// `any.icon`, unless the object's picture is already this file
    /// (its name carries the content hash). Returns true on a write.
    /// A replaced picture's file stays attached: it is under 4 KiB and
    /// a client on an older row still resolves it.
    fn ensure_icon(&self, oid: &str, icon: &ProgramIcon) -> anyhow::Result<bool> {
        let want = icon.file_name();
        let rows = self
            .client
            .query_objects(&self.space, &json!({"filter": {"id": oid}, "limit": 1}))?;
        let current = rows
            .first()
            .and_then(|r| r["any"]["icon"].as_str())
            .unwrap_or("");
        let prefix = format!("any://f/{}/", self.space);
        if let Some(file_id) = current.strip_prefix(&prefix) {
            if let Ok(info) = self.client.file_info(&self.space, file_id) {
                if info["name"] == want.as_str() {
                    return Ok(false);
                }
            }
        }
        let info = self
            .client
            .attach_file_as(&self.space, oid, &want, &icon.bytes, icon.mime())?;
        let file_id = info["fileId"]
            .as_str()
            .ok_or_else(|| anyhow::anyhow!("attach reply has no fileId: {info}"))?;
        self.client.set_properties(
            &self.space,
            oid,
            "any",
            &json!({"icon": format!("{prefix}{file_id}")}),
        )?;
        Ok(true)
    }

    /// Create-or-update the program's source, manifest and properties
    /// → (object id, status).
    fn deploy_source(&self, p: &ProgramSource) -> anyhow::Result<(String, &'static str)> {
        let found = self.find_program(&p.name, &p.version)?;
        if let Some((ref existing, ref row)) = found {
            if self.in_space_fingerprint(existing, row)?.as_deref()
                == Some(p.fingerprint().as_str())
            {
                return Ok((existing.clone(), "unchanged"));
            }
            if self.frozen {
                return Err(FrozenVersionError(p.spec()).into());
            }
        }

        let (any_tool, summary) = (p.any_tool(), p.summary());
        let (credentials, collections) = (p.credentials_json(), p.collections());
        let s = self.schema()?;
        self.ensure_collections(&collections)?;
        let before = found.as_ref().map(|(_, row)| row.clone());
        let (oid, status) = match found {
            None => {
                let res = self.client.create_object(
                    &self.space,
                    &json!({
                    "type": s.type_id,
                    "initialProperties": {
                        "any": {"name": p.name},
                        s.type_id.clone(): s.group(&[
                            ("name", json!(p.name)), ("version", json!(p.version)),
                            ("any_tool", json!(any_tool)), ("summary", json!(summary)),
                            ("credentials", json!(credentials))]),
                    }}),
                )?;
                let oid = res["objectId"]
                    .as_str()
                    .ok_or_else(|| anyhow::anyhow!("create_object reply has no objectId: {res}"))?
                    .to_string();
                (oid, "created")
            }
            Some((existing, _)) => {
                self.client.set_properties(
                    &self.space,
                    &existing,
                    &s.type_id,
                    &s.group(&[
                        ("any_tool", json!(any_tool)),
                        ("summary", json!(summary)),
                        ("credentials", json!(credentials)),
                    ]),
                )?;
                (existing, "updated")
            }
        };

        self.client.upsert_record(
            &self.space,
            &oid,
            &s.source,
            "main",
            &json!({"code": p.code}),
        )?;
        if truthy(&p.manifest) {
            self.client.upsert_record(
                &self.space,
                &oid,
                &s.manifest,
                "main",
                &json!({"manifest": p.manifest}),
            )?;
        } else {
            // a program that lost its manifest must not keep a stale one
            // (the in-space fingerprint would never converge)
            self.clear_dataset(&oid, &s.manifest)?;
        }
        self.sync_collections(&oid, before.as_ref(), &collections)?;
        Ok((oid, status))
    }

    fn clear_dataset(&self, oid: &str, dataset: &str) -> Result<(), AnyError> {
        for rec in self.client.query(&self.space, oid, dataset, &json!({}))? {
            self.client.modify(
                &self.space,
                &json!({
                    "objectId": oid, "dataset": dataset,
                    "records": [{"id": rec["id"], "ops": [{"type": "$unset", "path": ""}]}]}),
            )?;
        }
        Ok(())
    }

    /// Deploy every program in a dir. Returns {spec: status}.
    pub fn deploy_dir(&self, src_dir: &Path) -> anyhow::Result<BTreeMap<String, String>> {
        let mut out = BTreeMap::new();
        for p in load_programs(src_dir)? {
            let status = self.deploy_one(&p)?;
            out.insert(p.spec(), status.to_string());
        }
        Ok(out)
    }
}

/// Find-or-create a `type_id`-typed object by `any.name` — the README
/// pattern (the type must exist in the space: a built-in such as
/// `page`, or a declared user type).
///
/// Racing starts (query-then-create, plus index lag right after a
/// create) can leave SEVERAL anchors; with `limit: 1` + first-row pick
/// every restart re-rolled which one a serve followed, silently
/// splitting dataset state across them (seen live 2026-08-12: two
/// `agent-triggers` anchors on prod, the running serve blind to the
/// one carrying all trigger history). These are identity anchors, so
/// the OLDEST wins — (createdAt, id), rows without a createdAt stamp
/// rank oldest — and every caller converges on the same object.
/// Stale duplicates are not deleted here: their datasets may hold
/// records to merge, which is a per-caller decision.
pub fn ensure_typed(c: &Client, space: &str, name: &str, type_id: &str) -> anyhow::Result<String> {
    let rows = c.query_objects(
        space,
        &json!({
        "filter": {"any.name": name, "any.type": type_id}, "limit": 50}),
    )?;
    let winner = rows.iter().min_by_key(|r| {
        let created = instant_ms(&r["createdAt"]).unwrap_or(i64::MIN);
        (created, r["id"].as_str().unwrap_or_default().to_string())
    });
    if let Some(r) = winner {
        return Ok(r["id"].as_str().unwrap_or_default().to_string());
    }
    let created = c.create_object(
        space,
        &json!({
        "type": type_id,
        "initialProperties": {"any": {"name": name}}}),
    )?;
    Ok(created["objectId"].as_str().unwrap_or_default().to_string())
}

/// Unix millis of a server instant `{"$date": "<RFC 3339>" | <millis>}`
/// (ADR-019 §1); a bare number is read as unix seconds (a row an older
/// peer materialized). Anything else → None.
pub fn instant_ms(v: &Value) -> Option<i64> {
    match v {
        Value::Object(o) => match o.get("$date") {
            Some(Value::String(s)) => chrono::DateTime::parse_from_rfc3339(s)
                .ok()
                .map(|d| d.timestamp_millis()),
            Some(Value::Number(n)) => n.as_f64().map(|ms| ms as i64),
            _ => None,
        },
        Value::Number(n) => n.as_f64().map(|s| (s * 1000.0) as i64),
        _ => None,
    }
}

// --- repo deploy — a source folder published to a space (ADR-009 §2) ---

/// The README is a plain document: the built-in `page` gives it its
/// body (ADR-027 §3).
pub const README_TYPE: &str = "page";

/// The overlay's description object, from the source root's README.md.
pub fn deploy_readme(client: &Client, space: &str, content: &str) -> anyhow::Result<&'static str> {
    let oid = ensure_typed(client, space, "README", README_TYPE)?;
    put_body(client, space, &oid, content)
}

/// Write a markdown body → "updated" | "unchanged". The server's block
/// diff decides, never a text compare: the read-back is any's
/// canonical form (a blank line between every two blocks, so lists
/// come back loose), which a hand-written source rarely matches, and
/// a PUT whose diff is empty writes nothing (BOB-119).
fn put_body(
    client: &Client,
    space: &str,
    oid: &str,
    content: &str,
) -> anyhow::Result<&'static str> {
    let res = client.put_markdown(space, oid, content)?;
    let wrote = ["inserted", "updated", "deleted"]
        .iter()
        .any(|k| res[*k].as_array().is_some_and(|a| !a.is_empty()));
    Ok(if wrote { "updated" } else { "unchanged" })
}

#[derive(Debug, Default)]
pub struct RepoSummary {
    pub programs: BTreeMap<String, String>,
    pub skills: BTreeMap<String, String>,
    pub readme: Option<&'static str>,
    /// {provider: status} of `oauth-clients/` (ADR-011 §3a)
    pub oauth_clients: BTreeMap<String, String>,
}

/// Deploy one repo folder: `<src>/programs/`, `<src>/skills/`, a root
/// `README.md` and `<src>/oauth-clients/` (each optional — kinds are
/// the subfolders present).
pub fn deploy_repo(client: &Client, space: &str, src: &Path) -> anyhow::Result<RepoSummary> {
    let mut out = RepoSummary::default();
    let programs = src.join("programs");
    if programs.is_dir() {
        out.programs = Deployer::new(client, space).deploy_dir(&programs)?;
    }
    let skills = src.join("skills");
    if skills.is_dir() {
        out.skills = SkillDeployer::new(client, space).deploy_dir(&skills)?;
    }
    let readme = src.join("README.md");
    if readme.is_file() {
        out.readme = Some(deploy_readme(
            client,
            space,
            &std::fs::read_to_string(&readme)?,
        )?);
    }
    let clients = src.join(OAUTH_CLIENTS_DIR);
    if clients.is_dir() {
        out.oauth_clients = deploy_oauth_clients(client, space, &clients)?;
    }
    Ok(out)
}

// --- OAuth clients — the client of a connectors space (ADR-011 §3a) ---

/// The source subfolder: one `<provider>.json` per provider.
pub const OAUTH_CLIENTS_DIR: &str = "oauth-clients";
/// The type's xKey — the handle `googleAuth@v1` reads the object by.
pub const OAUTH_CLIENT_TYPE: &str = "oauth_client";
/// (xKey, display name) — three strings, none a search target.
const OAUTH_CLIENT_PROPS: [(&str, &str); 3] = [
    ("provider", "Provider"),
    ("client_id", "Client ID"),
    ("client_secret", "Client Secret"),
];

/// One provider's pair, as its file gives it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OauthClientFile {
    pub client_id: String,
    pub client_secret: String,
}

impl OauthClientFile {
    /// The file the Google console downloads for a Desktop client
    /// (`{"installed": {client_id, client_secret, …}}`) or the flat
    /// `{client_id, client_secret}`. A `web` client is refused: bao's
    /// consent runs on a loopback redirect, which only a Desktop
    /// client has.
    pub fn parse(text: &str) -> anyhow::Result<Self> {
        let v: Value = serde_json::from_str(text)?;
        if v.get("web").is_some() {
            anyhow::bail!(
                "a \"web\" OAuth client — create one of type \"Desktop app\" \
                 (its file starts with \"installed\")"
            );
        }
        let pair = v.get("installed").unwrap_or(&v);
        let field = |k: &str| pair.get(k).and_then(Value::as_str).unwrap_or("").trim();
        let client_id = field("client_id");
        if client_id.is_empty() {
            anyhow::bail!("no client_id (expected {{\"installed\": {{…}}}} or a flat object)");
        }
        Ok(OauthClientFile {
            client_id: client_id.to_string(),
            client_secret: field("client_secret").to_string(),
        })
    }
}

/// {provider: pair} from the `<provider>.json` files of a folder. The
/// file stem is the provider name of the managed ref
/// (`connector.oauth.<provider>`): lower-case letters, digits, `_`, `-`.
pub fn load_oauth_clients(dir: &Path) -> anyhow::Result<BTreeMap<String, OauthClientFile>> {
    let mut out = BTreeMap::new();
    for entry in std::fs::read_dir(dir)? {
        let path = entry?.path();
        if path.extension().and_then(|e| e.to_str()) != Some("json") {
            continue;
        }
        let provider = path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or_default()
            .to_string();
        let named = !provider.is_empty()
            && provider
                .chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-');
        if !named {
            anyhow::bail!(
                "{}: the file name is the provider (for example google.json)",
                path.display()
            );
        }
        let pair = OauthClientFile::parse(&std::fs::read_to_string(&path)?)
            .map_err(|e| anyhow::anyhow!("{}: {e}", path.display()))?;
        out.insert(provider, pair);
    }
    Ok(out)
}

/// Ensure the `oauth_client` type and its three properties (only the
/// missing pieces are created) → (type id, xKey → property id).
fn oauth_client_schema(
    client: &Client,
    space: &str,
) -> anyhow::Result<(String, BTreeMap<String, String>)> {
    let tid = match client
        .list_types(space)?
        .into_iter()
        .find(|t| t["xKey"] == OAUTH_CLIENT_TYPE)
    {
        Some(row) => crate::program_schema::listed_type_id(client, space, &row)?,
        None => {
            let res = client.create_type(
                space,
                &json!({"name": "OAuth Client", "xKey": OAUTH_CLIENT_TYPE}),
            )?;
            res["typeId"]
                .as_str()
                .or_else(|| res["id"].as_str())
                .ok_or_else(|| anyhow::anyhow!("create_type reply has no typeId: {res}"))?
                .to_string()
        }
    };
    let mut props = BTreeMap::new();
    for p in client.list_properties(space, &tid)? {
        if let (Some(x), Some(id)) = (p["xKey"].as_str(), p["id"].as_str()) {
            props.insert(x.to_string(), id.to_string());
        }
    }
    for (xkey, name) in OAUTH_CLIENT_PROPS {
        if props.contains_key(xkey) {
            continue;
        }
        let res = client.add_property(
            space,
            &tid,
            &json!({"name": name, "xKey": xkey, "kind": "string",
                    "meta": {"index": "none"}}),
        )?;
        let pid = res["propId"]
            .as_str()
            .ok_or_else(|| anyhow::anyhow!("add_property reply has no propId: {res}"))?;
        props.insert(xkey.to_string(), pid.to_string());
    }
    Ok((tid, props))
}

/// Write each provider's client → {provider: "created" | "updated" |
/// "unchanged"}. One object per provider: with several (hand-made
/// duplicates) the OLDEST is the one written, the same one
/// `googleAuth@v1` reads, so a duplicate cannot take over.
pub fn deploy_oauth_clients(
    client: &Client,
    space: &str,
    dir: &Path,
) -> anyhow::Result<BTreeMap<String, String>> {
    let files = load_oauth_clients(dir)?;
    let mut out = BTreeMap::new();
    if files.is_empty() {
        return Ok(out);
    }
    let (tid, props) = oauth_client_schema(client, space)?;
    let pid = |xkey: &str| props[xkey].clone();
    for (provider, pair) in files {
        let group = json!({
            pid("provider"): provider,
            pid("client_id"): pair.client_id,
            pid("client_secret"): pair.client_secret,
        });
        let rows = client.query_objects(
            space,
            &json!({"filter": {format!("{tid}.{}", pid("provider")): provider}, "limit": 50}),
        )?;
        let oldest = rows.iter().min_by_key(|r| {
            let created = instant_ms(&r["createdAt"]).unwrap_or(i64::MIN);
            (created, r["id"].as_str().unwrap_or_default().to_string())
        });
        let status = match oldest {
            None => {
                client.create_object(
                    space,
                    &json!({"type": tid,
                            "initialProperties": {
                                "any": {"name": format!("{provider} OAuth client")},
                                tid.clone(): group}}),
                )?;
                "created"
            }
            Some(row) if row[&tid] == group => "unchanged",
            Some(row) => {
                let oid = row["id"].as_str().unwrap_or_default();
                client.set_properties(space, oid, &tid, &group)?;
                "updated"
            }
        };
        out.insert(provider, status.to_string());
    }
    Ok(out)
}

// --- skills — the system-prompt components (M4 "skills written fresh") ---

pub const SKILL_TYPE: &str = "agent_skill";

/// {name: markdown} from `<name>.md` files.
pub fn load_skills_dir(path: &Path) -> anyhow::Result<BTreeMap<String, String>> {
    let mut out = BTreeMap::new();
    for entry in std::fs::read_dir(path)? {
        let p = entry?.path();
        if p.extension().and_then(|e| e.to_str()) != Some("md") {
            continue;
        }
        if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
            out.insert(stem.to_string(), std::fs::read_to_string(&p)?);
        }
    }
    Ok(out)
}

/// Ensure the agent_skill type exists WITH its name property and its
/// canonical editor part — the skill's markdown body is held through the
/// type, never attached per object (ADR-027 §3) — and return (typeId,
/// namePropId). Live-caught constraints: a fresh user type has no
/// schema (property writes rejected until one is defined), and
/// raw-client writes key type groups by typeID, not xKey (only
/// builtins have id == xKey). Listed, like `program`: a class with a
/// body a picker may offer (ADR-029 §7).
fn skill_schema(client: &Client, space: &str) -> anyhow::Result<(String, String)> {
    let tid = match client
        .list_types(space)?
        .into_iter()
        .find(|t| t["xKey"] == SKILL_TYPE)
    {
        Some(row) => crate::program_schema::listed_type_id(client, space, &row)?,
        None => {
            let res =
                client.create_type(space, &json!({"name": "Agent Skill", "xKey": SKILL_TYPE}))?;
            res["typeId"]
                .as_str()
                .ok_or_else(|| anyhow::anyhow!("create_type reply has no typeId: {res}"))?
                .to_string()
        }
    };
    let has_body = client
        .list_datasets(space, &tid)?
        .iter()
        .any(|d| d["collection"] == crate::anyapi::EDITOR_BLOCKS);
    if !has_body {
        client.add_part(
            space,
            &tid,
            &json!({"key": "body", "datasets": [{"module": "editor"}]}),
        )?;
    }
    for p in client.list_properties(space, &tid)? {
        if p["xKey"].as_str() == Some("name") {
            let pid = p["id"]
                .as_str()
                .ok_or_else(|| anyhow::anyhow!("name property has no id: {p}"))?
                .to_string();
            return Ok((tid, pid));
        }
    }
    let prop = client.add_property(
        space,
        &tid,
        &json!({"name": "Name", "xKey": "name", "kind": "string"}),
    )?;
    let pid = prop["propId"]
        .as_str()
        .ok_or_else(|| anyhow::anyhow!("add_property reply has no propId: {prop}"))?
        .to_string();
    Ok((tid, pid))
}

/// Skills counterpart of Deployer: agent_skill objects, markdown
/// content, hash-gated by content comparison.
pub struct SkillDeployer<'a> {
    client: &'a Client,
    space: String,
    schema: RefCell<Option<(String, String)>>,
}

impl<'a> SkillDeployer<'a> {
    pub fn new(client: &'a Client, space: &str) -> Self {
        SkillDeployer {
            client,
            space: space.to_string(),
            schema: RefCell::new(None),
        }
    }

    fn ensure_type(&self) -> anyhow::Result<(String, String)> {
        if self.schema.borrow().is_none() {
            *self.schema.borrow_mut() = Some(skill_schema(self.client, &self.space)?);
        }
        Ok(self.schema.borrow().clone().expect("schema just ensured"))
    }

    fn find(&self, name: &str) -> anyhow::Result<Option<String>> {
        let (tid, prop) = self.ensure_type()?;
        let recs = self.client.query_objects(
            &self.space,
            &json!({"filter": {format!("{tid}.{prop}"): name}, "limit": 1}),
        )?;
        Ok(recs
            .first()
            .and_then(|r| r["id"].as_str())
            .map(str::to_string))
    }

    pub fn deploy_one(&self, name: &str, content: &str) -> anyhow::Result<&'static str> {
        if let Some(oid) = self.find(name)? {
            return put_body(self.client, &self.space, &oid, content);
        }
        let (tid, prop) = self.ensure_type()?;
        let res = self.client.create_object(
            &self.space,
            &json!({"type": tid,
                    "initialProperties": {"any": {"name": name}, tid: {prop: name}}}),
        )?;
        let oid = res["objectId"]
            .as_str()
            .ok_or_else(|| anyhow::anyhow!("create_object reply has no objectId: {res}"))?;
        self.client.put_markdown(&self.space, oid, content)?;
        Ok("created")
    }

    pub fn deploy_dir(&self, src_dir: &Path) -> anyhow::Result<BTreeMap<String, String>> {
        self.ensure_type()?;
        let mut out = BTreeMap::new();
        for (name, content) in load_skills_dir(src_dir)? {
            let status = self.deploy_one(&name, &content)?;
            out.insert(name, status.to_string());
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::FakeSpace;
    use tempfile::tempdir;

    const PROG: &str = "def main(args):\n    return 1\n";

    /// A well-formed tool source: docstring + marker + spanned def.
    const TOOL: &str = concat!(
        "\"\"\"One-liner summary.\n",
        "\n",
        "Body line of the docstring.\"\"\"\n",
        "\n",
        "__any_tool__ = True\n",
        "\n",
        "\n",
        "@span(\"t.go\", kind=\"getter\")\n",
        "def go(x):\n",
        "    \"\"\"Run go.\"\"\"\n",
        "    return x\n",
    );

    fn manifest() -> Value {
        json!({"capabilities": ["net.http"], "publisher": "acme"})
    }

    // --- static source scan (ADR-010 §4) ---

    #[test]
    fn instant_ms_reads_both_wire_forms_and_legacy_seconds() {
        assert_eq!(
            instant_ms(&json!({"$date": "2026-08-25T16:00:00.000Z"})),
            Some(1787673600000)
        );
        assert_eq!(
            instant_ms(&json!({"$date": "2026-08-25T18:00:00+02:00"})),
            Some(1787673600000)
        );
        assert_eq!(
            instant_ms(&json!({"$date": 1787673600000i64})),
            Some(1787673600000)
        );
        assert_eq!(instant_ms(&json!(1787673600.0)), Some(1787673600000));
        assert_eq!(instant_ms(&json!({"$date": "soon"})), None);
        assert_eq!(instant_ms(&Value::Null), None);
    }

    #[test]
    fn ensure_typed_oldest_instant_wins_over_smaller_id() {
        // ADR-019 §6: the anchor tiebreak parses instants — with the
        // pre-instant `as_f64` every row ranked i64::MIN and the pick
        // silently became "smallest id" (a different anchor than the
        // one carrying trigger history)
        let fake = FakeSpace::new();
        fake.seed_object(
            "sp",
            "zzz-older",
            json!({
            "any": {"name": "agent-triggers", "type": "anchor"},
            "createdAt": {"$date": "2026-08-01T00:00:00Z"}}),
        );
        fake.seed_object(
            "sp",
            "aaa-newer",
            json!({
            "any": {"name": "agent-triggers", "type": "anchor"},
            "createdAt": {"$date": 1787673600000i64}}),
        );
        let c = Client::with_transport(Box::new(fake));
        assert_eq!(
            ensure_typed(&c, "sp", "agent-triggers", "anchor").unwrap(),
            "zzz-older"
        );
    }

    #[test]
    fn module_docstring_forms() {
        assert_eq!(
            module_docstring(TOOL).as_deref(),
            Some("One-liner summary.\n\nBody line of the docstring.")
        );
        // comments/blank lines before the docstring are skipped
        assert_eq!(
            module_docstring("#!/usr/bin/env python\n# note\n\n'''doc'''\n").as_deref(),
            Some("doc")
        );
        assert_eq!(
            module_docstring("\"one line\"\nx = 1\n").as_deref(),
            Some("one line")
        );
        // first statement not a string → no docstring
        assert_eq!(module_docstring(PROG), None);
        assert_eq!(module_docstring(""), None);
    }

    #[test]
    fn summary_is_first_nonempty_line() {
        assert_eq!(summary_of("\nOne-liner.\nrest"), "One-liner.");
        assert_eq!(summary_of(""), "");
    }

    #[test]
    fn span_def_scan() {
        assert!(has_public_span_def(TOOL));
        // indented (class method) spans count
        assert!(has_public_span_def(
            "class C:\n    @span(\"c.m\", kind=\"getter\")\n    def m(self):\n        pass\n"
        ));
        // an underscore def doesn't
        assert!(!has_public_span_def(
            "@span(\"x\")\ndef _hidden():\n    pass\n"
        ));
        // a statement between decorator and def resets the pending span
        assert!(!has_public_span_def(
            "@span(\"x\")\nY = 1\ndef go():\n    pass\n"
        ));
        // comments/other decorators between span and def are tolerated
        assert!(has_public_span_def(
            "@span(\"x\")\n# note\n@other\ndef go():\n    pass\n"
        ));
        assert!(!has_public_span_def(PROG));
    }

    #[test]
    fn validate_enforces_the_tool_contract() {
        // marked but no docstring
        let p = ProgramSource::new("t", "v1", "__any_tool__ = True\ndef f():\n    pass\n");
        assert!(p
            .validate()
            .unwrap_err()
            .to_string()
            .contains("no module docstring"));
        // marked but no spanned public def
        let p = ProgramSource::new(
            "t",
            "v1",
            "\"\"\"Doc.\"\"\"\n__any_tool__ = True\ndef f():\n    pass\n",
        );
        assert!(p.validate().unwrap_err().to_string().contains("@span"));
        // overlong one-liner
        let long = format!(
            "\"\"\"{}\"\"\"\n__any_tool__ = True\n@span(\"x\")\ndef f():\n    pass\n",
            "x".repeat(81)
        );
        let p = ProgramSource::new("t", "v1", &long);
        assert!(p.validate().unwrap_err().to_string().contains("caps at 80"));
        // overlong docstring body
        let fat = format!(
            "\"\"\"ok\n{}\"\"\"\n__any_tool__ = True\n@span(\"x\")\ndef f():\n    pass\n",
            "line\n".repeat(13)
        );
        let p = ProgramSource::new("t", "v1", &fat);
        assert!(p
            .validate()
            .unwrap_err()
            .to_string()
            .contains("standing prompt"));
        // an UNMARKED program is free-form: long dev docstrings are fine
        let dev = format!("\"\"\"dev doc\n{}\"\"\"\n", "line\n".repeat(40));
        assert!(ProgramSource::new("t", "v1", &dev).validate().is_ok());
        // the well-formed tool passes
        assert!(ProgramSource::new("t", "v1", TOOL).validate().is_ok());
    }

    #[test]
    fn validation_parity_corpus() {
        // Shared fixture corpus (ADR-013 §3 O2): the guest write path
        // (programs@v1) runs the SAME file in pytest — a scan change
        // here that isn't mirrored there (or vice versa) breaks one of
        // the two suites instead of drifting silently. `deploy` states
        // this suite's expected verdict; `guest` is pytest's.
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../tests/fixtures/program_validation.jsonl");
        let text = std::fs::read_to_string(&path)
            .unwrap_or_else(|e| panic!("corpus at {}: {e}", path.display()));
        let mut n = 0;
        for line in text.lines().filter(|l| !l.trim().is_empty()) {
            let f: Value = serde_json::from_str(line).expect("corpus line is JSON");
            let name = f["name"].as_str().unwrap();
            let p = ProgramSource::new("t", "v1", f["code"].as_str().unwrap());
            let want_ok = f["deploy"]["ok"].as_bool().unwrap();
            match p.validate() {
                Ok(()) => assert!(want_ok, "{name}: deploy validate unexpectedly passed"),
                Err(e) => {
                    assert!(!want_ok, "{name}: deploy validate failed: {e}");
                    if let Some(sub) = f["deploy"]["err"].as_str() {
                        assert!(
                            e.to_string().contains(sub),
                            "{name}: error {e:?} lacks {sub:?}"
                        );
                    }
                }
            }
            n += 1;
        }
        assert!(n >= 10, "corpus suspiciously small ({n} fixtures)");
    }

    // --- fingerprint ---

    #[test]
    fn fingerprint_sensitivity() {
        let p = ProgramSource::new("t", "v1", TOOL);
        let code_change = ProgramSource::new("t", "v1", &format!("{TOOL}# x"));
        assert_ne!(p.fingerprint(), code_change.fingerprint());
        // stable across instances
        assert_eq!(
            p.fingerprint(),
            ProgramSource::new("t", "v1", TOOL).fingerprint()
        );
        // empty manifest keeps the no-manifest fingerprint
        assert_eq!(
            p.fingerprint(),
            ProgramSource::new("t", "v1", TOOL)
                .with_manifest(json!({}))
                .fingerprint()
        );
        // manifest presence and edits change the hash
        let with_man = ProgramSource::new("t", "v1", TOOL).with_manifest(manifest());
        let edited = ProgramSource::new("t", "v1", TOOL)
            .with_manifest(json!({"capabilities": ["net.http", "chat.send"], "publisher": "acme"}));
        assert_ne!(p.fingerprint(), with_man.fingerprint());
        assert_ne!(with_man.fingerprint(), edited.fingerprint());
        // the stated collections are in the hash, values included
        let filed = |line: &str| ProgramSource::new("t", "v1", &format!("{TOOL}{line}\n"));
        let tagged = filed("__any_collections__ = {\"connector\": {}}");
        let hidden =
            filed("__any_collections__ = {\"connector\": {}, \"any_ui\": {\"hidden\": True}}");
        assert_ne!(p.fingerprint(), tagged.fingerprint());
        assert_ne!(tagged.fingerprint(), hidden.fingerprint());
    }

    #[test]
    fn python_canonical_json_unicode() {
        // json.dumps(ensure_ascii=True, sort_keys=True) parity: é, ✓,
        // control chars, and an astral surrogate pair
        let man = json!({"publisher": "acmé ✓", "capabilities": ["net.http"],
                         "note": "line\nbreak \"q\" \u{7f} 🎉"});
        let mut canon = String::new();
        python_canonical_json(&man, &mut canon);
        assert_eq!(
            canon,
            r#"{"capabilities":["net.http"],"note":"line\nbreak \"q\" \u007f \ud83c\udf89","publisher":"acm\u00e9 \u2713"}"#
        );
    }

    // --- load_programs ---

    #[test]
    fn load_programs_parses_name_version() {
        let dir = tempdir().unwrap();
        std::fs::write(dir.path().join("websearch@v1.py"), PROG).unwrap();
        std::fs::write(dir.path().join("notaprogram.py"), "x").unwrap(); // no @vN → skipped
        std::fs::create_dir(dir.path().join("tool@v2")).unwrap();
        std::fs::write(dir.path().join("tool@v2/program.py"), TOOL).unwrap();
        std::fs::write(dir.path().join("tool@v2/notes.md"), "ignored").unwrap();
        let progs = load_programs(dir.path()).unwrap();
        let specs: Vec<String> = progs.iter().map(|p| p.spec()).collect();
        assert_eq!(specs, ["tool@v2", "websearch@v1"]);
        assert_eq!(progs[0].code, TOOL);
    }

    #[test]
    fn load_programs_reads_manifest_sidecar() {
        let dir = tempdir().unwrap();
        std::fs::write(dir.path().join("websearch@v1.py"), PROG).unwrap();
        std::fs::write(
            dir.path().join("websearch@v1.manifest.json"),
            manifest().to_string(),
        )
        .unwrap();
        let progs = load_programs(dir.path()).unwrap();
        assert_eq!(progs[0].manifest, manifest());
        // absent sidecar → empty manifest
        std::fs::write(dir.path().join("plain@v1.py"), PROG).unwrap();
        assert_eq!(load_programs(dir.path()).unwrap()[0].manifest, json!({}));
    }

    // --- deploy flows over the in-memory fake space ---

    fn client() -> Client {
        Client::with_transport(Box::new(FakeSpace::new()))
    }

    /// The space's resolved program schema — deploy ensured it.
    fn schema(c: &Client, space: &str) -> ProgramSchema {
        ProgramSchema::lookup(c, space)
            .unwrap()
            .expect("deploy ensures the schema")
    }

    #[test]
    fn deploy_ensures_the_program_schema_in_the_target_space() {
        let c = client();
        assert!(ProgramSchema::lookup(&c, "agent").unwrap().is_none());
        Deployer::new(&c, "agent")
            .deploy_one(&ProgramSource::new("t", "v1", PROG))
            .unwrap();
        let s = schema(&c, "agent");
        // the object carries the RESOLVED type id, never the xKey literal
        let rows = c.query_objects("agent", &json!({})).unwrap();
        assert_eq!(rows[0]["any"]["type"], json!(s.type_id));
    }

    // --- program pictures (ADR-034 §2) ---------------------------------------

    fn icon_of(c: &Client, space: &str, oid: &str) -> String {
        let rows = c
            .query_objects(space, &json!({"filter": {"id": oid}, "limit": 1}))
            .unwrap();
        rows[0]["any"]["icon"].as_str().unwrap_or("").to_string()
    }

    #[test]
    fn deploy_attaches_the_picture_and_gates_it_on_its_own_hash() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        let plain = ProgramSource::new("tool", "v1", TOOL);
        assert_eq!(d.deploy_one(&plain).unwrap(), "created");
        assert_eq!(icon_of(&c, "agent", "obj1"), ""); // no icon, no picture

        // a picture on an unchanged program is still a deploy
        let pictured = plain.clone().with_icon("png", b"\x89PNG one");
        assert_eq!(d.deploy_one(&pictured).unwrap(), "updated");
        let first = icon_of(&c, "agent", "obj1");
        let file_id = first.strip_prefix("any://f/agent/").expect("a file link");
        let info = c.file_info("agent", file_id).unwrap();
        assert_eq!(info["name"], pictured.icon.as_ref().unwrap().file_name());
        assert_eq!(c.download_file("agent", file_id).unwrap(), b"\x89PNG one");

        // the same picture again: nothing is written
        assert_eq!(d.deploy_one(&pictured).unwrap(), "unchanged");
        assert_eq!(icon_of(&c, "agent", "obj1"), first);

        // other bytes: a new file, the object points at it
        let changed = plain.clone().with_icon("png", b"\x89PNG two");
        assert_eq!(d.deploy_one(&changed).unwrap(), "updated");
        assert_ne!(icon_of(&c, "agent", "obj1"), first);
    }

    #[test]
    fn a_picture_must_fit_an_inline_file() {
        let big = vec![0u8; ICON_MAX_BYTES + 1];
        let p = ProgramSource::new("tool", "v1", TOOL).with_icon("png", &big);
        let err = p.validate().unwrap_err().to_string();
        assert!(err.contains("inline file"), "{err}");
        let fits = vec![0u8; ICON_MAX_BYTES];
        assert!(ProgramSource::new("tool", "v1", TOOL)
            .with_icon("png", &fits)
            .validate()
            .is_ok());
    }

    #[test]
    fn load_programs_gives_each_program_its_own_picture_or_the_repos() {
        let repo = tempdir().unwrap();
        let programs = repo.path().join("programs");
        std::fs::create_dir_all(programs.join("linear@v1")).unwrap();
        std::fs::write(programs.join("linear@v1/program.py"), TOOL).unwrap();
        std::fs::write(programs.join("linear@v1/icon.png"), b"linear").unwrap();
        std::fs::write(programs.join("flat@v1.py"), PROG).unwrap();
        std::fs::write(programs.join("flat@v1.icon.svg"), b"<svg/>").unwrap();
        std::fs::write(programs.join("plain@v1.py"), PROG).unwrap();
        std::fs::write(repo.path().join("icon.png"), b"repo").unwrap();

        let by_name: BTreeMap<String, ProgramIcon> = load_programs(&programs)
            .unwrap()
            .into_iter()
            .map(|p| (p.name.clone(), p.icon.expect("every program is pictured")))
            .collect();
        assert_eq!(by_name["linear"].bytes, b"linear");
        assert_eq!(
            (by_name["flat"].ext.as_str(), by_name["flat"].mime()),
            ("svg", "image/svg+xml")
        );
        assert_eq!(by_name["plain"].bytes, b"repo"); // the repo's default
                                                     // no repo picture, no default
        std::fs::remove_file(repo.path().join("icon.png")).unwrap();
        let plain = load_programs(&programs)
            .unwrap()
            .into_iter()
            .find(|p| p.name == "plain")
            .unwrap();
        assert!(plain.icon.is_none());
    }

    #[test]
    fn deploy_creates_then_unchanged() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        let p = ProgramSource::new("tool", "v1", TOOL);

        assert_eq!(d.deploy_one(&p).unwrap(), "created");
        // redeploy identical → hash-gated skip
        assert_eq!(d.deploy_one(&p).unwrap(), "unchanged");
        // the written source round-trips; derived props are cached
        let src = c
            .query("agent", "obj1", &schema(&c, "agent").source, &json!({}))
            .unwrap();
        assert_eq!(src[0]["code"], json!(TOOL));
        let s = schema(&c, "agent");
        let tools = c
            .query_objects("agent", &json!({"filter": {s.path("any_tool"): true}}))
            .unwrap();
        assert_eq!(tools.len(), 1);
        assert_eq!(s.read(&tools[0])["summary"], json!("One-liner summary."));
    }

    #[test]
    fn deploy_updates_on_code_change() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        d.deploy_one(&ProgramSource::new("t", "v1", TOOL)).unwrap();
        let changed = ProgramSource::new("t", "v1", &format!("{TOOL}# changed"));
        assert_eq!(d.deploy_one(&changed).unwrap(), "updated");
        let src = c
            .query("agent", "obj1", &schema(&c, "agent").source, &json!({}))
            .unwrap();
        assert!(src[0]["code"].as_str().unwrap().contains("# changed"));
    }

    #[test]
    fn deploy_unmarked_is_not_a_tool() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        d.deploy_one(&ProgramSource::new("lib", "v1", PROG))
            .unwrap();
        let s = schema(&c, "agent");
        let progs = c
            .query_objects("agent", &json!({"filter": {s.path("any_tool"): true}}))
            .unwrap();
        assert!(progs.is_empty());
    }

    #[test]
    fn deploy_rejects_invalid_tool() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        let bad = ProgramSource::new("t", "v1", "__any_tool__ = True\n");
        let err = d.deploy_one(&bad).unwrap_err();
        assert!(err.to_string().contains("no module docstring"));
        // nothing was written (the schema ensure itself is not a program write)
        assert!(c.query_objects("agent", &json!({})).unwrap().is_empty());
    }

    #[test]
    fn frozen_space_rejects_changes_but_allows_unchanged() {
        let c = client();
        let p = ProgramSource::new("t", "v1", TOOL);
        Deployer::new(&c, "agent").deploy_one(&p).unwrap();
        let frozen = Deployer::new(&c, "agent").frozen(true);
        assert_eq!(frozen.deploy_one(&p).unwrap(), "unchanged");
        let changed = ProgramSource::new("t", "v1", "\"\"\"new\"\"\"\n");
        let err = frozen.deploy_one(&changed).unwrap_err();
        assert!(err.downcast_ref::<FrozenVersionError>().is_some());
        assert!(err
            .to_string()
            .contains("t@v1 is published in a frozen overlay"));
    }

    #[test]
    fn deploy_writes_manifest_record_and_hash_gates() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        let p = ProgramSource::new("t", "v1", TOOL).with_manifest(manifest());
        assert_eq!(d.deploy_one(&p).unwrap(), "created");
        let man = c
            .query("agent", "obj1", &schema(&c, "agent").manifest, &json!({}))
            .unwrap();
        assert_eq!(man[0]["manifest"], manifest());
        assert_eq!(d.deploy_one(&p).unwrap(), "unchanged"); // manifest round-trips
                                                            // manifest edit → new hash → update; dropped manifest clears the record
        let edited = ProgramSource::new("t", "v1", TOOL)
            .with_manifest(json!({"capabilities": ["net.http", "chat.send"]}));
        assert_eq!(d.deploy_one(&edited).unwrap(), "updated");
        assert_eq!(
            d.deploy_one(&ProgramSource::new("t", "v1", TOOL)).unwrap(),
            "updated"
        );
        assert!(c
            .query("agent", "obj1", &schema(&c, "agent").manifest, &json!({}))
            .unwrap()
            .is_empty());
    }

    #[test]
    fn declared_credentials_parse_validate_and_deploy_as_a_property() {
        let ok = concat!(
            "\"\"\"Doc.\"\"\"\n",
            "__any_credentials__ = [{\"ref\": \"connector.key.x\",\n",
            "                        \"about\": {\"label\": \"X token\",  # [not a bracket]\n",
            "                                  \"hosts\": [\"api.x.test\", \"127.0.0.1:8737\"],\n",
            "                                  \"help\": \"https://x.test/keys\"}}]\n",
            "_CRED = {\"ref\": \"connector.key.x\", \"header\": \"Authorization\",\n",
            "         \"about\": __any_credentials__[0][\"about\"]}\n",
        );
        let got = declared_credentials(ok).unwrap();
        assert_eq!(got.len(), 1);
        assert_eq!(got[0]["ref"], "connector.key.x");
        assert_eq!(
            got[0]["about"]["hosts"],
            json!(["api.x.test", "127.0.0.1:8737"])
        );
        assert!(declared_credentials("def main(a):\n    return 1\n")
            .unwrap()
            .is_empty());

        let err = |src: &str| declared_credentials(src).unwrap_err().to_string();
        assert!(err("__any_credentials__ = [{'ref': 'connector.key.x'}]").contains("JSON literal"));
        assert!(
            err("__any_credentials__ = [{\"ref\": \"local.key.x\", \"about\": {}}]")
                .contains("open namespace")
        );
        assert!(err(
            "__any_credentials__ = [{\"ref\": \"connector.key.x\", \"about\": \
                     {\"label\": \"X\", \"hosts\": []}}]"
        )
        .contains("about.hosts"));
        assert!(err(
            "__any_credentials__ = [{\"ref\": \"connector.key.x\", \"about\": \
                     {\"hosts\": [\"a\"]}}]"
        )
        .contains("about.label"));
        assert!(
            err("__any_credentials__ = [{\"ref\": \"connector.key.x\"").contains("never closes")
        );

        // ADR-036 §1: `grants` is validated, and only a managed ref has it
        let with_grants = |r: &str, grants: &str| {
            format!(
                "__any_credentials__ = [{{\"ref\": \"{r}\", \"about\": \
                 {{\"label\": \"X\", \"hosts\": [\"api.x.test\"]}}, \"grants\": {grants}}}]"
            )
        };
        let read = "[{\"name\": \"read\", \"scopes\": [\"s\"], \
                    \"admit\": [{\"methods\": [\"GET\"]}]}]";
        let got = declared_credentials(&with_grants("connector.oauth.x", read)).unwrap();
        assert_eq!(got[0]["grants"][0]["name"], "read");
        assert!(err(&with_grants("connector.key.x", read)).contains("managed ref"));
        assert!(err(&with_grants(
            "connector.oauth.x",
            "[{\"name\": \"read\", \"scopes\": [\"s\"], \
              \"admit\": [{\"methods\": [\"GET\"], \"query\": \"q\"}]}]"
        ))
        .contains("unknown rule field"));

        // deploy refuses a bad declaration and writes a good one as the
        // `credentials` property (JSON text), "[]" when none
        let c = client();
        let d = Deployer::new(&c, "agent");
        let bad = ProgramSource::new("t", "v1", "__any_credentials__ = [1]\n");
        assert!(d.deploy_one(&bad).unwrap_err().to_string().contains("t@v1"));
        let p = ProgramSource::new("t", "v1", ok);
        assert_eq!(d.deploy_one(&p).unwrap(), "created");
        let s = schema(&c, "agent");
        let rows = c
            .query_objects("agent", &json!({"filter": {s.path("name"): "t"}}))
            .unwrap();
        let creds: Value =
            serde_json::from_str(s.read(&rows[0])["credentials"].as_str().unwrap()).unwrap();
        assert_eq!(creds[0]["ref"], "connector.key.x");
        let plain = ProgramSource::new("t", "v1", TOOL);
        assert_eq!(d.deploy_one(&plain).unwrap(), "updated");
        let rows = c
            .query_objects("agent", &json!({"filter": {s.path("name"): "t"}}))
            .unwrap();
        assert_eq!(s.read(&rows[0])["credentials"], json!("[]"));
    }

    #[test]
    fn declared_collections_parse_and_validate() {
        // ADR-010 §4a: a JSON object literal, True/False as booleans, a
        // trailing comment tolerated; `{}` when undeclared
        let got = |code: &str| declared_collections(code).unwrap();
        assert_eq!(got(PROG), json!({}));
        assert_eq!(
            got("__any_collections__ = {\"plugin\": {\"name\": \"brain\"}}  # why\n"),
            json!({"plugin": {"name": "brain"}})
        );
        assert_eq!(
            got("__any_collections__ = {\"connector\": {}, \"any_ui\": {\"hidden\": True}}\n"),
            json!({"connector": {}, "any_ui": {"hidden": true}})
        );
        // the literal may span lines, and a word inside a string is text
        assert_eq!(
            got("__any_collections__ = {\n    \"plugin\": {\"name\": \"True\"}\n}\n"),
            json!({"plugin": {"name": "True"}})
        );

        let err = |code: &str| declared_collections(code).unwrap_err().to_string();
        assert!(err("__any_collections__ \"x\"\n").contains("assigned"));
        assert!(err("__any_collections__ = {'connector': {}}\n").contains("JSON object literal"));
        assert!(err("__any_collections__ = [\"connector\"]\n").contains("must be an object"));
        assert!(err("__any_collections__ = {\"connector\": {}\n").contains("never closes"));
        assert!(err("__any_collections__ = {\"tool\": {}}\n").contains("not a program collection"));
        assert!(err("__any_collections__ = {\"connector\": True}\n").contains("takes an object"));
        assert!(err("__any_collections__ = {\"connector\": {\"x\": 1}}\n").contains("it has none"));
        assert!(
            err("__any_collections__ = {\"any_ui\": {\"shown\": True}}\n")
                .contains("it has hidden")
        );
        assert!(
            err("__any_collections__ = {\"any_ui\": {\"hidden\": \"yes\"}}\n")
                .contains("takes a boolean")
        );
        assert!(
            err("__any_collections__ = {\"plugin\": {\"name\": 1}}\n").contains("takes a string")
        );
        assert!(
            err("__any_collections__ = {\"connector\": {}, \"plugin\": {\"name\": \"b\"}}\n")
                .contains("not both")
        );
        // the replaced marker is refused, with the new line named
        assert!(err("__any_category__ = \"plugin\"\n").contains("__any_collections__"));
    }

    /// The row of program `t` and what it holds in the program
    /// collections of the space.
    fn filed(c: &Client, space: &str) -> Value {
        let s = schema(c, space);
        let rows = c
            .query_objects(space, &json!({"filter": {s.path("name"): "t"}}))
            .unwrap();
        ProgramCollections::lookup(c, space).unwrap().read(&rows[0])
    }

    fn with_line(line: &str) -> ProgramSource {
        ProgramSource::new("t", "v1", &format!("{TOOL}{line}\n"))
    }

    #[test]
    fn deploy_files_a_program_under_its_collections() {
        let c = client();
        let d = Deployer::new(&c, "agent");
        // a refused declaration writes nothing, not even the store
        let bad = with_line("__any_collections__ = {\"tool\": {}}");
        assert!(d.deploy_one(&bad).unwrap_err().to_string().contains("t@v1"));
        assert!(ProgramSchema::lookup(&c, "agent").unwrap().is_none());

        // a program that names nothing leaves the space without the set
        assert_eq!(d.deploy_one(&with_line("")).unwrap(), "created");
        assert_eq!(
            ProgramCollections::lookup(&c, "agent").unwrap(),
            ProgramCollections::default()
        );

        // naming a collection ensures it (and only it), files the
        // program and writes the value
        let brain = with_line("__any_collections__ = {\"plugin\": {\"name\": \"brain\"}}");
        assert_eq!(d.deploy_one(&brain).unwrap(), "updated");
        assert_eq!(d.deploy_one(&brain).unwrap(), "unchanged");
        assert_eq!(filed(&c, "agent"), json!({"plugin": {"name": "brain"}}));
        let colls = ProgramCollections::lookup(&c, "agent").unwrap();
        assert!(colls.get("plugin").is_some());
        assert!(colls.get("connector").is_none() && colls.get("any_ui").is_none());
        // a fresh deployer reads the same state: the gate is in the space
        assert_eq!(
            Deployer::new(&c, "agent").deploy_one(&brain).unwrap(),
            "unchanged"
        );

        // the source moves the program: unfiled from `plugin`, filed
        // under `connector` and `any_ui`
        let conn =
            with_line("__any_collections__ = {\"connector\": {}, \"any_ui\": {\"hidden\": True}}");
        assert_eq!(d.deploy_one(&conn).unwrap(), "updated");
        assert_eq!(
            filed(&c, "agent"),
            json!({"connector": {}, "any_ui": {"hidden": true}})
        );
        assert_eq!(d.deploy_one(&conn).unwrap(), "unchanged");

        // a value the source no longer states is cleared, the filing stays
        let shown = with_line("__any_collections__ = {\"connector\": {}, \"any_ui\": {}}");
        assert_eq!(d.deploy_one(&shown).unwrap(), "updated");
        assert_eq!(filed(&c, "agent"), json!({"connector": {}, "any_ui": {}}));

        // no line: unfiled from every collection of the set
        assert_eq!(d.deploy_one(&with_line("")).unwrap(), "updated");
        assert_eq!(filed(&c, "agent"), json!({}));
        assert_eq!(d.deploy_one(&with_line("")).unwrap(), "unchanged");
    }

    #[test]
    fn deploy_restores_a_membership_changed_by_hand() {
        // the source is the truth (ADR-010 §4a): a row that differs
        // from it is written again
        let c = client();
        let d = Deployer::new(&c, "agent");
        let conn = with_line("__any_collections__ = {\"connector\": {}}");
        assert_eq!(d.deploy_one(&conn).unwrap(), "created");
        let colls = ProgramCollections::lookup(&c, "agent").unwrap();
        let cid = colls.get("connector").unwrap().id.clone();
        c.file_object("agent", "obj1", &cid, false).unwrap();
        assert_eq!(filed(&c, "agent"), json!({}));
        assert_eq!(d.deploy_one(&conn).unwrap(), "updated");
        assert_eq!(filed(&c, "agent"), json!({"connector": {}}));
        // a collection outside the set is not the writer's: it stays
        let own = c
            .create_collection("agent", &json!({"name": "Mine", "xKey": "mine"}))
            .unwrap()["collectionId"]
            .as_str()
            .unwrap()
            .to_string();
        c.file_object("agent", "obj1", &own, true).unwrap();
        assert_eq!(d.deploy_one(&with_line("")).unwrap(), "updated");
        let s = schema(&c, "agent");
        let rows = c
            .query_objects("agent", &json!({"filter": {s.path("name"): "t"}}))
            .unwrap();
        assert_eq!(rows[0]["any"]["collections"], json!([own]));
    }

    #[test]
    fn deploy_refuses_a_collection_handle_that_a_type_holds() {
        let c = client();
        c.create_type("agent", &json!({"name": "Connector", "xKey": "connector"}))
            .unwrap();
        let d = Deployer::new(&c, "agent");
        let e = d
            .deploy_one(&with_line("__any_collections__ = {\"connector\": {}}"))
            .unwrap_err()
            .to_string();
        assert!(e.contains("held by the type"), "{e}");
        // refused before the program is written
        let s = schema(&c, "agent");
        assert!(c
            .query_objects("agent", &json!({"filter": {s.path("name"): "t"}}))
            .unwrap()
            .is_empty());
    }

    #[test]
    fn deploy_dir_reports_per_spec_status() {
        let dir = tempdir().unwrap();
        std::fs::write(dir.path().join("a@v1.py"), PROG).unwrap();
        std::fs::write(dir.path().join("b@v2.py"), PROG).unwrap();
        let c = client();
        let d = Deployer::new(&c, "agent");
        let out = d.deploy_dir(dir.path()).unwrap();
        assert_eq!(out.get("a@v1").map(String::as_str), Some("created"));
        assert_eq!(out.get("b@v2").map(String::as_str), Some("created"));
        assert_eq!(
            d.deploy_dir(dir.path())
                .unwrap()
                .get("a@v1")
                .map(String::as_str),
            Some("unchanged")
        );
    }

    // --- skills ---

    #[test]
    fn skill_deploy_created_updated_unchanged() {
        let c = client();
        let sd = SkillDeployer::new(&c, "agent");
        assert_eq!(sd.deploy_one("_core", "core body").unwrap(), "created");
        assert_eq!(sd.deploy_one("_core", "core body").unwrap(), "unchanged");
        assert_eq!(sd.deploy_one("_core", "new body").unwrap(), "updated");
    }

    #[test]
    fn skill_deploy_unchanged_against_the_canonical_read_back() {
        // BOB-119: the server reads a tight list back loose; the PUT's
        // block diff, not a text compare, decides "unchanged"
        let c = client();
        let sd = SkillDeployer::new(&c, "agent");
        let src = "# Rules\n- one\n- two\n";
        assert_eq!(sd.deploy_one("_soul", src).unwrap(), "created");
        let oid = sd.find("_soul").unwrap().unwrap();
        c.put_markdown("agent", &oid, "# Rules\n\n- one\n\n- two")
            .unwrap();
        assert_ne!(c.get_markdown("agent", &oid).unwrap(), src);
        assert_eq!(sd.deploy_one("_soul", src).unwrap(), "unchanged");
    }

    #[test]
    fn skill_deploy_dir_and_schema_reuse() {
        let dir = tempdir().unwrap();
        std::fs::write(dir.path().join("_core.md"), "core").unwrap();
        std::fs::write(dir.path().join("_soul.md"), "soul").unwrap();
        let c = client();
        let sd = SkillDeployer::new(&c, "agent");
        let out = sd.deploy_dir(dir.path()).unwrap();
        assert_eq!(out.get("_core").map(String::as_str), Some("created"));
        assert_eq!(out.get("_soul").map(String::as_str), Some("created"));
    }

    // --- OAuth clients (ADR-011 §3a) ---

    const GOOGLE_FILE: &str = r#"{"installed": {"client_id": "id-1.apps.example",
        "project_id": "p", "client_secret": "secret-1",
        "redirect_uris": ["http://localhost"]}}"#;

    fn clients_dir(files: &[(&str, &str)]) -> tempfile::TempDir {
        let dir = tempdir().unwrap();
        std::fs::create_dir(dir.path().join(OAUTH_CLIENTS_DIR)).unwrap();
        for (name, text) in files {
            std::fs::write(dir.path().join(OAUTH_CLIENTS_DIR).join(name), text).unwrap();
        }
        dir
    }

    /// The `oauth_client` objects of a space as xKey-keyed groups.
    fn oauth_clients_in(c: &Client, space: &str) -> Vec<Value> {
        let (tid, props) = oauth_client_schema(c, space).unwrap();
        c.query_objects(space, &json!({}))
            .unwrap()
            .iter()
            .filter_map(|r| r.get(&tid))
            .map(|g| {
                let mut m = serde_json::Map::new();
                for (xkey, pid) in &props {
                    m.insert(xkey.clone(), g[pid].clone());
                }
                Value::Object(m)
            })
            .collect()
    }

    #[test]
    fn oauth_client_file_forms() {
        let want = OauthClientFile {
            client_id: "id-1.apps.example".into(),
            client_secret: "secret-1".into(),
        };
        // the file the Google console downloads for a Desktop client
        assert_eq!(OauthClientFile::parse(GOOGLE_FILE).unwrap(), want);
        // the flat form
        let flat = r#"{"client_id": "id-1.apps.example", "client_secret": "secret-1"}"#;
        assert_eq!(OauthClientFile::parse(flat).unwrap(), want);
        // a public client with no secret
        let bare = OauthClientFile::parse(r#"{"client_id": "x"}"#).unwrap();
        assert_eq!(bare.client_secret, "");
        // a web client has no loopback redirect
        let web = OauthClientFile::parse(r#"{"web": {"client_id": "x"}}"#).unwrap_err();
        assert!(web.to_string().contains("Desktop app"), "{web}");
        assert!(OauthClientFile::parse(r#"{"installed": {}}"#).is_err());
        assert!(OauthClientFile::parse("not json").is_err());
    }

    #[test]
    fn oauth_client_file_name_is_the_provider() {
        let dir = clients_dir(&[("google.json", GOOGLE_FILE), ("notes.txt", "ignored")]);
        let got = load_oauth_clients(&dir.path().join(OAUTH_CLIENTS_DIR)).unwrap();
        assert_eq!(got.keys().collect::<Vec<_>>(), vec!["google"]);
        let bad = clients_dir(&[("My Client.json", GOOGLE_FILE)]);
        let err = load_oauth_clients(&bad.path().join(OAUTH_CLIENTS_DIR)).unwrap_err();
        assert!(
            err.to_string().contains("the file name is the provider"),
            "{err}"
        );
    }

    #[test]
    fn oauth_client_deploy_created_unchanged_updated() {
        let c = client();
        let dir = clients_dir(&[("google.json", GOOGLE_FILE)]);
        let run = |d: &tempfile::TempDir| deploy_repo(&c, "conn", d.path()).unwrap().oauth_clients;
        assert_eq!(run(&dir).get("google").map(String::as_str), Some("created"));
        assert_eq!(
            oauth_clients_in(&c, "conn"),
            vec![
                json!({"provider": "google", "client_id": "id-1.apps.example",
                        "client_secret": "secret-1"})
            ]
        );
        assert_eq!(
            run(&dir).get("google").map(String::as_str),
            Some("unchanged")
        );

        // another client: the SAME object is updated, no second one
        let next = clients_dir(&[(
            "google.json",
            r#"{"client_id": "id-2.apps.example", "client_secret": "secret-2"}"#,
        )]);
        assert_eq!(
            run(&next).get("google").map(String::as_str),
            Some("updated")
        );
        assert_eq!(
            oauth_clients_in(&c, "conn"),
            vec![
                json!({"provider": "google", "client_id": "id-2.apps.example",
                        "client_secret": "secret-2"})
            ]
        );
        // one type, three properties, declared once
        let (tid, _) = oauth_client_schema(&c, "conn").unwrap();
        assert_eq!(c.list_properties("conn", &tid).unwrap().len(), 3);
    }

    #[test]
    fn oauth_client_deploy_writes_the_oldest_of_duplicates() {
        // googleAuth@v1 reads the oldest object of a provider, so that
        // is the one a deploy must write
        // the fake mints ids from counters: a scratch space gives the
        // ids the seeded rows need (checked again below)
        let (tid, props) = oauth_client_schema(&client(), "conn").unwrap();
        let fake = FakeSpace::new();
        let row = |id: &str, at: &str| {
            json!({"createdAt": {"$date": at},
                   tid.clone(): {props["provider"].clone(): "google",
                                 props["client_id"].clone(): id,
                                 props["client_secret"].clone(): "s"}})
        };
        fake.seed_object("conn", "younger", row("young", "2026-12-05T00:00:00Z"));
        fake.seed_object("conn", "older", row("old", "2026-12-01T00:00:00Z"));
        let c = Client::with_transport(Box::new(fake));
        assert_eq!(
            oauth_client_schema(&c, "conn").unwrap(),
            (tid.clone(), props.clone())
        );
        let dir = clients_dir(&[("google.json", GOOGLE_FILE)]);
        let out = deploy_repo(&c, "conn", dir.path()).unwrap().oauth_clients;
        assert_eq!(out.get("google").map(String::as_str), Some("updated"));
        let id_of = |oid: &str| {
            let rows = c
                .query_objects("conn", &json!({"filter": {"id": oid}}))
                .unwrap();
            rows[0][&tid][&props["client_id"]].clone()
        };
        assert_eq!(id_of("older"), json!("id-1.apps.example"));
        assert_eq!(id_of("younger"), json!("young"));
    }

    #[test]
    fn oauth_client_deploy_leaves_programs_alone_and_the_reverse() {
        let c = client();
        let repo = tempdir().unwrap();
        std::fs::create_dir(repo.path().join("programs")).unwrap();
        std::fs::write(repo.path().join("programs/tool@v1.py"), PROG).unwrap();
        deploy_repo(&c, "conn", repo.path()).unwrap();

        let plant = clients_dir(&[("google.json", GOOGLE_FILE)]);
        let out = deploy_repo(&c, "conn", plant.path()).unwrap();
        assert!(out.programs.is_empty() && out.skills.is_empty());
        assert!(Deployer::new(&c, "conn")
            .find_program("tool", "v1")
            .unwrap()
            .is_some());

        // the repo deploy has no oauth-clients/ and deletes nothing
        let again = deploy_repo(&c, "conn", repo.path()).unwrap();
        assert!(again.oauth_clients.is_empty());
        assert_eq!(oauth_clients_in(&c, "conn").len(), 1);
    }

    #[test]
    fn no_repo_folder_in_git_holds_an_oauth_client() {
        // ADR-011 §3a: the pair lives in a space, never in this repo
        let repos = Path::new(env!("CARGO_MANIFEST_DIR")).join("../repos");
        for entry in std::fs::read_dir(&repos).unwrap() {
            let dir = entry.unwrap().path().join(OAUTH_CLIENTS_DIR);
            assert!(!dir.exists(), "{} must not be in git", dir.display());
        }
    }

    #[test]
    fn every_connectors_repo_program_is_a_connector_or_a_plugin() {
        // ADR-010 §4a: the connectors repo labels each program, so a
        // client can list the connectors and nothing else
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../repos/_connectors/programs");
        let programs = load_programs(&dir).unwrap();
        assert!(programs.len() > 10, "found {}", programs.len());
        for p in programs {
            let named =
                declared_collections(&p.code).unwrap_or_else(|e| panic!("{}: {e}", p.spec()));
            assert!(
                KIND_XKEYS.iter().any(|k| named.get(*k).is_some()),
                "{} names neither `connector` nor `plugin`",
                p.spec()
            );
            // the brain is the one plugin of the repo (ADR-033 §1.1)
            assert_eq!(
                p.name.starts_with("brain"),
                named["plugin"]["name"] == "brain",
                "{}",
                p.spec()
            );
        }
    }

    // --- repo deploy (ADR-009 §2) ---

    #[test]
    fn repo_deploy_publishes_all_kinds() {
        let dir = tempdir().unwrap();
        std::fs::create_dir(dir.path().join("programs")).unwrap();
        std::fs::create_dir(dir.path().join("skills")).unwrap();
        std::fs::write(dir.path().join("programs/tool@v1.py"), PROG).unwrap();
        std::fs::write(dir.path().join("skills/_core.md"), "core").unwrap();
        std::fs::write(dir.path().join("README.md"), "# my repo\n").unwrap();

        let c = client();
        let out = deploy_repo(&c, "agent", dir.path()).unwrap();
        assert_eq!(
            out.programs.get("tool@v1").map(String::as_str),
            Some("created")
        );
        assert_eq!(out.skills.get("_core").map(String::as_str), Some("created"));
        assert_eq!(out.readme, Some("updated"));

        // README round-trips as the overlay description object
        let objs = c
            .query_objects("agent", &json!({"filter": {"any.name": "README"}}))
            .unwrap();
        let oid = objs[0]["id"].as_str().unwrap();
        assert_eq!(c.get_markdown("agent", oid).unwrap(), "# my repo\n");

        // rerun: everything hash-gated
        let again = deploy_repo(&c, "agent", dir.path()).unwrap();
        assert_eq!(
            again.programs.get("tool@v1").map(String::as_str),
            Some("unchanged")
        );
        assert_eq!(
            again.skills.get("_core").map(String::as_str),
            Some("unchanged")
        );
        assert_eq!(again.readme, Some("unchanged"));
    }

    #[test]
    fn repo_deploy_tolerates_missing_kinds() {
        let dir = tempdir().unwrap(); // empty folder: no kinds at all
        let c = client();
        let out = deploy_repo(&c, "agent", dir.path()).unwrap();
        assert!(out.programs.is_empty());
        assert!(out.skills.is_empty());
        assert_eq!(out.readme, None);
    }

    // --- name@vN parsing edges ---

    #[test]
    fn parse_name_version_edges() {
        assert_eq!(
            parse_name_version("websearch@v1"),
            Some(("websearch", "v1"))
        );
        assert_eq!(parse_name_version("a@b@v2"), Some(("a@b", "v2")));
        assert_eq!(parse_name_version("noversion"), None);
        assert_eq!(parse_name_version("bad@vx"), None);
        assert_eq!(parse_name_version("bad@v"), None);
        assert_eq!(parse_name_version("@v1"), None);
    }
    #[test]
    fn skill_schema_lists_a_type_minted_hidden() {
        // ADR-029 §7: agent_skill is a listed class; a row an older
        // deploy minted hidden is healed with one PATCH
        let c = client();
        c.create_type(
            "sp",
            &json!({"name": "Agent Skill", "xKey": SKILL_TYPE, "hidden": true}),
        )
        .unwrap();
        let (tid, _) = skill_schema(&c, "sp").unwrap();
        let row = c
            .list_types("sp")
            .unwrap()
            .into_iter()
            .find(|t| t["id"] == tid)
            .unwrap();
        assert_eq!(row["hidden"], json!(false));
    }
}
