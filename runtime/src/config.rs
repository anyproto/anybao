//! Host configuration — `anybao.toml` (ADR-009 §1). One TOML file for
//! everything host-side; CLI flags override file values; secrets never
//! appear in it. The `[config]` table is the guest-visible cascade
//! layer that seeds under any `--config` JSON file.

use anyhow::{bail, Context, Result};
use serde::Deserialize;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const DEFAULT_ADDR: &str = "http://127.0.0.1:7001";
pub const DEFAULT_CONFIG_FILE: &str = "anybao.toml";
/// `agent_config` key holding the user-chosen companion display name (ADR-006 §3).
pub const AGENT_DISPLAY_NAME_KEY: &str = "agent.display_name";
/// Default companion display name when `agent.display_name` is unset and no
/// explicit CLI/`anybao.toml` override was given.
pub const DEFAULT_AGENT_DISPLAY_NAME: &str = "Ally";
/// Legacy default name still recognized as self-authored in chat history.
pub const LEGACY_AGENT_NAME: &str = "bao";
/// Character cap on a companion display name (well within `any`'s 256-byte limit).
pub const MAX_AGENT_DISPLAY_NAME_CHARS: usize = 64;
/// Byte cap matching `any`'s `MaxAgentNameBytes`.
pub const MAX_AGENT_DISPLAY_NAME_BYTES: usize = 256;

/// Normalize a candidate companion display name: trim, collapse whitespace and
/// control characters into single spaces, reject blank strings, `trigger:`
/// service-nudge prefixes, and names exceeding the char or UTF-8 byte cap.
pub fn normalize_display_name(raw: &str) -> Option<String> {
    let mut collapsed = String::new();
    let mut in_space = false;
    for ch in raw.chars() {
        if ch.is_whitespace() || ch.is_control() {
            if !collapsed.is_empty() {
                in_space = true;
            }
        } else {
            if in_space {
                collapsed.push(' ');
                in_space = false;
            }
            collapsed.push(ch);
        }
    }
    if collapsed.is_empty() {
        return None;
    }
    if collapsed.len() >= 8 && collapsed[..8].eq_ignore_ascii_case("trigger:") {
        return None;
    }
    if collapsed.chars().count() > MAX_AGENT_DISPLAY_NAME_CHARS
        || collapsed.len() > MAX_AGENT_DISPLAY_NAME_BYTES
    {
        return None;
    }
    Some(collapsed)
}

/// Resolve the effective companion display name (ADR-006 §3):
/// 1. Stored `agent.display_name` row in `agent_config` (when valid),
/// 2. Explicit `--agent-name` / `[agent] name` override on `Config`,
/// 3. [`DEFAULT_AGENT_DISPLAY_NAME`] (`"Ally"`).
pub fn resolve_display_name(stored: Option<&Value>, cfg: &Config) -> String {
    if let Some(name) = stored
        .and_then(Value::as_str)
        .and_then(normalize_display_name)
    {
        return name;
    }
    if cfg.agent_name_explicit {
        if let Some(name) = normalize_display_name(&cfg.agent_name) {
            return name;
        }
    }
    DEFAULT_AGENT_DISPLAY_NAME.to_string()
}

/// Serde mirror of `anybao.toml`. Unknown keys are a parse error —
/// typos fail loudly (ADR-009 §1, no forward-compat lenience).
#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
pub struct FileConfig {
    /// any server base url
    pub addr: Option<String>,
    pub agent: AgentSection,
    /// named module sources (the alias namespace); values are STRICTLY
    /// space ids, never names (ADR-009 §2). Bare id, or a table with a
    /// join invite (§8): `agent = { space = "…", invite = "…" }`.
    pub overlays: BTreeMap<String, OverlayEntry>,
    pub paths: PathsSection,
    /// trace storage (ADR-023): retention
    pub traces: TracesSection,
    /// guest-visible cascade layer: flat quoted dotted keys
    pub config: toml::Table,
}

#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
pub struct TracesSection {
    /// retention of chat-loop run bodies: "60d" (default), "never"
    pub retain_conversations: Option<String>,
    /// retention of every other program's run bodies: "30d" (default),
    /// "never"
    pub retain_jobs: Option<String>,
    /// size bound on the trace store, every run class together: "1g"
    /// (default), "512m", "never" = unbounded (ADR-023 §6). Over the
    /// bound, the oldest run bodies go first, whatever their age.
    pub max_bytes: Option<String>,
}

/// A retention setting: a duration, or `"never"` = keep forever.
pub fn parse_retention(s: &str) -> anyhow::Result<Option<u64>> {
    if s.trim().eq_ignore_ascii_case("never") {
        return Ok(None);
    }
    parse_duration_s(s).map(Some)
}

/// A size bound: "1g" / "512m" / "200k" / "4096" → bytes, or `"never"`
/// = unbounded (ADR-023 §6).
pub fn parse_size_bound(s: &str) -> anyhow::Result<Option<u64>> {
    let s = s.trim();
    if s.eq_ignore_ascii_case("never") {
        return Ok(None);
    }
    let (num, unit) = s.split_at(s.trim_end_matches(|c: char| c.is_ascii_alphabetic()).len());
    let n: u64 = num
        .parse()
        .map_err(|_| anyhow::anyhow!("bad size {s:?} (want e.g. 1g, 512m, 200k, never)"))?;
    let bytes = match unit.to_ascii_lowercase().as_str() {
        "g" | "gb" | "gib" => n << 30,
        "m" | "mb" | "mib" => n << 20,
        "k" | "kb" | "kib" => n << 10,
        "" | "b" => n,
        _ => anyhow::bail!("bad size unit in {s:?} (g/m/k)"),
    };
    anyhow::ensure!(
        bytes > 0,
        "size bound {s:?} must be > 0 (use \"never\" for unbounded)"
    );
    Ok(Some(bytes))
}

/// "90d" / "36h" / "15m" → seconds (ADR-023 §6 retention).
pub fn parse_duration_s(s: &str) -> anyhow::Result<u64> {
    let s = s.trim();
    let (num, unit) = s.split_at(s.trim_end_matches(|c: char| c.is_ascii_alphabetic()).len());
    let n: u64 = num
        .parse()
        .map_err(|_| anyhow::anyhow!("bad duration {s:?} (want e.g. 90d, 36h, 15m)"))?;
    Ok(match unit {
        "d" => n * 86_400,
        "h" => n * 3_600,
        "m" => n * 60,
        "s" | "" => n,
        _ => anyhow::bail!("bad duration unit in {s:?} (d/h/m/s)"),
    })
}

/// TOML form of one overlay: bare space id or inline table.
#[derive(Debug, Deserialize)]
#[serde(untagged)]
pub enum OverlayEntry {
    Id(String),
    Full(OverlayTable),
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OverlayTable {
    pub space: String,
    #[serde(default)]
    pub invite: Option<String>,
}

/// One resolved overlay (ADR-009 §2, §8): the space id plus an
/// optional RequestToJoin invite token for serve's join-on-boot.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Overlay {
    pub space: String,
    pub invite: Option<String>,
}

impl From<OverlayEntry> for Overlay {
    fn from(e: OverlayEntry) -> Self {
        match e {
            OverlayEntry::Id(space) => Overlay {
                space,
                invite: None,
            },
            OverlayEntry::Full(t) => Overlay {
                space: t.space,
                invite: t.invite,
            },
        }
    }
}

#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
pub struct AgentSection {
    /// working space: chat, brain, memory, agent_config,
    /// user-authored skills/programs
    pub space: Option<String>,
    pub name: Option<String>,
    pub control_port: Option<u16>,
}

#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
pub struct PathsSection {
    /// raw-blob root (ADR-026 §1): `<traces>/blobs/`
    pub traces: Option<PathBuf>,
}

/// The resolved host config — what serve/deploy (and lib embedders)
/// consume. Precedence: built-in defaults < `anybao.toml` < CLI flag.
#[derive(Debug, Clone)]
pub struct Config {
    pub addr: String,
    /// A name or an id that REDEFINES the agent space (ADR-006 §0):
    /// a strict lookup that never creates, for tests and rigs. None
    /// (the default) = the space the account marks `anySpaceType: bao`.
    pub agent_space: Option<String>,
    pub agent_name: String,
    /// True when `agent_name` was explicitly set by `anybao.toml`, CLI flag,
    /// or `ConfigBuilder::agent_name` (used as fallback ahead of `"Ally"`
    /// when `agent_config` has no `agent.display_name` row).
    pub agent_name_explicit: bool,
    pub control_port: u16,
    pub overlays: BTreeMap<String, Overlay>,
    /// `paths.traces`: the raw-blob directory (ADR-026 §1) — the bytes
    /// behind `{__blob, bytes, mime}` refs sit at `<traces_dir>/blobs/`.
    /// `load` makes it absolute: a relative value (the default
    /// `traces` included) resolves against the config FILE's directory,
    /// so a config with no `[paths]` is right from any cwd (a bundled
    /// desktop app launches with cwd `/`). Builder-built configs keep
    /// what the embedder set; serve resolves a relative one against its
    /// cwd when it creates the directory.
    pub traces_dir: PathBuf,
    /// retention in seconds: chat-loop runs (default 60d) / every other
    /// program's runs (default 30d); `"never"` in the toml = keep
    /// forever (ADR-023 §6)
    pub retain_conversations_s: Option<u64>,
    pub retain_jobs_s: Option<u64>,
    /// size bound on the trace store in bytes (default 1 GiB); the
    /// oldest run bodies expire first once the sum of the summaries'
    /// `bytes` is over it; None = unbounded (ADR-023 §6)
    pub max_trace_bytes: Option<u64>,
    /// explicit local kernel override (dev, ADR-009 §4);
    /// None = the kernel embedded in the binary
    pub kernel: Option<PathBuf>,
    /// guest-visible config map (pre-`bootstrap`)
    pub config: BTreeMap<String, Value>,
    pub secrets: BTreeMap<String, String>,
    /// Hard secret seeds — write-through to the device-local store at
    /// serve start (rotate when different, EMPTY VALUE DELETES), unlike
    /// `secrets` whose entries are soft (stored value wins). Ref names
    /// are open — any `connector.key.<x>` (or other ref) is accepted.
    /// Sources: a `.connectors.env` beside the config file (CLI), or an
    /// embedder feeding parsed keys from memory (any-ui import dialog /
    /// bundled demo seeds).
    pub secret_overrides: BTreeMap<String, String>,
    /// Hard config seeds (ADR-006 §3): the config file's `[config]`
    /// table (+ serve's `--config` JSON). Write-through to the space's
    /// `agent_config` store at serve start — the per-rig lever, the
    /// config twin of `secret_overrides`. Also layered into `config`
    /// for `run`, which has no store.
    pub config_overrides: BTreeMap<String, Value>,
    /// Lib-mode consent delivery (ADR-011 §5.1, an ADR-009 §6 surface):
    /// the embedder receives each consent URL and owns opening the
    /// browser — the serve may be a headless daemon. None = system
    /// browser, then the host log.
    pub consent_hook: Option<crate::oauth::ConsentHook>,
    /// Lib-mode state delivery (ADR-006 §0, an ADR-009 §6 surface):
    /// called on the supervisor thread with each new `AgentState`.
    pub state_hook: Option<crate::serve::StateHook>,
}

impl Default for Config {
    fn default() -> Self {
        Config {
            addr: DEFAULT_ADDR.into(),
            agent_space: None,
            agent_name: LEGACY_AGENT_NAME.into(),
            agent_name_explicit: false,
            control_port: 7010,
            overlays: BTreeMap::new(),
            traces_dir: "traces".into(),
            retain_conversations_s: Some(60 * 86_400),
            retain_jobs_s: Some(30 * 86_400),
            max_trace_bytes: Some(1 << 30),
            kernel: None,
            config: BTreeMap::new(),
            secrets: BTreeMap::new(),
            secret_overrides: BTreeMap::new(),
            config_overrides: BTreeMap::new(),
            consent_hook: None,
            state_hook: None,
        }
    }
}

/// CLI-flag layer — every field `Some` shadows the file/default value.
#[derive(Debug, Default)]
pub struct CliOverrides {
    pub addr: Option<String>,
    pub space: Option<String>,
    pub agent_name: Option<String>,
    pub control_port: Option<u16>,
    pub traces_dir: Option<PathBuf>,
}

/// Programmatic construction for lib embedders (ADR-009 §6) — no
/// file, no env reads.
pub struct ConfigBuilder {
    cfg: Config,
}

impl ConfigBuilder {
    pub fn addr(mut self, v: impl Into<String>) -> Self {
        self.cfg.addr = v.into();
        self
    }

    pub fn agent_space(mut self, v: impl Into<String>) -> Self {
        self.cfg.agent_space = Some(v.into());
        self
    }

    pub fn agent_name(mut self, v: impl Into<String>) -> Self {
        self.cfg.agent_name = v.into();
        self.cfg.agent_name_explicit = true;
        self
    }

    pub fn control_port(mut self, v: u16) -> Self {
        self.cfg.control_port = v;
        self
    }

    /// Receive each OAuth consent URL instead of the host opening a
    /// browser (ADR-011 §5.1 transport A).
    pub fn consent_hook(
        mut self,
        f: impl Fn(crate::oauth::ConsentRequest) + Send + Sync + 'static,
    ) -> Self {
        self.cfg.consent_hook = Some(crate::oauth::ConsentHook(std::sync::Arc::new(f)));
        self
    }

    /// Receive each agent state change (ADR-006 §0): the handle exists
    /// before the agent space, so an embedder follows the boot here.
    pub fn state_hook(
        mut self,
        f: impl Fn(crate::serve::AgentState) + Send + Sync + 'static,
    ) -> Self {
        self.cfg.state_hook = Some(crate::serve::StateHook(std::sync::Arc::new(f)));
        self
    }

    /// Add one overlay (`name = spaceId`, strictly ids — ADR-009 §2).
    pub fn overlay(mut self, name: impl Into<String>, space_id: impl Into<String>) -> Self {
        self.cfg.overlays.insert(
            name.into(),
            Overlay {
                space: space_id.into(),
                invite: None,
            },
        );
        self
    }

    /// Overlay with a RequestToJoin invite for join-on-boot (§8).
    pub fn overlay_with_invite(
        mut self,
        name: impl Into<String>,
        space_id: impl Into<String>,
        invite: impl Into<String>,
    ) -> Self {
        self.cfg.overlays.insert(
            name.into(),
            Overlay {
                space: space_id.into(),
                invite: Some(invite.into()),
            },
        );
        self
    }

    pub fn traces_dir(mut self, v: impl Into<PathBuf>) -> Self {
        self.cfg.traces_dir = v.into();
        self
    }

    /// Explicit local kernel (dev); unset = the embedded kernel.
    pub fn kernel_path(mut self, v: impl Into<PathBuf>) -> Self {
        self.cfg.kernel = Some(v.into());
        self
    }

    /// One guest-visible config key (the `[config]` cascade layer).
    pub fn config_value(mut self, key: impl Into<String>, value: Value) -> Self {
        self.cfg.config.insert(key.into(), value);
        self
    }

    pub fn secret(mut self, key: impl Into<String>, value: impl Into<String>) -> Self {
        self.cfg.secrets.insert(key.into(), value.into());
        self
    }

    /// Hard secret seed — persisted device-locally at serve start,
    /// overwriting a stored value that differs (rotation); an empty
    /// value deletes the stored secret. See [`Config::secret_overrides`].
    pub fn secret_override(mut self, key: impl Into<String>, value: impl Into<String>) -> Self {
        self.cfg.secret_overrides.insert(key.into(), value.into());
        self
    }

    pub fn build(self) -> Config {
        self.cfg
    }
}

impl Config {
    pub fn builder() -> ConfigBuilder {
        ConfigBuilder {
            cfg: Config::default(),
        }
    }

    /// CLI entry: read `path` (or `./anybao.toml` when present — no
    /// file at all is fine) and resolve over the defaults. An explicit
    /// `--config-file` that doesn't exist is an error; the implicit
    /// default is optional. A [`SECRETS_ENV_FILE`] sibling of the
    /// config file (or in cwd when no config path resolves) is parsed
    /// into `secret_overrides` — the hard-seed rotation path. The same
    /// directory anchors a relative `paths.traces` (ADR-026 §1): the
    /// returned `traces_dir` is absolute.
    pub fn load(path: Option<&Path>) -> Result<Config> {
        let text = match path {
            Some(p) => Some(
                std::fs::read_to_string(p)
                    .with_context(|| format!("config file at {}", p.display()))?,
            ),
            None => {
                let p = Path::new(DEFAULT_CONFIG_FILE);
                p.exists().then(|| std::fs::read_to_string(p)).transpose()?
            }
        };
        let mut cfg = match text {
            Some(t) => Config::from_toml(&t)?,
            None => Config::default(),
        };
        let config_dir = path
            .and_then(Path::parent)
            .filter(|d| !d.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."));
        let secrets_path = config_dir.join(SECRETS_ENV_FILE);
        if let Ok(t) = std::fs::read_to_string(&secrets_path) {
            cfg.secret_overrides.append(&mut parse_secrets_env(&t));
        }
        cfg.traces_dir = absolute(config_dir.join(&cfg.traces_dir));
        Ok(cfg)
    }

    pub fn from_toml(text: &str) -> Result<Config> {
        let fc: FileConfig = toml::from_str(text).context("anybao.toml")?;
        Config::from_file(fc)
    }

    pub fn from_file(fc: FileConfig) -> Result<Config> {
        let mut c = Config::default();
        if let Some(addr) = fc.addr {
            c.addr = addr;
        }
        if let Some(space) = fc.agent.space {
            c.agent_space = Some(space);
        }
        if let Some(name) = fc.agent.name {
            c.agent_name = name;
            c.agent_name_explicit = true;
        }
        if let Some(port) = fc.agent.control_port {
            c.control_port = port;
        }
        c.overlays = fc
            .overlays
            .into_iter()
            .map(|(name, entry)| (name, entry.into()))
            .collect();
        if let Some(traces) = fc.paths.traces {
            c.traces_dir = traces;
        }
        if let Some(d) = fc.traces.retain_conversations {
            c.retain_conversations_s = parse_retention(&d)?;
        }
        if let Some(d) = fc.traces.retain_jobs {
            c.retain_jobs_s = parse_retention(&d)?;
        }
        if let Some(s) = fc.traces.max_bytes {
            c.max_trace_bytes = parse_size_bound(&s)?;
        }
        for (key, value) in fc.config {
            let value = toml_to_json(value)?;
            c.config.insert(key.clone(), value.clone());
            c.config_overrides.insert(key, value);
        }
        Ok(c)
    }

    pub fn apply(&mut self, o: CliOverrides) {
        if let Some(addr) = o.addr {
            self.addr = addr;
        }
        if let Some(space) = o.space {
            self.agent_space = Some(space);
        }
        if let Some(name) = o.agent_name {
            self.agent_name = name;
            self.agent_name_explicit = true;
        }
        if let Some(port) = o.control_port {
            self.control_port = port;
        }
        if let Some(traces) = o.traces_dir {
            // typed on the command line: relative to the cwd, not the file
            self.traces_dir = absolute(traces);
        }
    }
}

/// `path` anchored at the cwd when relative (no canonicalize: the
/// directory need not exist yet — serve creates it).
fn absolute(path: PathBuf) -> PathBuf {
    if path.is_absolute() {
        path
    } else {
        std::env::current_dir().unwrap_or_default().join(path)
    }
}

/// Config soft seeds (ADR-006 §3): what a FRESH bao space gets in its
/// `agent_config` store, sourced from `config_defaults.json` (embedded
/// at build — data, not Rust literals). Persisted only for keys with no
/// row; an existing space keeps its rows, so editing the json changes
/// new spaces, not running ones (`config.set` does that). `anyrt run`
/// (no store) reads them directly.
pub const CONFIG_DEFAULTS: &str = include_str!("config_defaults.json");

/// The soft seeds as a map.
pub fn config_defaults() -> BTreeMap<String, Value> {
    serde_json::from_str(CONFIG_DEFAULTS).expect("config_defaults.json is valid JSON")
}

/// Secret refs with env seeding + device-local persistence: (secrets-map
/// ref / config record key, seeding env var). One list drives both
/// [`bootstrap_maps`] (env → `secrets`) and serve's device-local store
/// (ADR-006 §3). LLM/search providers plus connector keys for the
/// connectors overlay (ADR-008 §1: the secret-ref pattern needs no new
/// mechanism per provider — a new connector is one line here).
/// The dotenv-style hard-seed file picked up from the config file's
/// directory (fallback: cwd). Lines are `ref=value` keyed by the SECRET
/// REF itself (`connector.key.linear=lin_…`), not env-var names; `#`
/// comments and blank lines ignored, optional single/double quotes
/// stripped. Ref names are open — unknown refs are stored too, so a new
/// connector needs no runtime change. An EMPTY value deletes the stored
/// secret (explicit revoke). `--secrets-file` feeds the same map from
/// an explicit path (flag wins on duplicate refs). This is the
/// pre-secret-system shortcut: values sit in plaintext — keep the file
/// out of version control.
pub const SECRETS_ENV_FILE: &str = ".connectors.env";

/// Parse [`SECRETS_ENV_FILE`] content → hard-seed map. Malformed lines
/// (no `=`) are skipped.
pub fn parse_secrets_env(text: &str) -> BTreeMap<String, String> {
    let mut map = BTreeMap::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim();
        if key.is_empty() {
            continue;
        }
        let value = value.trim();
        let value = value
            .strip_prefix('"')
            .and_then(|v| v.strip_suffix('"'))
            .or_else(|| value.strip_prefix('\'').and_then(|v| v.strip_suffix('\'')))
            .unwrap_or(value);
        map.insert(key.to_string(), value.to_string());
    }
    map
}

/// Guest-config seeds: layer `CONFIG_DEFAULTS` under existing keys
/// (`addr` is runtime wiring — `runtime.get`, never a config key). Secrets do NOT come from env
/// (removed 2026-07-28) — soft seeds enter via `Config::secrets`
/// (embedder-fed, e.g. bundled demo keys), hard seeds via
/// `secret_overrides` / [`SECRETS_ENV_FILE`].
pub fn bootstrap_maps(config: &mut BTreeMap<String, Value>, _addr: &str) {
    for (key, value) in config_defaults() {
        config.entry(key).or_insert(value);
    }
}

/// [`bootstrap_maps`] over a whole [`Config`] — the embedder's form.
pub fn bootstrap(cfg: &mut Config) {
    let addr = cfg.addr.clone();
    bootstrap_maps(&mut cfg.config, &addr);
}

/// TOML → JSON for the `[config]` guest layer. Datetimes are rejected —
/// no guest config key is a date, and letting one through would leak
/// toml's private serialization shape into `config.get`.
fn toml_to_json(v: toml::Value) -> Result<Value> {
    Ok(match v {
        toml::Value::String(s) => Value::String(s),
        toml::Value::Integer(i) => Value::from(i),
        toml::Value::Float(f) => Value::from(f),
        toml::Value::Boolean(b) => Value::Bool(b),
        toml::Value::Datetime(d) => bail!("datetime not allowed in [config]: {d}"),
        toml::Value::Array(items) => Value::Array(
            items
                .into_iter()
                .map(toml_to_json)
                .collect::<Result<Vec<_>>>()?,
        ),
        toml::Value::Table(t) => Value::Object(
            t.into_iter()
                .map(|(k, v)| Ok((k, toml_to_json(v)?)))
                .collect::<Result<serde_json::Map<_, _>>>()?,
        ),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const FULL: &str = r#"
addr = "http://127.0.0.1:9999"

[agent]
space = "myspace"
name = "mybot"
control_port = 7777

[overlays]
agent = "bafyagent"
std = "bafystd"

[paths]
traces = "t"

[config]
"agent.persona" = "terse"
"llm.tier.chat" = { provider = "anthropic", model = "m" }
"#;

    #[test]
    fn size_bound_units() {
        assert_eq!(parse_size_bound("1g").unwrap(), Some(1 << 30));
        assert_eq!(parse_size_bound("512m").unwrap(), Some(512 << 20));
        assert_eq!(parse_size_bound("200k").unwrap(), Some(200 << 10));
        assert_eq!(parse_size_bound("4096").unwrap(), Some(4096));
        assert_eq!(parse_size_bound("2GiB").unwrap(), Some(2 << 30));
        assert_eq!(parse_size_bound("never").unwrap(), None);
        assert!(parse_size_bound("0").is_err());
        assert!(parse_size_bound("1x").is_err());
        assert!(parse_size_bound("g").is_err());
        // defaults: 60d / 30d / 1 GiB; the toml overrides each
        let c =
            Config::from_toml("addr = \"http://127.0.0.1:1\"\n[agent]\nspace = \"s\"\n").unwrap();
        assert_eq!(c.max_trace_bytes, Some(1 << 30));
        let c = Config::from_toml(
            "addr = \"http://127.0.0.1:1\"\n[agent]\nspace = \"s\"\n[traces]\nmax_bytes = \"never\"\nretain_jobs = \"7d\"\n",
        )
        .unwrap();
        assert_eq!(c.max_trace_bytes, None);
        assert_eq!(c.retain_jobs_s, Some(7 * 86_400));
    }

    #[test]
    fn full_example_parses() {
        let c = Config::from_toml(FULL).unwrap();
        assert_eq!(c.addr, "http://127.0.0.1:9999");
        assert_eq!(c.agent_space.as_deref(), Some("myspace"));
        assert_eq!(c.agent_name, "mybot");
        assert_eq!(c.control_port, 7777);
        assert_eq!(c.overlays["agent"].space, "bafyagent");
        assert_eq!(c.overlays["agent"].invite, None);
        assert_eq!(c.overlays["std"].space, "bafystd");
        assert_eq!(c.traces_dir, PathBuf::from("t"));
        assert_eq!(c.config["agent.persona"], json!("terse"));
        assert_eq!(
            c.config["llm.tier.chat"],
            json!({"provider": "anthropic", "model": "m"})
        );
    }

    #[test]
    fn empty_file_is_all_defaults() {
        let c = Config::from_toml("").unwrap();
        assert_eq!(c.addr, DEFAULT_ADDR);
        assert_eq!(c.agent_space, None);
        assert_eq!(c.agent_name, "bao");
        assert!(!c.agent_name_explicit);
        assert_eq!(resolve_display_name(None, &c), DEFAULT_AGENT_DISPLAY_NAME);
        assert_eq!(c.control_port, 7010);
        assert!(c.overlays.is_empty());
        assert_eq!(c.traces_dir, PathBuf::from("traces"));
        assert_eq!(c.kernel, None); // no override: kernel comes from the space
    }

    #[test]
    fn normalize_and_resolve_display_name() {
        assert_eq!(
            normalize_display_name("  Nova \n  Bot  ").as_deref(),
            Some("Nova Bot")
        );
        assert_eq!(normalize_display_name("   \t\n  "), None);
        assert_eq!(normalize_display_name("trigger:gmail"), None);
        assert_eq!(normalize_display_name("TRIGGER:daily"), None);
        assert_eq!(
            normalize_display_name(&"a".repeat(64)).as_deref(),
            Some("a".repeat(64).as_str())
        );
        assert_eq!(normalize_display_name(&"a".repeat(65)), None);
        // 65 4-byte emoji exceeds both char and byte cap; 64 4-byte emoji = 256 bytes (ok)
        let emoji64 = "🦊".repeat(64);
        assert_eq!(
            normalize_display_name(&emoji64).as_deref(),
            Some(emoji64.as_str())
        );
        let mut cfg = Config::default();
        assert_eq!(resolve_display_name(None, &cfg), "Ally");
        assert_eq!(resolve_display_name(Some(&json!("  Momo  ")), &cfg), "Momo");
        assert_eq!(
            resolve_display_name(Some(&json!("trigger:x")), &cfg),
            "Ally"
        );
        cfg.agent_name = "mybot".into();
        cfg.agent_name_explicit = true;
        assert_eq!(resolve_display_name(None, &cfg), "mybot");
        assert_eq!(resolve_display_name(Some(&json!("Nova")), &cfg), "Nova");
    }

    /// `load` anchors `paths.traces` at the config file's directory —
    /// the default included — so an embedder's config with no `[paths]`
    /// section works from any cwd (BOB-112). Absolute stays absolute.
    #[test]
    fn load_anchors_traces_dir_at_the_config_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("anybao.toml");

        std::fs::write(&path, "").unwrap();
        let c = Config::load(Some(&path)).unwrap();
        assert_eq!(c.traces_dir, dir.path().join("traces"));

        std::fs::write(&path, "[paths]\ntraces = \"t\"\n").unwrap();
        let c = Config::load(Some(&path)).unwrap();
        assert_eq!(c.traces_dir, dir.path().join("t"));

        let abs = dir.path().join("elsewhere");
        std::fs::write(&path, format!("[paths]\ntraces = {:?}\n", abs)).unwrap();
        let c = Config::load(Some(&path)).unwrap();
        assert_eq!(c.traces_dir, abs);

        // a CLI --traces-dir is relative to the cwd, not the file
        let mut c = Config::load(Some(&path)).unwrap();
        c.apply(CliOverrides {
            traces_dir: Some("cli-traces".into()),
            ..Default::default()
        });
        assert_eq!(
            c.traces_dir,
            std::env::current_dir().unwrap().join("cli-traces")
        );
    }

    #[test]
    fn unknown_keys_fail_loudly() {
        assert!(Config::from_toml("adr = \"typo\"").is_err());
        assert!(Config::from_toml("[agent]\nspaec = \"x\"").is_err());
        assert!(Config::from_toml("[paths]\ntrace = \"x\"").is_err());
    }

    #[test]
    fn secrets_env_parses_generically() {
        let m = parse_secrets_env(
            "# comment\n\
             connector.key.linear=lin_123\n\
             connector.key.github = \"gho_456\"  \n\
             connector.key.customxyz='abc'\n\
             connector.key.granola=\n\
             malformed line\n\
             =novalue\n\
             \n\
             llm.key.anthropic=sk-ant-1",
        );
        assert_eq!(m["connector.key.linear"], "lin_123");
        assert_eq!(m["connector.key.github"], "gho_456"); // quotes stripped
        assert_eq!(m["connector.key.customxyz"], "abc"); // unknown ref accepted
        assert_eq!(m["connector.key.granola"], ""); // empty = delete request
        assert_eq!(m["llm.key.anthropic"], "sk-ant-1");
        assert_eq!(m.len(), 5); // malformed + keyless lines skipped
    }

    #[test]
    fn load_picks_up_secrets_env_beside_config_file() {
        let dir = tempfile::tempdir().unwrap();
        let cfg_path = dir.path().join("anybao.toml");
        std::fs::write(&cfg_path, "[agent]\nspace = \"s\"\n").unwrap();
        std::fs::write(
            dir.path().join(SECRETS_ENV_FILE),
            "connector.key.linear=lin_999\n",
        )
        .unwrap();
        let c = Config::load(Some(&cfg_path)).unwrap();
        assert_eq!(c.secret_overrides["connector.key.linear"], "lin_999");
        assert!(c.secrets.is_empty()); // hard seeds land in overrides only
    }

    #[test]
    fn load_without_secrets_file_leaves_overrides_empty() {
        let dir = tempfile::tempdir().unwrap();
        let cfg_path = dir.path().join("anybao.toml");
        std::fs::write(&cfg_path, "").unwrap();
        let c = Config::load(Some(&cfg_path)).unwrap();
        assert!(c.secret_overrides.is_empty());
    }

    #[test]
    fn overlay_table_form_carries_invite() {
        let c = Config::from_toml(
            "[overlays]\nagent = { space = \"bafy1\", invite = \"tok\" }\nstd = \"bafy2\"",
        )
        .unwrap();
        assert_eq!(
            c.overlays["agent"],
            Overlay {
                space: "bafy1".into(),
                invite: Some("tok".into())
            }
        );
        assert_eq!(c.overlays["std"].space, "bafy2");
        assert_eq!(c.overlays["std"].invite, None);
        // a typo'd key inside the table still fails loudly
        assert!(Config::from_toml("[overlays]\nagent = { spaec = \"x\" }").is_err());
    }

    #[test]
    fn bootstrap_layers_defaults_under_existing_keys() {
        let mut c = Config::builder()
            .addr("http://x:1")
            .config_value("llm.tier.codegen", json!({"provider": "mine"}))
            .build();
        bootstrap(&mut c);
        // existing key wins; absent defaults land; addr is NOT a config key
        assert_eq!(c.config["llm.tier.codegen"]["provider"], json!("mine"));
        assert!(c.config.contains_key("llm.tier.classify"));
        assert!(!c.config.contains_key("any.base_url"));
    }

    #[test]
    fn cli_overrides_shadow_file() {
        let mut c = Config::from_toml(FULL).unwrap();
        c.apply(CliOverrides {
            addr: Some("http://cli:1".into()),
            control_port: Some(1),
            ..Default::default()
        });
        assert_eq!(c.addr, "http://cli:1"); // CLI wins
        assert_eq!(c.control_port, 1);
        assert_eq!(c.agent_space.as_deref(), Some("myspace")); // untouched flags keep file value
    }

    #[test]
    fn config_table_seeds_under_json_overrides() {
        // cascade: [config] table < --config JSON (insert overwrites)
        let mut c = Config::from_toml(FULL).unwrap();
        c.config.insert("agent.persona".into(), json!("verbose"));
        assert_eq!(c.config["agent.persona"], json!("verbose"));
        assert_eq!(c.config["llm.tier.chat"]["provider"], json!("anthropic"));
    }

    #[test]
    fn datetime_in_config_rejected() {
        let e = Config::from_toml("[config]\n\"a.b\" = 1979-05-27").unwrap_err();
        assert!(e.to_string().contains("datetime"), "{e}");
    }
}
