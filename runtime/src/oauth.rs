//! Managed OAuth credentials (ADR-011): provider descriptors and the
//! host-held token lifecycle behind `connector.oauth.<provider>` refs.
//! Custody rule (ADR-011 §1): no token — access, refresh, or
//! authorization code — is ever returned to guest code, written to a
//! synced field, or recorded in a trace. The broker resolves managed
//! refs through `OauthState` at injection time (ADR-011 §6); this
//! module owns the state and the refresh-token exchange.

use crate::broker::EffectFailure;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

/// Managed refs live under this namespace; the suffix is the provider
/// handle, dotted sub-refs are its stored pieces (ADR-011 §3).
pub const OAUTH_REF_PREFIX: &str = "connector.oauth.";

/// Built-in provider table (ADR-011 §2) — host-only data, never merged
/// into guest-readable config (the MODEL_PRICING route, not the
/// config_defaults one).
const PROVIDERS: &str = include_str!("oauth_providers.json");

/// Inject the cached token only while it outlives this margin; below
/// it, refresh first (ADR-011 §6).
const EXPIRY_MARGIN_S: f64 = 120.0;

const TOKEN_TIMEOUT_S: u64 = 30;

/// The consent receiver's fixed lifetime (ADR-011 §5): it outlives a
/// timed-out `connect` — slow consent is the common case — and dies at
/// window end regardless.
const CONSENT_WINDOW_S: f64 = 300.0;

/// `oauth.connect`'s default blocking wait (ADR-011 §5, resolved Q3);
/// afterwards the guest polls `oauth.status`.
const CONNECT_TIMEOUT_S: f64 = 120.0;

#[derive(Debug, Clone, serde::Deserialize)]
pub struct ProviderDescriptor {
    pub authorize_url: String,
    pub token_url: String,
    #[serde(default)]
    pub revoke_url: String,
    #[serde(default)]
    pub auth_params: BTreeMap<String, String>,
    #[serde(default)]
    pub default_scopes: Vec<String>,
    #[serde(default)]
    pub rotates_refresh_token: bool,
    #[serde(default = "client_auth_default")]
    pub client_auth: String,
    /// The scopes that make the provider name the account in the token
    /// response. The host adds them to the scopes of a declared grant
    /// (ADR-036 §4).
    #[serde(default)]
    pub identity_scopes: Vec<String>,
    /// The authorize parameter that preselects an account. A consent
    /// for a second grant sends the connected address in it.
    #[serde(default)]
    pub login_hint_param: String,
    /// The revoke endpoint ends one token, not every grant the user gave
    /// this client (ADR-036 §4). False: only a full disconnect revokes.
    #[serde(default)]
    pub revoke_is_per_token: bool,
}

/// The stored key of one grant (ADR-036 §4): the base grant keeps the
/// handle (`connector.oauth.<provider>`, ADR-011 §3), so a runtime older
/// than grants reads it and nothing else; another grant adds its name.
/// The token cache and the refresh gate use the same key.
pub fn grant_key(handle: &str, grant: Option<&str>) -> String {
    match grant {
        Some(g) => format!("{handle}.{g}"),
        None => handle.to_string(),
    }
}

/// One account of a provider (ADR-011 §11.2): where its rows live.
#[derive(Debug, Clone, PartialEq)]
pub struct Account {
    /// The handle its rows hang from: `connector.oauth.<provider>` for
    /// the first slot (the rows from before §11, never moved), else
    /// `connector.oauth.<provider>:<slot>`.
    pub handle: String,
    /// None: the first slot of a provider that named no address.
    pub address: Option<String>,
}

/// The slot id of an address (ADR-011 §11.2): it derives from the
/// address alone, so two devices that connect two accounts write
/// different rows, and it fits a record id (an address does not).
pub fn slot_of(address: &str) -> String {
    hex::encode(Sha256::digest(address.to_lowercase().as_bytes()))[..16].to_string()
}

/// One OAuth client (ADR-011 §13.1). The id names it: the same id with
/// another secret is the same client with a rotated secret. The secret
/// of a public client proves nothing (§3).
#[derive(Debug, Clone, PartialEq)]
pub struct OauthClient {
    pub id: String,
    pub secret: String,
}

/// What one `oauth.connect` asks for.
pub struct ConnectAsk {
    /// The account the caller means: a hint to the provider. The
    /// address in the token response decides where the grant is stored.
    pub account: Option<String>,
    /// None = the base grant.
    pub grant: Option<String>,
    pub scopes: ConsentScopes,
    /// The declared grants that are not the base grant. A base consent
    /// on another client ends the ones its account holds (ADR-011 §13.5).
    pub other_grants: Vec<String>,
}

/// The scopes one consent asks for.
pub enum ConsentScopes {
    /// A ref with no declared grants: the guest's list, else the
    /// descriptor's `default_scopes` (ADR-011 §5).
    Undeclared(Option<Vec<String>>),
    /// A declared grant: exactly its scopes, plus the descriptor's
    /// identity scopes (ADR-036 §4).
    Declared(Vec<String>),
}

fn client_auth_default() -> String {
    "post_body".into()
}

pub fn builtin_providers() -> BTreeMap<String, ProviderDescriptor> {
    serde_json::from_str(PROVIDERS).expect("oauth_providers.json is valid JSON")
}

/// Write path into the device-local secret store (ADR-006 §3). serve
/// implements it over the any client + secrets object; `anyrt run` (and
/// degraded no-store serve) has None — flows work in-memory only and
/// nothing survives the process.
pub trait SecretPersist: Send + Sync {
    /// Device-local secret value; empty string deletes the stored value.
    fn persist_secret(&self, key: &str, value: &str) -> anyhow::Result<()>;
    /// Non-secret synced metadata record `{key, value}` (ADR-011 §3:
    /// `.granted_scopes` / `.account`).
    fn persist_meta(&self, key: &str, value: &Value) -> anyhow::Result<()>;
}

struct CachedToken {
    access: String,
    expires_at: f64,
}

/// What the host hands the human (ADR-011 §1 corollary: the guest
/// never sees the consent URL — URL delivery through the model would
/// make the phishing surface model-writable).
pub struct ConsentRequest {
    pub provider: String,
    pub url: String,
}

/// Lib-mode consent delivery (ADR-011 §5.1 transport A; ADR-009 §6
/// surface): the embedder owns opening the browser — the serve may be
/// a headless daemon.
#[derive(Clone)]
pub struct ConsentHook(pub Arc<dyn Fn(ConsentRequest) + Send + Sync>);

impl std::fmt::Debug for ConsentHook {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("ConsentHook(..)")
    }
}

#[derive(Clone)]
struct FlowOutcome {
    granted_scopes: Vec<String>,
    account: Option<String>,
    /// The grants a reconnect on another client ended (ADR-011 §13.5).
    ended: Vec<String>,
}

enum FlowState {
    Pending,
    Done(Result<FlowOutcome, (String, String)>),
}

/// One consent flow: the joinable wait handle `connect` blocks on.
/// The receiver thread owns the listener; this is only the outcome.
struct ConsentFlow {
    state: Mutex<FlowState>,
    cond: Condvar,
    /// What the consent was opened for: the account hint (lowercase)
    /// and the grant. Another `connect` joins only the same ask.
    account: Option<String>,
    grant: Option<String>,
}

/// What the receiver thread needs from its spawn site.
struct FlowParams {
    provider: String,
    /// None = the base grant.
    grant: Option<String>,
    desc: ProviderDescriptor,
    redirect_uri: String,
    verifier: String,
    state_tok: String,
    /// The client of this consent (ADR-011 §13.2): held here, used for
    /// the exchange, and written to no row before the exchange succeeds.
    client: OauthClient,
    /// The client is not the seeded one: the exchange stores it in the
    /// slot of the account (§13.3).
    store_client: bool,
    /// `ConnectAsk::other_grants`.
    other_grants: Vec<String>,
}

/// One per process, shared across runs/threads: per-run broker
/// snapshots never hold oauth material (`seed` drains it), and the
/// access-token cache is process-wide (ADR-011 §3 — Google caps live
/// tokens per client; a per-run cache would mint one per run).
pub struct OauthState {
    pub providers: BTreeMap<String, ProviderDescriptor>,
    /// `connector.oauth.*` sub-ref values — the authoritative live copy.
    secrets: Mutex<BTreeMap<String, String>>,
    /// The secrets store (ADR-021 §4): a sub-ref absent from the live
    /// copy is read from the row — `.client_id`/`.client_secret`
    /// entered through the UI are ordinary rows, no restart.
    pub source: Option<Arc<dyn crate::broker::SecretSource>>,
    /// Access tokens by grant key (`grant_key`; the base grant's is the
    /// handle ref, `connector.oauth.google`).
    tokens: Mutex<BTreeMap<String, CachedToken>>,
    /// Single-flight refresh gate per grant key (ADR-011 §6).
    flight: Mutex<BTreeMap<String, Arc<Mutex<()>>>>,
    /// Held while a grant is tested and written (ADR-011 §6): the answer
    /// of a provider can come after a disconnect or a reconnect. Never
    /// held across a call to a provider.
    commit: Mutex<()>,
    /// The pending consent flow of each provider (ADR-011 §5, §11.4):
    /// a concurrent connect for the same account and grant JOINS the
    /// flow here instead of spawning a second receiver; entries leave
    /// on completion.
    flows: Mutex<BTreeMap<String, Arc<ConsentFlow>>>,
    /// Non-secret grant metadata by sub-ref (`.granted_scopes` /
    /// `.account`) — mirrors the synced store records.
    meta: Mutex<BTreeMap<String, Value>>,
    pub persist: Option<Box<dyn SecretPersist>>,
    /// Wiring sets these before the Arc: lib-mode consent delivery and
    /// the serve shutdown flag flow threads observe.
    pub consent: Option<ConsentHook>,
    pub shutdown: Arc<AtomicBool>,
    /// Long-lived client for token-endpoint calls.
    agent: ureq::Agent,
}

fn now_s() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs_f64()
}

fn fail(type_: &str, message: String) -> EffectFailure {
    EffectFailure {
        type_: type_.into(),
        message,
    }
}

impl OauthState {
    pub fn new(
        providers: BTreeMap<String, ProviderDescriptor>,
        persist: Option<Box<dyn SecretPersist>>,
    ) -> Self {
        OauthState {
            providers,
            secrets: Mutex::new(BTreeMap::new()),
            source: None,
            tokens: Mutex::new(BTreeMap::new()),
            flight: Mutex::new(BTreeMap::new()),
            commit: Mutex::new(()),
            flows: Mutex::new(BTreeMap::new()),
            meta: Mutex::new(BTreeMap::new()),
            persist,
            consent: None,
            shutdown: Arc::new(AtomicBool::new(false)),
            agent: crate::net::agent(
                ureq::Agent::config_builder()
                    // a non-2xx carries the provider's error code in its
                    // body: read here as data, never a bare status
                    .http_status_as_error(false)
                    .build(),
            ),
        }
    }

    /// POST a form to a provider endpoint under `TOKEN_TIMEOUT_S`: the
    /// status and the body as JSON (`Null` when it is not JSON).
    fn post_form(&self, url: &str, form: &[(&str, &str)]) -> Result<(u16, Value), ureq::Error> {
        let mut resp = self
            .agent
            .post(url)
            .config()
            .timeout_global(Some(Duration::from_secs(TOKEN_TIMEOUT_S)))
            .build()
            .send_form(form.iter().copied())?;
        let text = resp.body_mut().read_to_string().unwrap_or_default();
        Ok((
            resp.status().as_u16(),
            serde_json::from_str(&text).unwrap_or(Value::Null),
        ))
    }

    /// The seeded client (ADR-011 §13.1): the self-hosted override, in
    /// the secret rows of the provider. `secret` asks the store first,
    /// so a change in Credentials is read on the next use (ADR-021 §4).
    fn seeded_client(&self, provider: &str) -> Option<OauthClient> {
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        let id = self
            .secret(&format!("{handle}.client_id"))
            .filter(|s| !s.is_empty())?;
        Some(OauthClient {
            id,
            secret: self
                .secret(&format!("{handle}.client_secret"))
                .unwrap_or_default(),
        })
    }

    /// A metadata value as the store holds it now, else the copy this
    /// runtime loaded at boot or wrote itself. The store answers first:
    /// another device can reconnect an account on another client while
    /// this one runs (ADR-011 §13.4).
    fn stored_meta_str(&self, key: &str) -> Option<String> {
        let stored = self
            .source
            .as_ref()
            .and_then(|src| src.read_row(key).ok().flatten())
            .and_then(|row| row["meta"]["value"].as_str().map(str::to_string));
        stored
            .or_else(|| self.meta_str(key))
            .filter(|s| !s.is_empty())
    }

    /// The client of an account (ADR-011 §13.1): the pair in its slot,
    /// else the seeded client. Every grant of the account refreshes
    /// with it (§13.4).
    fn account_client(&self, provider: &str, account: &Account) -> Option<OauthClient> {
        match self.stored_meta_str(&format!("{}.client_id", account.handle)) {
            Some(id) => Some(OauthClient {
                id,
                secret: self
                    .stored_meta_str(&format!("{}.client_secret", account.handle))
                    .unwrap_or_default(),
            }),
            None => self.seeded_client(provider),
        }
    }

    /// Write the client a consent ran on into the slot of its account
    /// (ADR-011 §13.3). `None`: the consent ran on the seeded client,
    /// which is never copied — a pair from an earlier consent goes.
    fn store_account_client(&self, handle: &str, client: Option<&OauthClient>) {
        let pair = [
            ("client_id", client.map(|c| &c.id)),
            ("client_secret", client.map(|c| &c.secret)),
        ];
        for (sub, value) in pair {
            let key = format!("{handle}.{sub}");
            match value {
                Some(v) => self.write_meta(&key, json!(v)),
                None => self.clear_meta(&key),
            }
        }
    }

    /// Grant metadata loaded back from the store at boot (serve).
    pub fn seed_meta(&self, key: &str, value: Value) {
        self.meta
            .lock()
            .expect("oauth meta lock poisoned")
            .insert(key.to_string(), value);
    }

    /// Drain every `connector.oauth.*` entry OUT of the map brokers are
    /// cloned from (ADR-011 §4/§6): a per-run secret snapshot never
    /// contains a refresh token, so the static injection path
    /// structurally cannot leak one.
    pub fn seed(&self, secrets: &mut BTreeMap<String, String>) {
        let mut own = self.secrets.lock().expect("oauth secrets lock poisoned");
        let keys: Vec<String> = secrets
            .keys()
            .filter(|k| k.starts_with(OAUTH_REF_PREFIX))
            .cloned()
            .collect();
        for k in keys {
            if let Some(v) = secrets.remove(&k) {
                own.insert(k, v);
            }
        }
    }

    /// The store is the truth when there is one (ADR-021 §4): a
    /// `.client_id`/`.client_secret` rotated through the UI must not be
    /// shadowed by the boot-loaded live copy. The live map answers only
    /// without a store (no-store mode) or when the store is unreachable.
    pub fn secret(&self, key: &str) -> Option<String> {
        if let Some(src) = &self.source {
            if let Ok(v) = src.read(key) {
                return v;
            }
        }
        self.secrets
            .lock()
            .expect("oauth secrets lock poisoned")
            .get(key)
            .cloned()
    }

    /// The cached access token under a grant key, if it outlives the
    /// margin.
    pub fn fresh_token(&self, key: &str) -> Option<String> {
        let tokens = self.tokens.lock().expect("oauth tokens lock poisoned");
        let tok = tokens.get(key)?;
        (tok.expires_at - now_s() > EXPIRY_MARGIN_S).then(|| tok.access.clone())
    }

    pub fn flight_gate(&self, key: &str) -> Arc<Mutex<()>> {
        self.flight
            .lock()
            .expect("oauth flight lock poisoned")
            .entry(key.to_string())
            .or_default()
            .clone()
    }

    /// The typed miss of a grant with no token (ADR-036 §2).
    pub fn no_token(provider: &str, account: &Account, grant: Option<&str>) -> EffectFailure {
        let who = match &account.address {
            Some(a) => format!("{provider} account {a}"),
            None => provider.to_string(),
        };
        match grant {
            None => fail(
                "not_connected",
                format!("{who} is not connected — run the provider's connect first"),
            ),
            Some(g) => fail(
                "grant_required",
                format!(
                    "the {g:?} grant of {who} is not enabled — ask the user, then run \
                     the provider's connect with grant={g:?}"
                ),
            ),
        }
    }

    /// The typed refusal of ADR-011 §13.5: a grant that is not the base
    /// grant never changes the client of its account.
    fn client_changed(provider: &str, account: &Account, grant: &str) -> EffectFailure {
        let who = account.address.as_deref().unwrap_or("this account");
        fail(
            "client_changed",
            format!(
                "{provider} account {who} is connected through an earlier OAuth client — \
                 reconnect it first (the provider's connect with account={who:?} and no \
                 grant), then run connect with grant={grant:?} again"
            ),
        )
    }

    /// The account has a client, and it is not `client`.
    fn on_another_client(&self, provider: &str, account: &Account, client: &OauthClient) -> bool {
        self.account_client(provider, account)
            .is_some_and(|own| own.id != client.id)
    }

    fn meta_str(&self, key: &str) -> Option<String> {
        self.meta
            .lock()
            .expect("oauth meta lock poisoned")
            .get(key)
            .and_then(|v| v.as_str().map(str::to_string))
    }

    fn write_meta(&self, key: &str, value: Value) {
        self.meta
            .lock()
            .expect("oauth meta lock poisoned")
            .insert(key.to_string(), value.clone());
        if let Some(p) = &self.persist {
            if let Err(e) = p.persist_meta(key, &value) {
                tracing::warn!("oauth: could not persist {key} ({e})");
            }
        }
    }

    /// The handle of the rows of `address` (ADR-011 §11.2): the first
    /// slot when it is the account of the rows from before §11, else
    /// the slot of the address.
    fn handle_of(&self, provider: &str, address: &str) -> String {
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        match self.meta_str(&format!("{handle}.account")) {
            Some(first) if first.eq_ignore_ascii_case(address) => handle,
            _ => format!("{handle}:{}", slot_of(address)),
        }
    }

    /// The accounts this runtime knows of, the first slot first and the
    /// rest by address: read
    /// from the metadata rows, with no store read (a request resolves
    /// its account on every call). An account connected on another
    /// device after boot is not in it until a restart; a request that
    /// names that account still reaches its rows.
    pub fn accounts(&self, provider: &str) -> Vec<Account> {
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        let meta = self.meta.lock().expect("oauth meta lock poisoned");
        let mut out = Vec::new();
        let first = meta
            .get(&format!("{handle}.account"))
            .and_then(|v| v.as_str().map(str::to_string));
        if first.is_some() || meta.contains_key(&format!("{handle}.granted_scopes")) {
            out.push(Account {
                handle: handle.clone(),
                address: first,
            });
        }
        let prefix = format!("{handle}:");
        let mut slots = Vec::new();
        for (key, value) in meta.range(prefix.clone()..) {
            let Some(rest) = key.strip_prefix(&prefix) else {
                break;
            };
            // `<slot>.account`, not a row of one of the slot's grants
            let slot = rest.strip_suffix(".account").filter(|s| !s.contains('.'));
            if let (Some(slot), Some(address)) = (slot, value.as_str()) {
                slots.push(Account {
                    handle: format!("{prefix}{slot}"),
                    address: Some(address.to_string()),
                });
            }
        }
        // by address: the order of the slot ids means nothing to a reader
        slots.sort_by_key(|a| a.address.as_deref().map(str::to_lowercase));
        out.extend(slots);
        out
    }

    /// The account a request means (ADR-011 §11.1, §11.3). With an
    /// address: its rows, connected or not — the miss is the caller's
    /// typed `not_connected`. With none, the default account: the
    /// default row, else the first slot, else the only account; more
    /// than one and no default is typed `account_required`.
    pub fn resolve_account(
        &self,
        provider: &str,
        account: Option<&str>,
    ) -> Result<Account, EffectFailure> {
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        if let Some(address) = account.map(str::trim).filter(|a| !a.is_empty()) {
            return Ok(Account {
                handle: self.handle_of(provider, address),
                address: Some(address.to_lowercase()),
            });
        }
        let known = self.accounts(provider);
        let named = |address: &str| {
            known.iter().find(|k| {
                k.address
                    .as_deref()
                    .is_some_and(|a| a.eq_ignore_ascii_case(address))
            })
        };
        if let Some(found) = self
            .meta_str(&format!("{handle}.default"))
            .and_then(|d| named(&d))
        {
            return Ok(found.clone());
        }
        if let Some(first) = known.iter().find(|k| k.handle == handle) {
            return Ok(first.clone());
        }
        match known.as_slice() {
            // nothing is connected: the first slot, and its miss
            [] => Ok(Account {
                handle,
                address: None,
            }),
            [only] => Ok(only.clone()),
            many => Err(fail(
                "account_required",
                format!(
                    "{provider} has more than one connected account and no default — \
                     pass `account`: {}",
                    Self::addresses(many)
                ),
            )),
        }
    }

    fn addresses(accounts: &[Account]) -> String {
        accounts
            .iter()
            .filter_map(|a| a.address.as_deref())
            .collect::<Vec<_>>()
            .join(", ")
    }

    /// `oauth.set_default` (ADR-011 §11.4): the account a request with
    /// no `account` reads from here on.
    pub fn set_default(&self, provider: &str, account: &str) -> Result<Value, EffectFailure> {
        if !self.providers.contains_key(provider) {
            return Err(fail(
                "not_configured",
                format!("no oauth provider {provider:?}"),
            ));
        }
        let target = self.resolve_account(provider, Some(account))?;
        if account.trim().is_empty() || self.secret(&format!("{}.refresh", target.handle)).is_none()
        {
            return Err(Self::no_token(provider, &target, None));
        }
        self.write_meta(
            &format!("{OAUTH_REF_PREFIX}{provider}.default"),
            json!(target.address),
        );
        Ok(json!({"ok": true, "provider": provider, "account": target.address}))
    }

    /// The refresh-token exchange (ADR-011 §6): rotation-safe persist
    /// (new refresh token stored BEFORE the new access token is
    /// published), `invalid_grant` handled as a lifecycle event.
    /// Returns the effect output `{ok, expiresAt, scope, rotated}` —
    /// no token material. `grant`: None = the base grant.
    ///
    /// An answer about a token that is no longer the stored one changes
    /// nothing. The refresh then runs once more with the stored token; a
    /// grant that a disconnect ended fails there as not connected.
    pub fn refresh(
        &self,
        provider: &str,
        account: &Account,
        grant: Option<&str>,
    ) -> Result<Value, EffectFailure> {
        for _ in 0..2 {
            if let Some(out) = self.refresh_stored(provider, account, grant)? {
                return Ok(out);
            }
            tracing::info!(
                "oauth: the {} grant changed during its refresh; the answer is dropped",
                grant_key(&account.handle, grant)
            );
        }
        Err(fail(
            "token_exchange_failed",
            format!("the {provider} connection changed during the refresh — try again"),
        ))
    }

    /// One exchange of the stored refresh token. `None`: the grant
    /// changed before the answer came, and nothing was written.
    fn refresh_stored(
        &self,
        provider: &str,
        account: &Account,
        grant: Option<&str>,
    ) -> Result<Option<Value>, EffectFailure> {
        let desc = self
            .providers
            .get(provider)
            .ok_or_else(|| fail("not_configured", format!("no oauth provider {provider:?}")))?;
        let key = grant_key(&account.handle, grant);
        let refresh_ref = format!("{key}.refresh");
        let refresh_token = self
            .secret(&refresh_ref)
            .ok_or_else(|| Self::no_token(provider, account, grant))?;
        // the client that minted this token: the one of its account,
        // read from the store on every refresh (ADR-011 §13.4). A
        // Desktop-client secret is a public-client secret (§3): sent
        // when present, proves nothing, never required.
        let client = self.account_client(provider, account).ok_or_else(|| {
            fail(
                "not_configured",
                format!(
                    "no OAuth client for {provider} — the connector must pass client_id to connect()"
                ),
            )
        })?;
        if desc.client_auth != "post_body" {
            return Err(fail(
                "token_exchange_failed",
                format!("unsupported client_auth {:?}", desc.client_auth),
            ));
        }

        let resp = self.post_form(
            &desc.token_url,
            &[
                ("grant_type", "refresh_token"),
                ("refresh_token", &refresh_token),
                ("client_id", &client.id),
                ("client_secret", &client.secret),
            ],
        );
        let body: Value = match resp {
            Ok((code, body)) if code < 400 => body,
            Ok((code, body)) => {
                // only the provider's error CODE travels into messages —
                // never the raw body (structural redaction, ADR-011 §9)
                let err_code = body["error"].as_str().unwrap_or("").to_string();
                if err_code == "invalid_grant" {
                    let _commit = self.commit.lock().expect("oauth commit lock poisoned");
                    if self.secret(&refresh_ref).as_deref() != Some(refresh_token.as_str()) {
                        return Ok(None);
                    }
                    // lifecycle, not a bug (ADR-011 §6): revoked, expired,
                    // 7-day Testing cap, ~6mo idle — drop it, ask to
                    // re-consent. Only this grant dies (ADR-036 §4).
                    if let Err(e) = self.forget_grant(account, grant) {
                        // the dead token stays in the row; the next
                        // refresh fails the same way — loud, not wrong
                        tracing::warn!("oauth: could not delete dead {key} token ({e})");
                    }
                    let which = grant
                        .map(|g| format!(" with grant={g:?}"))
                        .unwrap_or_default();
                    return Err(fail(
                        "oauth_reconsent_required",
                        format!(
                            "{provider} refresh token is no longer valid \
                             (invalid_grant) — re-run the provider's connect{which}"
                        ),
                    ));
                }
                return Err(fail(
                    "token_exchange_failed",
                    format!("token endpoint returned {code} ({err_code})"),
                ));
            }
            Err(e) => {
                return Err(fail(
                    "token_exchange_failed",
                    format!("token endpoint unreachable: {e}"),
                ))
            }
        };

        let access = body["access_token"].as_str().unwrap_or("").to_string();
        if access.is_empty() {
            return Err(fail(
                "token_exchange_failed",
                "token endpoint answered 2xx without an access_token".into(),
            ));
        }
        let expires_in = body["expires_in"].as_f64().unwrap_or(3600.0);
        let scope = body["scope"].as_str().unwrap_or("").to_string();
        let rotated = body["refresh_token"].as_str().is_some();

        let _commit = self.commit.lock().expect("oauth commit lock poisoned");
        if self.secret(&refresh_ref).as_deref() != Some(refresh_token.as_str()) {
            return Ok(None);
        }
        if let Some(new_refresh) = body["refresh_token"].as_str() {
            // rotation-safe order (ADR-011 §6): the old token is dead the
            // moment the provider answered — persist the new one BEFORE
            // publishing the access token, or a crash bricks the grant
            if let Some(p) = &self.persist {
                if let Err(e) = p.persist_secret(&refresh_ref, new_refresh) {
                    tracing::warn!(
                        "oauth: could not persist rotated {refresh_ref} ({e}); \
                         the grant dies with this process"
                    );
                }
            }
            self.secrets
                .lock()
                .expect("oauth secrets lock poisoned")
                .insert(refresh_ref, new_refresh.to_string());
        }
        let expires_at = now_s() + expires_in;
        self.tokens
            .lock()
            .expect("oauth tokens lock poisoned")
            .insert(key, CachedToken { access, expires_at });
        Ok(Some(
            json!({"ok": true, "expiresAt": expires_at, "scope": scope,
                   "rotated": rotated}),
        ))
    }

    /// `oauth.connect` (ADR-011 §5): run consent, return no tokens.
    /// Blocks up to `timeout_s` (default 120s, capped at the 5-minute
    /// window); the receiver runs on to window end — a late completion
    /// is observable via `oauth.status`. One consent is pending per
    /// provider: a connect for the same account and grant joins it,
    /// any other fails `consent_busy` (ADR-011 §11.4). The address in
    /// the token response decides the account. A grant that is not the
    /// base grant goes to an account that is already connected
    /// (ADR-036 §4).
    pub fn connect(
        self: &Arc<Self>,
        provider: &str,
        ask: ConnectAsk,
        timeout_s: Option<f64>,
        // the space client (ADR-011 §13.1): the pair the connector read
        // from its connectors space. None: the seeded client.
        client: Option<(String, String)>,
    ) -> Result<Value, EffectFailure> {
        let desc = self
            .providers
            .get(provider)
            .cloned()
            .ok_or_else(|| fail("not_configured", format!("no oauth provider {provider:?}")))?;
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        // The client of this consent (ADR-011 §13.1): the space client,
        // else the seeded one. It stays in the memory of the flow: a
        // consent that does not finish writes nothing (§13.2).
        let seeded = self.seeded_client(provider);
        let passed = client
            .filter(|(id, _)| !id.is_empty())
            .map(|(id, secret)| OauthClient { id, secret });
        let store_client = match (&passed, &seeded) {
            (Some(p), Some(s)) => p.id != s.id,
            (Some(_), None) => true,
            (None, _) => false,
        };
        let client = passed.or(seeded).ok_or_else(|| {
            fail(
                "not_configured",
                format!(
                    "no OAuth client for {provider} — the connector must pass \
                     client_id (and client_secret) to connect(); a self-hosted \
                     override can be entered in Credentials as {handle}.client_id"
                ),
            )
        })?;
        let hint = ask
            .account
            .as_deref()
            .map(|a| a.trim().to_lowercase())
            .filter(|a| !a.is_empty());
        let grant = ask.grant.as_deref();
        // the address the provider is asked to preselect
        let login_hint = match grant {
            None => hint.clone(),
            Some(g) => {
                let target = self.resolve_account(provider, hint.as_deref())?;
                if self.secret(&format!("{}.refresh", target.handle)).is_none() {
                    return Err(Self::no_token(provider, &target, None));
                }
                // refused before a consent opens (ADR-011 §13.5)
                if self.on_another_client(provider, &target, &client) {
                    return Err(Self::client_changed(provider, &target, g));
                }
                target.address
            }
        };
        let scopes = match ask.scopes {
            ConsentScopes::Undeclared(s) => s.unwrap_or_else(|| desc.default_scopes.clone()),
            ConsentScopes::Declared(s) => {
                let mut all = desc.identity_scopes.clone();
                all.extend(s.into_iter().filter(|x| !desc.identity_scopes.contains(x)));
                all
            }
        };
        let flow = {
            let mut flows = self.flows.lock().expect("oauth flows lock poisoned");
            // an entry whose outcome is in is not pending: the receiver
            // thread drops it a moment after it notifies
            let pending = flows
                .get(provider)
                .filter(|f| {
                    matches!(
                        *f.state.lock().expect("oauth flow lock poisoned"),
                        FlowState::Pending
                    )
                })
                .cloned();
            match pending {
                // join (§5): the same grant, and the same account or none
                Some(f) if f.grant.as_deref() == grant && (hint.is_none() || f.account == hint) => {
                    f
                }
                // joining would return the result of another consent
                Some(f) => {
                    return Err(fail(
                        "consent_busy",
                        format!(
                            "a consent for {provider}{}{} is pending — finish it, or wait \
                             until its window closes (~5 minutes), then connect again",
                            f.account
                                .as_deref()
                                .map(|a| format!(" account {a}"))
                                .unwrap_or_default(),
                            f.grant
                                .as_deref()
                                .map(|g| format!(", grant {g:?}"))
                                .unwrap_or_default()
                        ),
                    ))
                }
                None => {
                    let f = self.spawn_flow(
                        provider,
                        (hint.clone(), ask.grant.clone()),
                        login_hint,
                        &desc,
                        (client, store_client),
                        (scopes, ask.other_grants),
                    )?;
                    flows.insert(provider.to_string(), f.clone());
                    f
                }
            }
        };

        let timeout = timeout_s
            .unwrap_or(CONNECT_TIMEOUT_S)
            .clamp(0.05, CONSENT_WINDOW_S);
        let deadline = Instant::now() + Duration::from_secs_f64(timeout);
        let mut st = flow.state.lock().expect("oauth flow lock poisoned");
        loop {
            match &*st {
                FlowState::Done(Ok(o)) => {
                    let mut out = json!({"ok": true, "provider": provider,
                                         "grantedScopes": o.granted_scopes,
                                         "account": o.account});
                    // the user approved as another account than asked
                    let got = o.account.as_deref().map(str::to_lowercase);
                    if hint.is_some() && got != hint {
                        out["requested"] = json!(hint);
                    }
                    // the grants the user must allow again (§13.5)
                    if !o.ended.is_empty() {
                        out["ended"] = json!(o.ended);
                    }
                    return Ok(out);
                }
                FlowState::Done(Err((t, m))) => return Err(fail(t, m.clone())),
                FlowState::Pending => {}
            }
            if Instant::now() >= deadline || self.shutdown.load(Ordering::Relaxed) {
                return Err(fail(
                    "consent_timeout",
                    format!(
                        "consent for {provider} is still pending — the browser \
                         window stays valid ~5 minutes; poll oauth.status"
                    ),
                ));
            }
            let (guard, _) = flow
                .cond
                .wait_timeout(st, Duration::from_millis(250))
                .expect("oauth flow lock poisoned");
            st = guard;
        }
    }

    /// The grants of `account` that hold a token, as `{name, scopes}`.
    /// `grants`: the declared names, the base grant first.
    fn held_grants(&self, account: &Account, grants: &[String]) -> Vec<Value> {
        let held: Vec<(&String, String)> = grants
            .iter()
            .enumerate()
            .map(|(i, name)| {
                let grant = (i > 0).then_some(name.as_str());
                (name, grant_key(&account.handle, grant))
            })
            .filter(|(_, key)| self.secret(&format!("{key}.refresh")).is_some())
            .collect();
        let meta = self.meta.lock().expect("oauth meta lock poisoned");
        held.iter()
            .map(|(name, key)| {
                json!({"name": name, "scopes": meta.get(&format!("{key}.granted_scopes"))})
            })
            .collect()
    }

    fn is_connected(&self, account: &Account) -> bool {
        self.secret(&format!("{}.refresh", account.handle))
            .is_some()
    }

    /// `oauth.status` (ADR-011 §5, §11.4): state only, no network.
    /// Today's fields for the account the request means, and `accounts`:
    /// every connected account with its grants. `grants`: the declared
    /// grant names, the base grant first (empty = the ref declares
    /// none).
    pub fn status(
        &self,
        provider: &str,
        account: Option<&str>,
        grants: &[String],
    ) -> Result<Value, EffectFailure> {
        if !self.providers.contains_key(provider) {
            return Err(fail(
                "not_configured",
                format!("no oauth provider {provider:?}"),
            ));
        }
        // pending = a flow entry whose outcome is not in yet. The receiver
        // thread marks Done and notifies BEFORE it drops the map entry, so
        // a status read right after connect() returns can still see the
        // entry — that window is not "pending".
        let pending = self
            .flows
            .lock()
            .expect("oauth flows lock poisoned")
            .get(provider)
            .is_some_and(|f| {
                matches!(
                    *f.state.lock().expect("oauth flow lock poisoned"),
                    FlowState::Pending
                )
            });
        // no account resolves (several, no default): `connected: false`
        let resolved = self.resolve_account(provider, account).ok();
        let default = self.resolve_account(provider, None).ok();
        let mut all = self.accounts(provider);
        if let Some(r) = resolved.as_ref().filter(|r| !all.contains(r)) {
            if !all.iter().any(|a| a.handle == r.handle) {
                all.push(r.clone());
            }
        }
        let scopes_of = |a: &Account| {
            self.meta
                .lock()
                .expect("oauth meta lock poisoned")
                .get(&format!("{}.granted_scopes", a.handle))
                .cloned()
                .unwrap_or(Value::Null)
        };
        let accounts: Vec<Value> = all
            .iter()
            .filter(|a| self.is_connected(a))
            .map(|a| {
                json!({"account": a.address, "scopes": scopes_of(a),
                       "default": default.as_ref().is_some_and(|d| d.handle == a.handle),
                       "grants": self.held_grants(a, grants),
                       // the client id is public: every consent URL
                       // carries it (ADR-011 §13.6)
                       "client": self.account_client(provider, a).map(|c| c.id)})
            })
            .collect();
        let mut out = json!({"connected": false, "pending": pending, "scopes": null,
                             "account": null, "expiresAt": null, "grants": [],
                             "accounts": accounts});
        if let Some(a) = &resolved {
            // the stored spelling of the address, when the account is known
            let stored = all.iter().find(|k| k.handle == a.handle);
            out["account"] = json!(stored
                .and_then(|k| k.address.as_ref())
                .or(a.address.as_ref()));
            out["connected"] = json!(self.is_connected(a));
            out["scopes"] = scopes_of(a);
            out["grants"] = json!(self.held_grants(a, grants));
            out["expiresAt"] = self
                .tokens
                .lock()
                .expect("oauth tokens lock poisoned")
                .get(&a.handle)
                .map(|t| json!(t.expires_at))
                .unwrap_or(Value::Null);
        }
        Ok(out)
    }

    /// End the provider's pending consent flow when `ends` says it is
    /// one this disconnect covers: its waiters get `consent_denied`.
    fn cancel_flow(&self, provider: &str, ends: impl Fn(&ConsentFlow) -> bool) {
        let flow = {
            let mut flows = self.flows.lock().expect("oauth flows lock poisoned");
            if !flows.get(provider).is_some_and(|f| ends(f)) {
                return;
            }
            flows.remove(provider)
        };
        let Some(flow) = flow else { return };
        let mut st = flow.state.lock().expect("oauth flow lock poisoned");
        if matches!(*st, FlowState::Pending) {
            *st = FlowState::Done(Err((
                "consent_denied".into(),
                "disconnected while consent was pending".into(),
            )));
            flow.cond.notify_all();
        }
    }

    fn revoke(&self, desc: &ProviderDescriptor, token: &str) -> bool {
        !desc.revoke_url.is_empty()
            && self
                .post_form(&desc.revoke_url, &[("token", token)])
                .is_ok_and(|(code, _)| code < 400)
    }

    fn clear_meta(&self, key: &str) {
        if self
            .meta
            .lock()
            .expect("oauth meta lock poisoned")
            .remove(key)
            .is_some()
        {
            if let Some(p) = &self.persist {
                if let Err(e) = p.persist_meta(key, &Value::Null) {
                    tracing::warn!("oauth: could not clear {key} ({e})");
                }
            }
        }
    }

    /// `oauth.disconnect` (ADR-011 §8, §11.4, ADR-036 §4): provider-side
    /// revoke (best-effort — the part that actually ends access) + local
    /// delete, and cancel a pending flow for it. `account`: required
    /// when more than one is connected — the host does not guess which
    /// one to end. `grants`: the declared grant names, the base grant
    /// first. `only`: one grant that is not the base grant — its token
    /// goes and the rest stays; the provider is asked to revoke only
    /// when its revoke ends one token.
    pub fn disconnect(
        &self,
        provider: &str,
        account: Option<&str>,
        grants: &[String],
        only: Option<&str>,
    ) -> Result<Value, EffectFailure> {
        let desc = self
            .providers
            .get(provider)
            .ok_or_else(|| fail("not_configured", format!("no oauth provider {provider:?}")))?;
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        let target = match account.map(str::trim).filter(|a| !a.is_empty()) {
            Some(a) => self.resolve_account(provider, Some(a))?,
            None => {
                let mut connected: Vec<Account> = self
                    .accounts(provider)
                    .into_iter()
                    .filter(|a| self.is_connected(a))
                    .collect();
                if connected.len() > 1 {
                    return Err(fail(
                        "account_required",
                        format!(
                            "{provider} has more than one connected account — pass \
                             `account`: {}",
                            Self::addresses(&connected)
                        ),
                    ));
                }
                connected.pop().unwrap_or(Account {
                    handle: handle.clone(),
                    address: None,
                })
            }
        };
        let address = target.address.as_deref().map(str::to_lowercase);
        self.cancel_flow(provider, |f| {
            (f.account.is_none() || f.account == address)
                && (only.is_none() || f.grant.as_deref() == only)
        });
        // the grants this call ends: one, or the base grant and every other
        let ending: Vec<Option<&str>> = match only {
            Some(g) => vec![Some(g)],
            None => std::iter::once(None)
                .chain(grants.iter().skip(1).map(|g| Some(g.as_str())))
                .collect(),
        };
        let tokens: Vec<String> = ending
            .iter()
            .filter_map(|grant| {
                self.secret(&format!("{}.refresh", grant_key(&target.handle, *grant)))
            })
            .collect();
        let revoked = match only {
            Some(_) if !desc.revoke_is_per_token => false,
            // one revoke ends every grant of this client, else one each
            _ if !desc.revoke_is_per_token => {
                tokens.first().is_some_and(|tok| self.revoke(desc, tok))
            }
            _ => !tokens.is_empty() && tokens.iter().all(|tok| self.revoke(desc, tok)),
        };
        let _commit = self.commit.lock().expect("oauth commit lock poisoned");
        for grant in &ending {
            if let Err(e) = self.forget_grant(&target, *grant) {
                return Err(fail(
                    "disconnect_failed",
                    format!(
                        "{provider}: provider revoke {} but the stored refresh token \
                         could not be deleted ({e}) — retry disconnect",
                        if revoked {
                            "succeeded"
                        } else {
                            "was not confirmed"
                        }
                    ),
                ));
            }
            let key = grant_key(&target.handle, *grant);
            self.clear_meta(&format!("{key}.granted_scopes"));
        }
        let mut out = json!({"ok": true, "provider": provider, "revoked": revoked,
                             "account": target.address});
        match only {
            Some(g) => out["grant"] = json!(g),
            None => {
                self.clear_meta(&format!("{}.account", target.handle));
                // the pair goes with the account (ADR-011 §13.6)
                self.store_account_client(&target.handle, None);
                // a default that names an account that is gone resolves
                // nothing: the next request falls to the rules of §11.3
                let default_key = format!("{handle}.default");
                if self.meta_str(&default_key).map(|d| d.to_lowercase()) == address {
                    self.clear_meta(&default_key);
                }
            }
        }
        Ok(out)
    }

    /// Bind the loopback receiver FIRST (a URL whose receiver isn't
    /// listening is a dead-end consent), build the consent URL (PKCE
    /// S256 + state, generated here and never leaving this process —
    /// ADR-011 §5.1), start the receiver thread, deliver the URL.
    fn spawn_flow(
        self: &Arc<Self>,
        provider: &str,
        // the account hint and the grant the consent is opened for
        (account, grant): (Option<String>, Option<String>),
        login_hint: Option<String>,
        desc: &ProviderDescriptor,
        // the client of the consent, and whether the exchange stores it
        (client, store_client): (OauthClient, bool),
        // the scopes to ask for, and `ConnectAsk::other_grants`
        (scopes, other_grants): (Vec<String>, Vec<String>),
    ) -> Result<Arc<ConsentFlow>, EffectFailure> {
        let server = tiny_http::Server::http("127.0.0.1:0").map_err(|e| {
            fail(
                "RuntimeError",
                format!("could not bind the oauth callback receiver: {e}"),
            )
        })?;
        let port = server
            .server_addr()
            .to_ip()
            .expect("loopback listener has an ip addr")
            .port();
        let redirect_uri = format!("http://127.0.0.1:{port}/oauth/callback");
        let (verifier, challenge) = pkce_pair();
        let state_tok = rand_hex(32);
        let scope_str = scopes.join(" ");
        let mut params: Vec<(String, String)> = vec![
            ("response_type".into(), "code".into()),
            ("client_id".into(), client.id.clone()),
            ("redirect_uri".into(), redirect_uri.clone()),
            ("scope".into(), scope_str),
            ("state".into(), state_tok.clone()),
            ("code_challenge".into(), challenge),
            ("code_challenge_method".into(), "S256".into()),
        ];
        params.extend(desc.auth_params.iter().map(|(k, v)| (k.clone(), v.clone())));
        // preselect the account: the one the caller named, or the
        // connected one a second grant is for
        if let Some(address) = login_hint.filter(|_| !desc.login_hint_param.is_empty()) {
            params.push((desc.login_hint_param.clone(), address));
        }
        let query: Vec<String> = params
            .iter()
            .map(|(k, v)| {
                format!(
                    "{}={}",
                    crate::broker::urlencode(k),
                    crate::broker::urlencode(v)
                )
            })
            .collect();
        let url = format!("{}?{}", desc.authorize_url, query.join("&"));

        let flow = Arc::new(ConsentFlow {
            state: Mutex::new(FlowState::Pending),
            cond: Condvar::new(),
            account,
            grant: grant.clone(),
        });
        {
            let state = self.clone();
            let flow = flow.clone();
            let params = FlowParams {
                provider: provider.to_string(),
                grant,
                desc: desc.clone(),
                redirect_uri,
                verifier,
                state_tok,
                client,
                store_client,
                other_grants,
            };
            std::thread::spawn(move || state.run_flow(server, flow, params));
        }
        self.deliver_consent(ConsentRequest {
            provider: provider.to_string(),
            url,
        });
        Ok(flow)
    }

    /// Hook → system browser → the URL on the host log (the honest CLI
    /// path; host-side output, the guest never sees it — ADR-011 §5.1).
    fn deliver_consent(&self, req: ConsentRequest) {
        if let Some(h) = &self.consent {
            (h.0)(req);
            return;
        }
        let opened = system_browser(&req.url).spawn().is_ok();
        tracing::warn!(
            "oauth: authorize {} in a browser{}: {}",
            req.provider,
            if opened { " (opened)" } else { "" },
            req.url
        );
    }

    /// The receiver: single-use, bounded by the 5-minute window and the
    /// shutdown flag; `state` mismatch tears it down (a forged or
    /// replayed redirect gets no retries against a live verifier).
    fn run_flow(self: Arc<Self>, server: tiny_http::Server, flow: Arc<ConsentFlow>, p: FlowParams) {
        let (provider, state_tok) = (p.provider.clone(), p.state_tok.clone());
        let deadline = Instant::now() + Duration::from_secs_f64(CONSENT_WINDOW_S);
        let outcome: Result<FlowOutcome, (String, String)> = loop {
            if Instant::now() >= deadline {
                break Err((
                    "consent_timeout".into(),
                    "the consent window expired — re-run connect".into(),
                ));
            }
            if self.shutdown.load(Ordering::Relaxed)
                || !matches!(
                    *flow.state.lock().expect("oauth flow lock poisoned"),
                    FlowState::Pending
                )
            {
                // shut down or cancelled (disconnect) — nothing to publish
                break Err(("consent_timeout".into(), "cancelled".into()));
            }
            let Ok(Some(req)) = server.recv_timeout(Duration::from_millis(250)) else {
                continue;
            };
            let url = req.url().to_string();
            let (path, query) = url.split_once('?').unwrap_or((url.as_str(), ""));
            if path != "/oauth/callback" {
                let _ = req
                    .respond(tiny_http::Response::from_string("not found").with_status_code(404));
                continue;
            }
            let q = parse_query(query);
            if q.get("state").map(String::as_str) != Some(state_tok.as_str()) {
                let _ = req.respond(
                    tiny_http::Response::from_string("state mismatch").with_status_code(400),
                );
                break Err((
                    "state_mismatch".into(),
                    "the authorization response carried a wrong state — re-run connect".into(),
                ));
            }
            if let Some(e) = q.get("error") {
                let _ = req.respond(tiny_http::Response::from_string(
                    "authorization was denied — you can close this tab",
                ));
                break Err((
                    "consent_denied".into(),
                    format!("the provider reported {e:?}"),
                ));
            }
            let Some(code) = q.get("code") else {
                let _ = req.respond(
                    tiny_http::Response::from_string("missing code").with_status_code(400),
                );
                break Err((
                    "token_exchange_failed".into(),
                    "the redirect carried neither code nor error".into(),
                ));
            };
            let _ = req.respond(tiny_http::Response::from_string(
                "authorized — you can close this tab",
            ));
            break self.exchange_code(&p, &flow, code);
        };

        {
            let mut st = flow.state.lock().expect("oauth flow lock poisoned");
            if matches!(*st, FlowState::Pending) {
                *st = FlowState::Done(outcome);
                flow.cond.notify_all();
            }
        }
        let mut flows = self.flows.lock().expect("oauth flows lock poisoned");
        if flows
            .get(&provider)
            .map(|f| Arc::ptr_eq(f, &flow))
            .unwrap_or(false)
        {
            flows.remove(&provider);
        }
    }

    /// The authorization-code exchange (ADR-011 §5): host-side over
    /// TLS, refresh token straight into the device-local store — it
    /// never crosses the boundary.
    /// A flow that a disconnect cancelled meanwhile stores nothing.
    fn exchange_code(
        &self,
        p: &FlowParams,
        flow: &ConsentFlow,
        code: &str,
    ) -> Result<FlowOutcome, (String, String)> {
        let (provider, grant, desc) = (p.provider.as_str(), p.grant.as_deref(), &p.desc);
        let handle = format!("{OAUTH_REF_PREFIX}{provider}");
        let resp = self.post_form(
            &desc.token_url,
            &[
                ("grant_type", "authorization_code"),
                ("code", code),
                ("redirect_uri", &p.redirect_uri),
                ("client_id", &p.client.id),
                ("client_secret", &p.client.secret),
                ("code_verifier", &p.verifier),
            ],
        );
        let body: Value = match resp {
            Ok((status, body)) if status < 400 => body,
            Ok((code, body)) => {
                let err_code = body["error"].as_str().unwrap_or("");
                return Err((
                    "token_exchange_failed".into(),
                    format!("token endpoint returned {code} ({err_code})"),
                ));
            }
            Err(e) => {
                return Err((
                    "token_exchange_failed".into(),
                    format!("token endpoint unreachable: {e}"),
                ))
            }
        };
        let access = body["access_token"].as_str().unwrap_or("").to_string();
        if access.is_empty() {
            return Err((
                "token_exchange_failed".into(),
                "token endpoint answered 2xx without an access_token".into(),
            ));
        }
        let Some(refresh) = body["refresh_token"].as_str() else {
            // for Google this means access_type=offline/prompt=consent
            // were lost — a descriptor bug worth naming loudly (§5)
            return Err((
                "no_refresh_token".into(),
                "the provider returned no refresh token — for Google this means \
                 access_type=offline/prompt=consent were lost from the request"
                    .into(),
            ));
        };
        // account = the id_token's email claim, decoded unverified: it
        // arrived over TLS from the token endpoint WE chose (§5)
        let account = body["id_token"].as_str().and_then(id_token_email);
        // The address decides where the grant is stored, never the hint
        // (ADR-011 §11.2): a token is not kept under another account's
        // address. No address: the first slot, as before §11.
        let target = Account {
            handle: match &account {
                Some(a) => self.handle_of(provider, a),
                None => handle.clone(),
            },
            address: account.clone(),
        };
        let commit = self.commit.lock().expect("oauth commit lock poisoned");
        let cancelled = !matches!(
            *flow.state.lock().expect("oauth flow lock poisoned"),
            FlowState::Pending
        );
        if cancelled {
            let connected = self.is_connected(&target);
            drop(commit);
            // the token is not kept, so it must not stay alive — unless
            // its revoke also ends a grant that is still connected
            if desc.revoke_is_per_token || !connected {
                self.revoke(desc, refresh);
            }
            return Err((
                "consent_denied".into(),
                "disconnected while consent was pending".into(),
            ));
        }
        // A grant that is not the base grant goes to a connected account
        // (ADR-036 §4): alone it would be a token with no account row.
        if grant.is_some() && !self.is_connected(&target) {
            drop(commit);
            // the token is not kept, so it must not stay alive
            self.revoke(desc, refresh);
            return Err((
                "account_mismatch".into(),
                format!(
                    "the consent came from {}, which is not a connected {provider} \
                     account — approve as a connected account, or connect that one first",
                    account.as_deref().unwrap_or("an unnamed account")
                ),
            ));
        }
        // The user approved as another connected account than the one
        // `connect` checked, and that one has another client: the grant
        // must not change it (ADR-011 §13.5).
        if let (Some(g), true) = (grant, self.on_another_client(provider, &target, &p.client)) {
            drop(commit);
            self.revoke(desc, refresh);
            return Err((
                "client_changed".into(),
                Self::client_changed(provider, &target, g).message,
            ));
        }
        // A base consent on another client than the account has replaces
        // that client (§13.5): the tokens of the old one go, read here
        // before the new token takes the row of the base grant.
        let replaced: Vec<(Option<&str>, String)> =
            if grant.is_none() && self.on_another_client(provider, &target, &p.client) {
                std::iter::once(None)
                    .chain(p.other_grants.iter().map(|g| Some(g.as_str())))
                    .filter_map(|g| {
                        self.secret(&format!("{}.refresh", grant_key(&target.handle, g)))
                            .map(|tok| (g, tok))
                    })
                    .collect()
            } else {
                Vec::new()
            };
        // the first account of an install becomes the default (§11.3)
        let first_account = grant.is_none() && self.accounts(provider).is_empty();
        let key = grant_key(&target.handle, grant);
        let refresh_ref = format!("{key}.refresh");
        // custody (§1): persist device-local FIRST, then publish
        if let Some(p) = &self.persist {
            if let Err(e) = p.persist_secret(&refresh_ref, refresh) {
                tracing::warn!(
                    "oauth: could not persist {refresh_ref} ({e}); \
                     the grant lives only until this process exits"
                );
            }
        }
        self.secrets
            .lock()
            .expect("oauth secrets lock poisoned")
            .insert(refresh_ref, refresh.to_string());
        // the token is in: now its client, in the slot of the account
        // (ADR-011 §13.3) — a refresh reads the pair from there
        self.store_account_client(&target.handle, p.store_client.then_some(&p.client));

        let granted_scopes: Vec<String> = body["scope"]
            .as_str()
            .unwrap_or("")
            .split_whitespace()
            .map(str::to_string)
            .collect();
        // the account row belongs to the base grant; every grant has its
        // own scopes row
        self.write_meta(&format!("{key}.granted_scopes"), json!(granted_scopes));
        if let (None, Some(a)) = (grant, &account) {
            self.write_meta(&format!("{}.account", target.handle), json!(a));
            if first_account {
                self.write_meta(&format!("{handle}.default"), json!(a));
            }
        }
        let expires_at = now_s() + body["expires_in"].as_f64().unwrap_or(3600.0);
        self.tokens
            .lock()
            .expect("oauth tokens lock poisoned")
            .insert(key, CachedToken { access, expires_at });
        drop(commit);
        let ended = self.end_replaced(desc, &target, &replaced);
        Ok(FlowOutcome {
            granted_scopes,
            account,
            ended,
        })
    }

    /// End what a reconnect on another client replaced (ADR-011 §13.5):
    /// revoke at the provider, best effort, and delete the token rows of
    /// the other grants — they belong to the old client. The row of the
    /// base grant already holds the new token. Returns the names of the
    /// grants that ended.
    fn end_replaced(
        &self,
        desc: &ProviderDescriptor,
        account: &Account,
        replaced: &[(Option<&str>, String)],
    ) -> Vec<String> {
        // one revoke ends every grant the user gave the old client, else
        // one for each token
        let revokes = if desc.revoke_is_per_token {
            replaced.len()
        } else {
            1
        };
        for (_, token) in replaced.iter().take(revokes) {
            self.revoke(desc, token);
        }
        let mut ended = Vec::new();
        for (grant, _) in replaced {
            let Some(g) = grant else { continue };
            if let Err(e) = self.drop_grant(account, Some(g)) {
                // the row keeps a token of the old client: its refresh
                // fails, and the grant is still listed
                tracing::warn!("oauth: could not delete the {g} token of the old client ({e})");
                continue;
            }
            self.clear_meta(&format!(
                "{}.granted_scopes",
                grant_key(&account.handle, Some(g))
            ));
            ended.push(g.to_string());
        }
        ended
    }

    /// `forget_grant` for a caller that does not hold `commit`.
    fn drop_grant(&self, account: &Account, grant: Option<&str>) -> Result<(), String> {
        let _commit = self.commit.lock().expect("oauth commit lock poisoned");
        self.forget_grant(account, grant)
    }

    /// Forget the grant: cache + live copy + stored value (empty value =
    /// the store's delete path). The caller holds `commit`. Err = the
    /// stored token could NOT be deleted: with the store as the truth
    /// (`secret()`), the caller must not report the grant gone while the
    /// row still holds it.
    fn forget_grant(&self, account: &Account, grant: Option<&str>) -> Result<(), String> {
        let key = grant_key(&account.handle, grant);
        let refresh_ref = format!("{key}.refresh");
        self.tokens
            .lock()
            .expect("oauth tokens lock poisoned")
            .remove(&key);
        self.secrets
            .lock()
            .expect("oauth secrets lock poisoned")
            .remove(&refresh_ref);
        if let Some(p) = &self.persist {
            p.persist_secret(&refresh_ref, "")
                .map_err(|e| e.to_string())?;
        }
        Ok(())
    }
}

/// RFC 4648 §5 base64url, no padding — the PKCE challenge encoding.
/// Local (~15 lines): a base64 crate for one call is not worth a
/// dependency here.
fn b64url_nopad(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        for i in 0..(chunk.len() + 1) {
            out.push(ALPHABET[(n >> (18 - 6 * i)) as usize & 63] as char);
        }
    }
    out
}

/// base64url decode (padding-tolerant) — only for the id_token payload.
fn b64url_decode(s: &str) -> Option<Vec<u8>> {
    let mut acc: u32 = 0;
    let mut bits = 0;
    let mut out = Vec::with_capacity(s.len() * 3 / 4);
    for c in s.bytes() {
        let v = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'-' | b'+' => 62,
            b'_' | b'/' => 63,
            b'=' => continue,
            _ => return None,
        };
        acc = (acc << 6) | u32::from(v);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
        }
    }
    Some(out)
}

/// PKCE S256 (RFC 7636), unconditional for every provider (ADR-011
/// §2): verifier = 64 hex chars (43–128 legal), challenge =
/// base64url(sha256(verifier)).
fn pkce_pair() -> (String, String) {
    let verifier = rand_hex(32);
    let challenge = b64url_nopad(&Sha256::digest(verifier.as_bytes()));
    (verifier, challenge)
}

fn rand_hex(n_bytes: usize) -> String {
    let mut buf = vec![0u8; n_bytes];
    crate::broker::getrandom(&mut buf);
    hex::encode(buf)
}

fn urldecode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'%' if i + 2 < bytes.len() => match u8::from_str_radix(&s[i + 1..i + 3], 16) {
                Ok(b) => {
                    out.push(b);
                    i += 3;
                }
                Err(_) => {
                    out.push(b'%');
                    i += 1;
                }
            },
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

pub(crate) fn parse_query(query: &str) -> BTreeMap<String, String> {
    query
        .split('&')
        .filter_map(|pair| {
            let (k, v) = pair.split_once('=')?;
            Some((urldecode(k), urldecode(v)))
        })
        .collect()
}

/// The email claim off an id_token, decoded WITHOUT verification — the
/// token arrived over TLS directly from the token endpoint we chose
/// (ADR-011 §5); it is display metadata, not an authority.
fn id_token_email(id_token: &str) -> Option<String> {
    let payload = id_token.split('.').nth(1)?;
    let claims: Value = serde_json::from_slice(&b64url_decode(payload)?).ok()?;
    claims["email"].as_str().map(str::to_string)
}

/// `rundll32 url.dll,FileProtocolHandler` is the Windows opener: Windows has
/// no `xdg-open`, and `cmd /c start` splits the URL at its first `&`.
fn system_browser(url: &str) -> std::process::Command {
    let mut command = if cfg!(target_os = "macos") {
        std::process::Command::new("open")
    } else if cfg!(windows) {
        let mut command = std::process::Command::new("rundll32");
        command.arg("url.dll,FileProtocolHandler");
        command
    } else {
        std::process::Command::new("xdg-open")
    };
    command.arg(url);
    command
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    #[test]
    fn system_browser_passes_the_url_as_one_argument() {
        let url = "https://accounts.google.com/o/oauth2/v2/auth?client_id=a&state=b";
        let command = system_browser(url);
        assert_eq!(command.get_args().last(), Some(std::ffi::OsStr::new(url)));
        if cfg!(windows) {
            assert_eq!(command.get_program(), "rundll32");
        }
    }

    /// A descriptor pointed at a test-local token endpoint.
    fn test_provider(token_url: &str) -> BTreeMap<String, ProviderDescriptor> {
        let mut m = BTreeMap::new();
        m.insert(
            "testprov".into(),
            ProviderDescriptor {
                authorize_url: "http://unused/auth".into(),
                token_url: token_url.into(),
                revoke_url: String::new(),
                auth_params: BTreeMap::new(),
                default_scopes: vec![],
                rotates_refresh_token: false,
                client_auth: "post_body".into(),
                identity_scopes: vec![],
                login_hint_param: String::new(),
                revoke_is_per_token: false,
            },
        );
        m
    }

    fn undeclared() -> ConsentScopes {
        ConsentScopes::Undeclared(None)
    }

    fn ask(account: Option<&str>, grant: Option<&str>, scopes: ConsentScopes) -> ConnectAsk {
        ConnectAsk {
            account: account.map(str::to_string),
            grant: grant.map(str::to_string),
            scopes,
            other_grants: vec!["drafts".into()],
        }
    }

    /// The first slot of the test provider: the rows from before §11.
    fn first() -> Account {
        Account {
            handle: "connector.oauth.testprov".into(),
            address: None,
        }
    }

    /// The handle of the slot of `address` (ADR-011 §11.2).
    fn slot_handle(address: &str) -> String {
        format!("connector.oauth.testprov:{}", slot_of(address))
    }

    /// Serve `responses` (status, json body) in order off an ephemeral
    /// loopback port; returns the endpoint url. The listener thread ends
    /// with the responses.
    fn fake_token_endpoint(responses: Vec<(u16, Value)>) -> (String, Arc<AtomicUsize>) {
        let server = tiny_http::Server::http("127.0.0.1:0").expect("bind test endpoint");
        let port = server.server_addr().to_ip().expect("ip addr").port();
        let hits = Arc::new(AtomicUsize::new(0));
        let counter = hits.clone();
        std::thread::spawn(move || {
            for (status, body) in responses {
                let Ok(req) = server.recv() else { return };
                counter.fetch_add(1, Ordering::SeqCst);
                let data = body.to_string();
                let resp = tiny_http::Response::from_string(data).with_status_code(status);
                let _ = req.respond(resp);
            }
        });
        (format!("http://127.0.0.1:{port}/token"), hits)
    }

    fn seeded_state(token_url: &str, persist: Option<Box<dyn SecretPersist>>) -> OauthState {
        let state = OauthState::new(test_provider(token_url), persist);
        let mut seeds = BTreeMap::from([
            (
                "connector.oauth.testprov.refresh".to_string(),
                "refresh-secret".to_string(),
            ),
            (
                "connector.oauth.testprov.client_id".to_string(),
                "cid".to_string(),
            ),
            (
                "connector.oauth.testprov.client_secret".to_string(),
                "csec".to_string(),
            ),
            ("connector.key.linear".to_string(), "lin_x".to_string()),
        ]);
        state.seed(&mut seeds);
        // seed drains ONLY the oauth namespace
        assert_eq!(
            seeds.keys().collect::<Vec<_>>(),
            vec!["connector.key.linear"]
        );
        state
    }

    #[derive(Default)]
    struct RecordingPersist(Mutex<Vec<(String, String)>>);
    impl SecretPersist for Arc<RecordingPersist> {
        fn persist_secret(&self, key: &str, value: &str) -> anyhow::Result<()> {
            self.0.lock().unwrap().push((key.into(), value.into()));
            Ok(())
        }
        fn persist_meta(&self, _key: &str, _value: &Value) -> anyhow::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn refresh_caches_and_reports_no_token_material() {
        let (url, hits) = fake_token_endpoint(vec![(
            200,
            json!({"access_token": "tok-access", "expires_in": 3600, "scope": "a b"}),
        )]);
        let state = seeded_state(&url, None);
        let out = state.refresh("testprov", &first(), None).unwrap();
        assert_eq!(out["ok"], json!(true));
        assert_eq!(out["scope"], json!("a b"));
        assert_eq!(out["rotated"], json!(false));
        assert!(!out.to_string().contains("tok-access"));
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        assert_eq!(
            state.fresh_token("connector.oauth.testprov").as_deref(),
            Some("tok-access")
        );
    }

    #[test]
    fn rotation_persists_before_publishing() {
        let (url, _) = fake_token_endpoint(vec![(
            200,
            json!({"access_token": "tok2", "expires_in": 3600,
                   "refresh_token": "refresh-rotated"}),
        )]);
        let log = Arc::new(RecordingPersist::default());
        let state = seeded_state(&url, Some(Box::new(log.clone())));
        let out = state.refresh("testprov", &first(), None).unwrap();
        assert_eq!(out["rotated"], json!(true));
        assert_eq!(
            *log.0.lock().unwrap(),
            vec![(
                "connector.oauth.testprov.refresh".to_string(),
                "refresh-rotated".to_string()
            )]
        );
        assert_eq!(
            state.secret("connector.oauth.testprov.refresh").as_deref(),
            Some("refresh-rotated")
        );
    }

    #[test]
    fn invalid_grant_drops_the_grant() {
        let (url, _) = fake_token_endpoint(vec![(400, json!({"error": "invalid_grant"}))]);
        let log = Arc::new(RecordingPersist::default());
        let state = seeded_state(&url, Some(Box::new(log.clone())));
        let err = state.refresh("testprov", &first(), None).unwrap_err();
        assert_eq!(err.type_, "oauth_reconsent_required");
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
        // stored value deleted through the empty-value path
        assert_eq!(
            *log.0.lock().unwrap(),
            vec![(
                "connector.oauth.testprov.refresh".to_string(),
                String::new()
            )]
        );
        // and the next attempt is not_connected, not another exchange
        let err = state.refresh("testprov", &first(), None).unwrap_err();
        assert_eq!(err.type_, "not_connected");
    }

    // --- answers that come late (ADR-011 §6) --------------------------------

    /// What the user does while the provider holds a request.
    type Meanwhile = Box<dyn FnOnce(&Arc<OauthState>) + Send>;

    /// A token endpoint that runs the step of each response after the
    /// request came and before it answers. Returns the form bodies too.
    #[allow(clippy::type_complexity)]
    fn held_endpoint(
        responses: Vec<(Meanwhile, u16, Value)>,
    ) -> (
        String,
        Arc<Mutex<Option<Arc<OauthState>>>>,
        Arc<Mutex<Vec<String>>>,
    ) {
        let server = tiny_http::Server::http("127.0.0.1:0").expect("bind test endpoint");
        let port = server.server_addr().to_ip().expect("ip addr").port();
        let state: Arc<Mutex<Option<Arc<OauthState>>>> = Arc::default();
        let bodies: Arc<Mutex<Vec<String>>> = Arc::default();
        let (of_state, cap) = (state.clone(), bodies.clone());
        std::thread::spawn(move || {
            for (meanwhile, status, body) in responses {
                let Ok(mut req) = server.recv() else { return };
                let mut form = String::new();
                let _ = req.as_reader().read_to_string(&mut form);
                cap.lock().unwrap().push(form);
                let state = of_state.lock().unwrap().clone().expect("state is set");
                meanwhile(&state);
                let _ = req.respond(
                    tiny_http::Response::from_string(body.to_string()).with_status_code(status),
                );
            }
        });
        (format!("http://127.0.0.1:{port}/token"), state, bodies)
    }

    const REFRESH: &str = "connector.oauth.testprov.refresh";

    fn reconnect() -> Meanwhile {
        Box::new(|state| {
            let mut new = BTreeMap::from([(REFRESH.to_string(), "refresh-new".to_string())]);
            state.seed(&mut new);
        })
    }

    fn disconnect() -> Meanwhile {
        Box::new(|state| {
            state.disconnect("testprov", None, &[], None).unwrap();
        })
    }

    fn nothing() -> Meanwhile {
        Box::new(|_| {})
    }

    #[test]
    fn a_late_invalid_grant_keeps_the_token_of_a_reconnect() {
        let (url, slot, bodies) = held_endpoint(vec![
            (reconnect(), 400, json!({"error": "invalid_grant"})),
            (nothing(), 200, json!({"access_token": "tok-new"})),
        ]);
        let state = Arc::new(seeded_state(&url, None));
        *slot.lock().unwrap() = Some(state.clone());
        state.refresh("testprov", &first(), None).unwrap();
        assert_eq!(state.secret(REFRESH).as_deref(), Some("refresh-new"));
        assert_eq!(
            state.fresh_token("connector.oauth.testprov").as_deref(),
            Some("tok-new")
        );
        let sent: Vec<String> = bodies
            .lock()
            .unwrap()
            .iter()
            .map(|b| parse_query(b)["refresh_token"].clone())
            .collect();
        assert_eq!(sent, ["refresh-secret", "refresh-new"]);
    }

    #[test]
    fn a_late_refresh_does_not_undo_a_disconnect() {
        for (status, body) in [
            (
                200,
                json!({"access_token": "tok", "refresh_token": "refresh-rotated"}),
            ),
            (400, json!({"error": "invalid_grant"})),
        ] {
            let (url, slot, _) = held_endpoint(vec![(disconnect(), status, body)]);
            let state = Arc::new(seeded_state(&url, None));
            *slot.lock().unwrap() = Some(state.clone());
            let err = state.refresh("testprov", &first(), None).unwrap_err();
            assert_eq!(err.type_, "not_connected");
            assert!(state.secret(REFRESH).is_none());
            assert!(state.fresh_token("connector.oauth.testprov").is_none());
        }
    }

    #[test]
    fn a_refresh_gives_up_when_the_grant_changes_every_time() {
        let again: Meanwhile = Box::new(|state| {
            state.seed(&mut BTreeMap::from([(REFRESH.into(), "refresh-3".into())]));
        });
        let dead = json!({"error": "invalid_grant"});
        let (url, slot, _) =
            held_endpoint(vec![(reconnect(), 400, dead.clone()), (again, 400, dead)]);
        let state = Arc::new(seeded_state(&url, None));
        *slot.lock().unwrap() = Some(state.clone());
        let err = state.refresh("testprov", &first(), None).unwrap_err();
        assert_eq!(err.type_, "token_exchange_failed");
        assert_eq!(state.secret(REFRESH).as_deref(), Some("refresh-3"));
    }

    /// The disconnect comes after the user approved and before the code
    /// is exchanged.
    #[test]
    fn a_cancelled_consent_stores_nothing_and_revokes_its_token() {
        let (token_url, slot, _) = held_endpoint(vec![(disconnect(), 200, full_token_response())]);
        let (revoke_url, revoked) = capturing_endpoint(json!({}));
        let (state, url_slot, _) = connect_state(&token_url, &revoke_url);
        *slot.lock().unwrap() = Some(state.clone());
        let clicker = std::thread::spawn(move || complete_consent(&url_slot, "code", false, None));
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "consent_denied");
        // the waiter returns at the disconnect; the receiver thread goes on
        let deadline = Instant::now() + Duration::from_secs(3);
        while revoked.lock().unwrap().is_empty() {
            assert!(Instant::now() < deadline, "the token was not revoked");
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(revoked.lock().unwrap()[0].contains("token=refresh-new"));
        let account = slot_handle("u@example.com");
        assert!(state.secret(&format!("{account}.refresh")).is_none());
        assert!(state.fresh_token(&account).is_none());
        assert!(state.accounts("testprov").is_empty());
    }

    #[test]
    fn missing_client_id_is_not_configured() {
        let (url, hits) = fake_token_endpoint(vec![]);
        let state = OauthState::new(test_provider(&url), None);
        let mut seeds = BTreeMap::from([(
            "connector.oauth.testprov.refresh".to_string(),
            "r".to_string(),
        )]);
        state.seed(&mut seeds);
        let err = state.refresh("testprov", &first(), None).unwrap_err();
        assert_eq!(err.type_, "not_configured");
        assert!(err.message.contains("client_id"));
        assert_eq!(hits.load(Ordering::SeqCst), 0);
    }

    // --- the consent flow (ADR-011 §5, transport A) ---------------------

    use std::time::{Duration, Instant};

    /// A token/revoke endpoint that captures every request body and
    /// answers with a fixed response.
    fn capturing_endpoint(response: Value) -> (String, Arc<Mutex<Vec<String>>>) {
        let server = tiny_http::Server::http("127.0.0.1:0").expect("bind test endpoint");
        let port = server.server_addr().to_ip().expect("ip addr").port();
        let bodies = Arc::new(Mutex::new(Vec::new()));
        let cap = bodies.clone();
        std::thread::spawn(move || {
            for _ in 0..8 {
                let Ok(mut req) = server.recv() else { return };
                let mut body = String::new();
                let _ = req.as_reader().read_to_string(&mut body);
                cap.lock().unwrap().push(body);
                let _ = req.respond(tiny_http::Response::from_string(response.to_string()));
            }
        });
        (format!("http://127.0.0.1:{port}/token"), bodies)
    }

    fn full_token_response() -> Value {
        let id_payload = b64url_nopad(json!({"email": "u@example.com"}).to_string().as_bytes());
        json!({"access_token": "tok-a", "expires_in": 3600,
               "refresh_token": "refresh-new", "scope": "s1 s2",
               "id_token": format!("hdr.{id_payload}.sig")})
    }

    /// A connectable state: client seeded, no grant yet, consent hook
    /// capturing the URL + call count.
    fn connect_state(
        token_url: &str,
        revoke_url: &str,
    ) -> (
        Arc<OauthState>,
        Arc<Mutex<Option<String>>>,
        Arc<AtomicUsize>,
    ) {
        let mut providers = test_provider(token_url);
        let p = providers.get_mut("testprov").unwrap();
        p.revoke_url = revoke_url.into();
        p.default_scopes = vec!["s1".into(), "s2".into()];
        p.auth_params = BTreeMap::from([("prompt".to_string(), "consent".to_string())]);
        let mut state = OauthState::new(providers, None);
        let url_slot = Arc::new(Mutex::new(None));
        let calls = Arc::new(AtomicUsize::new(0));
        let (slot, count) = (url_slot.clone(), calls.clone());
        state.consent = Some(ConsentHook(Arc::new(move |req: ConsentRequest| {
            count.fetch_add(1, Ordering::SeqCst);
            *slot.lock().unwrap() = Some(req.url);
        })));
        let state = Arc::new(state);
        let mut seeds = BTreeMap::from([
            (
                "connector.oauth.testprov.client_id".to_string(),
                "cid".to_string(),
            ),
            (
                "connector.oauth.testprov.client_secret".to_string(),
                "csec".to_string(),
            ),
        ]);
        state.seed(&mut seeds);
        (state, url_slot, calls)
    }

    /// Play the human+browser: wait for the consent URL, then hit the
    /// loopback receiver. Returns the consent URL's query params.
    fn complete_consent(
        url_slot: &Arc<Mutex<Option<String>>>,
        code: &str,
        wrong_state: bool,
        error: Option<&str>,
    ) -> BTreeMap<String, String> {
        let deadline = Instant::now() + Duration::from_secs(3);
        let url = loop {
            if let Some(u) = url_slot.lock().unwrap().clone() {
                break u;
            }
            assert!(Instant::now() < deadline, "consent URL never delivered");
            std::thread::sleep(Duration::from_millis(20));
        };
        let q = parse_query(url.split_once('?').expect("consent url has a query").1);
        let redirect = q["redirect_uri"].clone();
        let state_tok = if wrong_state { "WRONG" } else { &q["state"] };
        let cb = match error {
            Some(e) => format!("{redirect}?error={e}&state={state_tok}"),
            None => format!("{redirect}?code={code}&state={state_tok}"),
        };
        let _ = ureq::get(&cb)
            .config()
            .timeout_global(Some(Duration::from_secs(2)))
            .build()
            .call();
        q
    }

    #[test]
    fn connect_full_flow() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, url_slot, calls) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode1", false, None));
        let out = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
            .unwrap();
        let q = clicker.join().unwrap();

        assert_eq!(out["ok"], json!(true));
        assert_eq!(out["grantedScopes"], json!(["s1", "s2"]));
        assert_eq!(out["account"], json!("u@example.com"));
        assert!(!out.to_string().contains("tok-a"));
        assert_eq!(calls.load(Ordering::SeqCst), 1);

        // the authorize request carried PKCE S256 + the descriptor params
        assert_eq!(q["code_challenge_method"], "S256");
        assert_eq!(q["response_type"], "code");
        assert_eq!(q["prompt"], "consent");
        assert_eq!(q["scope"], "s1 s2");
        // the exchange presented the matching verifier + the same
        // redirect_uri, and the code we "clicked" with
        let body = parse_query(&bodies.lock().unwrap()[0]);
        assert_eq!(body["grant_type"], "authorization_code");
        assert_eq!(body["code"], "authcode1");
        assert_eq!(body["redirect_uri"], q["redirect_uri"]);
        let challenge = b64url_nopad(&Sha256::digest(body["code_verifier"].as_bytes()));
        assert_eq!(challenge, q["code_challenge"]);

        // custody: grant stored under the slot of its address (ADR-011
        // §11.2), token cached, status reflects it
        let account = slot_handle("u@example.com");
        assert_eq!(
            state.secret(&format!("{account}.refresh")).as_deref(),
            Some("refresh-new")
        );
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
        assert_eq!(state.fresh_token(&account).as_deref(), Some("tok-a"));
        let st = state.status("testprov", None, &[]).unwrap();
        assert_eq!(st["connected"], json!(true));
        assert_eq!(st["pending"], json!(false));
        assert_eq!(st["scopes"], json!(["s1", "s2"]));
        assert_eq!(st["account"], json!("u@example.com"));
        // the first account of an install is the default (§11.3)
        assert_eq!(
            st["accounts"],
            json!([{"account": "u@example.com", "scopes": ["s1", "s2"],
                    "default": true, "grants": [], "client": "cid"}])
        );
        assert_eq!(
            state
                .meta_str("connector.oauth.testprov.default")
                .as_deref(),
            Some("u@example.com")
        );
    }

    #[test]
    fn status_is_not_pending_once_the_flow_is_done() {
        // the window the receiver thread leaves open: outcome stored and
        // waiters notified, map entry not yet dropped (run_flow's order).
        // connect() returns on the notify; a status read right after
        // used to report pending: true from the lingering entry (CI
        // flake in connect_full_flow, 2026-09-14).
        let state = seeded_state("http://127.0.0.1:1/token", None);
        state.flows.lock().unwrap().insert(
            "testprov".into(),
            Arc::new(ConsentFlow {
                state: Mutex::new(FlowState::Done(Ok(FlowOutcome {
                    granted_scopes: vec!["s1".into()],
                    account: None,
                    ended: vec![],
                }))),
                cond: Condvar::new(),
                account: None,
                grant: None,
            }),
        );
        assert_eq!(
            state.status("testprov", None, &[]).unwrap()["pending"],
            json!(false)
        );
        // a flow still waiting on consent is the real pending
        state.flows.lock().unwrap().insert(
            "testprov".into(),
            Arc::new(ConsentFlow {
                state: Mutex::new(FlowState::Pending),
                cond: Condvar::new(),
                account: None,
                grant: None,
            }),
        );
        assert_eq!(
            state.status("testprov", None, &[]).unwrap()["pending"],
            json!(true)
        );
    }

    #[test]
    fn connect_state_mismatch_tears_down() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode1", true, None));
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "state_mismatch");
        assert!(bodies.lock().unwrap().is_empty()); // no exchange happened
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
    }

    #[test]
    fn connect_denied_and_no_refresh_token() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker =
            std::thread::spawn(move || complete_consent(&slot, "", false, Some("access_denied")));
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "consent_denied");

        // a provider that omits the refresh token is named loudly (§5)
        let (token_url, _) = capturing_endpoint(json!({"access_token": "tok-a"}));
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode2", false, None));
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "no_refresh_token");
    }

    #[test]
    fn connect_timeout_then_late_completion() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        // nobody clicks inside the connect timeout
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(0.2), None)
            .unwrap_err();
        assert_eq!(err.type_, "consent_timeout");
        let st = state.status("testprov", None, &[]).unwrap();
        assert_eq!(st["connected"], json!(false));
        assert_eq!(st["pending"], json!(true)); // the receiver outlives connect

        // the human clicks late; status flips host-side (§5)
        complete_consent(&url_slot, "authcode3", false, None);
        let deadline = Instant::now() + Duration::from_secs(3);
        loop {
            let st = state.status("testprov", None, &[]).unwrap();
            if st["connected"] == json!(true) {
                assert_eq!(st["pending"], json!(false));
                break;
            }
            assert!(Instant::now() < deadline, "late completion never landed");
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    #[test]
    fn concurrent_connect_joins_the_pending_flow() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, calls) = connect_state(&token_url, "");
        let s2 = state.clone();
        let waiter = std::thread::spawn(move || {
            s2.connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
        });
        // second connect while pending: joins — one receiver, one URL
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(0.2), None)
            .unwrap_err();
        assert_eq!(err.type_, "consent_timeout");
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        complete_consent(&url_slot, "authcode4", false, None);
        let out = waiter.join().unwrap().unwrap();
        assert_eq!(out["ok"], json!(true));
    }

    /// ADR-021 §4: the store answers first — a `.client_id` rotated
    /// through the UI is not shadowed by the boot-loaded live copy.
    struct RowSource(BTreeMap<String, String>);
    impl crate::broker::SecretSource for RowSource {
        fn read(&self, key: &str) -> Result<Option<String>, String> {
            Ok(self.0.get(key).cloned())
        }
        fn mark_missing(&self, _key: &str, _about: &Value, _run_id: &str) {}
        fn mark_rejected(&self, _key: &str, _about: &Value, _run_id: &str, _status: u16) {}
    }

    #[test]
    fn store_shadows_the_live_copy_for_sub_refs() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let mut state = seeded_state(&token_url, None);
        assert_eq!(
            state
                .secret("connector.oauth.testprov.client_id")
                .as_deref(),
            Some("cid")
        );
        state.source = Some(Arc::new(RowSource(BTreeMap::from([(
            "connector.oauth.testprov.client_id".to_string(),
            "cid-rotated".to_string(),
        )]))));
        assert_eq!(
            state
                .secret("connector.oauth.testprov.client_id")
                .as_deref(),
            Some("cid-rotated")
        );
        // a ref the store lacks is a miss, not a stale live hit
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
    }

    struct FailingPersist;
    impl SecretPersist for FailingPersist {
        fn persist_secret(&self, _key: &str, _value: &str) -> anyhow::Result<()> {
            anyhow::bail!("store write failed")
        }
        fn persist_meta(&self, _key: &str, _value: &Value) -> anyhow::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn disconnect_fails_loudly_when_the_stored_token_survives() {
        let (revoke_url, _) = capturing_endpoint(json!({}));
        let (token_url, _) = capturing_endpoint(full_token_response());
        let mut providers = test_provider(&token_url);
        providers.get_mut("testprov").unwrap().revoke_url = revoke_url;
        let state = OauthState::new(providers, Some(Box::new(FailingPersist)));
        let mut seeds = BTreeMap::from([(
            "connector.oauth.testprov.refresh".to_string(),
            "refresh-secret".to_string(),
        )]);
        state.seed(&mut seeds);
        let err = state.disconnect("testprov", None, &[], None).unwrap_err();
        assert_eq!(err.type_, "disconnect_failed");
        assert!(err.message.contains("revoke succeeded"));
    }

    #[test]
    fn disconnect_revokes_and_deletes() {
        let (revoke_url, revoke_bodies) = capturing_endpoint(json!({}));
        let (token_url, _) = capturing_endpoint(full_token_response());
        let mut providers = test_provider(&token_url);
        providers.get_mut("testprov").unwrap().revoke_url = revoke_url;
        let state = OauthState::new(providers, None);
        let mut seeds = BTreeMap::from([
            (
                "connector.oauth.testprov.refresh".to_string(),
                "refresh-secret".to_string(),
            ),
            (
                "connector.oauth.testprov.client_id".to_string(),
                "cid".to_string(),
            ),
        ]);
        state.seed(&mut seeds);
        let out = state.disconnect("testprov", None, &[], None).unwrap();
        assert_eq!(out["ok"], json!(true));
        assert_eq!(out["revoked"], json!(true));
        // provider-side revoke saw the token; local copy is gone
        assert!(revoke_bodies.lock().unwrap()[0].contains("token=refresh-secret"));
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
        assert_eq!(
            state.status("testprov", None, &[]).unwrap()["connected"],
            json!(false)
        );
    }

    // --- one token per grant (ADR-036 §4) ---------------------------------

    fn token_response(refresh: &str, email: &str, scope: &str) -> Value {
        let id_payload = b64url_nopad(json!({"email": email}).to_string().as_bytes());
        json!({"access_token": format!("tok-{refresh}"), "expires_in": 3600,
               "refresh_token": refresh, "scope": scope,
               "id_token": format!("hdr.{id_payload}.sig")})
    }

    /// `connect_state` for a provider that names the account: identity
    /// scopes and a login hint parameter.
    fn grants_state(
        token_url: &str,
        revoke_url: &str,
    ) -> (
        Arc<OauthState>,
        Arc<Mutex<Option<String>>>,
        Arc<AtomicUsize>,
    ) {
        let (state, url_slot, calls) = connect_state(token_url, revoke_url);
        let mut state = Arc::try_unwrap(state).ok().expect("one owner");
        let p = state.providers.get_mut("testprov").unwrap();
        p.identity_scopes = vec!["openid".into(), "email".into()];
        p.login_hint_param = "login_hint".into();
        (Arc::new(state), url_slot, calls)
    }

    /// One consent through to its outcome; returns the consent URL's
    /// query params beside it.
    fn consent(
        state: &Arc<OauthState>,
        url_slot: &Arc<Mutex<Option<String>>>,
        account: Option<&str>,
        grant: Option<&str>,
        scopes: &[&str],
    ) -> (Result<Value, EffectFailure>, BTreeMap<String, String>) {
        *url_slot.lock().unwrap() = None;
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "code", false, None));
        let scopes = ConsentScopes::Declared(scopes.iter().map(|s| s.to_string()).collect());
        let out = state.connect("testprov", ask(account, grant, scopes), Some(5.0), None);
        (out, clicker.join().unwrap())
    }

    #[test]
    fn a_second_grant_has_its_own_token_and_scopes() {
        let (token_url, _) = fake_token_endpoint(vec![
            (
                200,
                token_response("refresh-read", "u@example.com", "openid email r1"),
            ),
            (
                200,
                token_response("refresh-drafts", "U@Example.com", "openid email w1"),
            ),
        ]);
        let (state, url_slot, _) = grants_state(&token_url, "");
        let (out, q) = consent(&state, &url_slot, None, None, &["r1"]);
        out.unwrap();
        // exactly the scopes of the grant, after the identity scopes
        assert_eq!(q["scope"], "openid email r1");
        assert!(!q.contains_key("login_hint"));

        let (out, q) = consent(&state, &url_slot, None, Some("drafts"), &["w1", "email"]);
        assert_eq!(
            out.unwrap()["grantedScopes"],
            json!(["openid", "email", "w1"])
        );
        // no scope of the base grant, and the connected account preselected
        assert_eq!(q["scope"], "openid email w1");
        assert_eq!(q["login_hint"], "u@example.com");

        // both under the slot of the account, the grant after the slot
        let account = slot_handle("u@example.com");
        assert_eq!(
            state.secret(&format!("{account}.refresh")).as_deref(),
            Some("refresh-read")
        );
        assert_eq!(
            state
                .secret(&format!("{account}.drafts.refresh"))
                .as_deref(),
            Some("refresh-drafts")
        );
        assert_eq!(
            state.fresh_token(&account).as_deref(),
            Some("tok-refresh-read")
        );
        assert_eq!(
            state.fresh_token(&format!("{account}.drafts")).as_deref(),
            Some("tok-refresh-drafts")
        );
        let st = state
            .status("testprov", None, &["read".into(), "drafts".into()])
            .unwrap();
        assert_eq!(st["scopes"], json!(["openid", "email", "r1"]));
        assert_eq!(st["account"], json!("u@example.com"));
        assert_eq!(
            st["grants"],
            json!([{"name": "read", "scopes": ["openid", "email", "r1"]},
                   {"name": "drafts", "scopes": ["openid", "email", "w1"]}])
        );
    }

    #[test]
    fn a_second_grant_needs_the_base_grant_and_its_account() {
        let (revoke_url, revoked) = capturing_endpoint(json!({}));
        let (token_url, _) = fake_token_endpoint(vec![
            (200, token_response("refresh-read", "u@example.com", "r1")),
            (
                200,
                token_response("refresh-other", "other@example.com", "w1"),
            ),
        ]);
        let (state, url_slot, calls) = grants_state(&token_url, &revoke_url);
        let err = state
            .connect(
                "testprov",
                ask(
                    None,
                    Some("drafts"),
                    ConsentScopes::Declared(vec!["w1".into()]),
                ),
                Some(5.0),
                None,
            )
            .unwrap_err();
        assert_eq!(err.type_, "not_connected");
        assert_eq!(calls.load(Ordering::SeqCst), 0); // no consent was opened

        consent(&state, &url_slot, None, None, &["r1"]).0.unwrap();
        // the user approves as another account: the token is not kept
        let err = consent(&state, &url_slot, None, Some("drafts"), &["w1"])
            .0
            .unwrap_err();
        assert_eq!(err.type_, "account_mismatch");
        assert!(err.message.contains("other@example.com"));
        assert!(err.message.contains("not a connected"));
        for account in ["u@example.com", "other@example.com"] {
            let key = format!("{}.drafts", slot_handle(account));
            assert!(state.secret(&format!("{key}.refresh")).is_none());
            assert!(state.fresh_token(&key).is_none());
        }
        assert!(revoked.lock().unwrap()[0].contains("token=refresh-other"));
        let st = state
            .status("testprov", None, &["read".into(), "drafts".into()])
            .unwrap();
        assert_eq!(st["grants"].as_array().unwrap().len(), 1);
        assert_eq!(st["account"], json!("u@example.com"));
    }

    /// A state that holds the base grant and a `drafts` grant.
    fn two_grants_state(token_url: &str, revoke_url: &str, per_token: bool) -> OauthState {
        let mut providers = test_provider(token_url);
        let p = providers.get_mut("testprov").unwrap();
        p.revoke_url = revoke_url.into();
        p.revoke_is_per_token = per_token;
        let state = OauthState::new(providers, None);
        let mut seeds: BTreeMap<String, String> = [
            ("refresh", "refresh-secret"),
            ("drafts.refresh", "refresh-drafts"),
            ("client_id", "cid"),
        ]
        .into_iter()
        .map(|(k, v)| (format!("connector.oauth.testprov.{k}"), v.to_string()))
        .collect();
        state.seed(&mut seeds);
        state.seed_meta("connector.oauth.testprov.account", json!("u@example.com"));
        state.seed_meta(
            "connector.oauth.testprov.drafts.granted_scopes",
            json!(["w1"]),
        );
        state
    }

    #[test]
    fn refresh_renews_one_grant_with_its_own_token() {
        let (url, bodies) =
            capturing_endpoint(json!({"access_token": "tok-drafts", "expires_in": 3600}));
        let state = two_grants_state(&url, "", false);
        state.refresh("testprov", &first(), Some("drafts")).unwrap();
        let body = parse_query(&bodies.lock().unwrap()[0]);
        assert_eq!(body["refresh_token"], "refresh-drafts");
        assert_eq!(
            state
                .fresh_token("connector.oauth.testprov.drafts")
                .as_deref(),
            Some("tok-drafts")
        );
        // the base grant got no token from it
        assert!(state.fresh_token("connector.oauth.testprov").is_none());
    }

    #[test]
    fn invalid_grant_drops_only_that_grant() {
        let (url, _) = fake_token_endpoint(vec![(400, json!({"error": "invalid_grant"}))]);
        let state = two_grants_state(&url, "", false);
        let err = state
            .refresh("testprov", &first(), Some("drafts"))
            .unwrap_err();
        assert_eq!(err.type_, "oauth_reconsent_required");
        assert!(err.message.contains("grant=\"drafts\""));
        assert!(state
            .secret("connector.oauth.testprov.drafts.refresh")
            .is_none());
        assert_eq!(
            state.secret("connector.oauth.testprov.refresh").as_deref(),
            Some("refresh-secret")
        );
        // the next attempt names the grant to enable, with no exchange
        let err = state
            .refresh("testprov", &first(), Some("drafts"))
            .unwrap_err();
        assert_eq!(err.type_, "grant_required");
        assert!(err.message.contains("drafts"));
    }

    #[test]
    fn disconnect_of_one_grant_keeps_the_rest() {
        let names = ["read".to_string(), "drafts".to_string()];
        let (revoke_url, revoke_bodies) = capturing_endpoint(json!({}));
        let state = two_grants_state("http://127.0.0.1:1/token", &revoke_url, false);
        let out = state
            .disconnect("testprov", None, &names, Some("drafts"))
            .unwrap();
        // this provider's revoke would end every grant: it is not called
        assert_eq!(
            out,
            json!({"ok": true, "provider": "testprov", "revoked": false, "grant": "drafts",
                   "account": "u@example.com"})
        );
        assert!(revoke_bodies.lock().unwrap().is_empty());
        assert!(state
            .secret("connector.oauth.testprov.drafts.refresh")
            .is_none());
        let st = state.status("testprov", None, &names).unwrap();
        assert_eq!(st["connected"], json!(true));
        assert_eq!(st["account"], json!("u@example.com"));
        assert_eq!(st["grants"], json!([{"name": "read", "scopes": null}]));

        // a provider whose revoke ends one token is asked to end it
        let (revoke_url, revoke_bodies) = capturing_endpoint(json!({}));
        let state = two_grants_state("http://127.0.0.1:1/token", &revoke_url, true);
        let out = state
            .disconnect("testprov", None, &names, Some("drafts"))
            .unwrap();
        assert_eq!(out["revoked"], json!(true));
        assert_eq!(
            *revoke_bodies.lock().unwrap(),
            vec!["token=refresh-drafts".to_string()]
        );
    }

    #[test]
    fn disconnect_ends_every_grant_with_one_revoke() {
        let names = ["read".to_string(), "drafts".to_string()];
        let (revoke_url, revoke_bodies) = capturing_endpoint(json!({}));
        let state = two_grants_state("http://127.0.0.1:1/token", &revoke_url, false);
        let out = state.disconnect("testprov", None, &names, None).unwrap();
        assert_eq!(
            out,
            json!({"ok": true, "provider": "testprov", "revoked": true,
                   "account": "u@example.com"})
        );
        assert_eq!(
            *revoke_bodies.lock().unwrap(),
            vec!["token=refresh-secret".to_string()]
        );
        for key in ["refresh", "drafts.refresh"] {
            assert!(state
                .secret(&format!("connector.oauth.testprov.{key}"))
                .is_none());
        }
        let st = state.status("testprov", None, &names).unwrap();
        assert_eq!(st["connected"], json!(false));
        assert_eq!(st["account"], Value::Null);
        assert_eq!(st["grants"], json!([]));
    }

    // --- several accounts per provider (ADR-011 §11) -----------------------

    /// One connected account in its slot, as a consent leaves it.
    fn seed_account(state: &OauthState, address: &str, refresh: &str) {
        let handle = slot_handle(address);
        state.seed(&mut BTreeMap::from([(
            format!("{handle}.refresh"),
            refresh.to_string(),
        )]));
        state.seed_meta(&format!("{handle}.account"), json!(address));
        state.seed_meta(&format!("{handle}.granted_scopes"), json!(["r1"]));
    }

    fn handle_of_default(state: &OauthState) -> String {
        state.resolve_account("testprov", None).unwrap().handle
    }

    #[test]
    fn a_second_account_gets_its_own_slot_and_the_default_stays() {
        let (token_url, _) = fake_token_endpoint(vec![
            (
                200,
                token_response("refresh-home", "home@example.com", "r1"),
            ),
            (
                200,
                token_response("refresh-work", "Work@Example.com", "r1"),
            ),
        ]);
        let (state, url_slot, _) = grants_state(&token_url, "");
        consent(&state, &url_slot, None, None, &["r1"]).0.unwrap();
        let (out, q) = consent(&state, &url_slot, Some("work@example.com"), None, &["r1"]);
        let out = out.unwrap();
        assert_eq!(q["login_hint"], "work@example.com");
        assert_eq!(out["account"], json!("Work@Example.com"));
        assert_eq!(out.get("requested"), None); // the same address, another case
        let (home, work) = (
            slot_handle("home@example.com"),
            slot_handle("work@example.com"),
        );
        assert_ne!(home, work);
        assert_eq!(
            state.secret(&format!("{work}.refresh")).as_deref(),
            Some("refresh-work")
        );
        // adding an account does not change what an existing call reads
        assert_eq!(handle_of_default(&state), home);
        // an address finds its rows in any case
        for given in ["work@example.com", " WORK@example.com "] {
            let got = state.resolve_account("testprov", Some(given)).unwrap();
            assert_eq!(got.handle, work);
            assert_eq!(got.address.as_deref(), Some("work@example.com"));
        }
        let st = state.status("testprov", None, &["read".into()]).unwrap();
        assert_eq!(st["account"], json!("home@example.com"));
        assert_eq!(
            st["accounts"],
            json!([
                {"account": "home@example.com", "default": true, "scopes": ["r1"],
                 "grants": [{"name": "read", "scopes": ["r1"]}], "client": "cid"},
                {"account": "Work@Example.com", "default": false, "scopes": ["r1"],
                 "grants": [{"name": "read", "scopes": ["r1"]}], "client": "cid"}
            ])
        );
        let st = state
            .status("testprov", Some("work@example.com"), &[])
            .unwrap();
        assert_eq!(st["connected"], json!(true));
        assert_eq!(st["account"], json!("Work@Example.com"));

        let out = state.set_default("testprov", "WORK@example.com").unwrap();
        assert_eq!(out["account"], json!("work@example.com"));
        assert_eq!(handle_of_default(&state), work);
        let err = state
            .set_default("testprov", "nobody@example.com")
            .unwrap_err();
        assert_eq!(err.type_, "not_connected");
        assert!(err.message.contains("nobody@example.com"));
        assert_eq!(handle_of_default(&state), work);
    }

    #[test]
    fn the_rows_from_before_accounts_are_the_first_slot_and_are_not_refilled() {
        let (token_url, _) = fake_token_endpoint(vec![
            (200, token_response("refresh-again", "U@example.com", "r1")),
            (
                200,
                token_response("refresh-work", "work@example.com", "r1"),
            ),
            (200, token_response("refresh-third", "u@example.com", "r1")),
        ]);
        let (state, url_slot, _) = grants_state(&token_url, "");
        // a connection made before §11: rows with no slot
        state.seed(&mut BTreeMap::from([(
            "connector.oauth.testprov.refresh".to_string(),
            "refresh-old".to_string(),
        )]));
        state.seed_meta("connector.oauth.testprov.account", json!("u@example.com"));
        state.seed_meta("connector.oauth.testprov.granted_scopes", json!(["r1"]));
        let first = "connector.oauth.testprov";
        assert_eq!(handle_of_default(&state), first);
        // its own address resolves to it, not to a slot
        let named = state
            .resolve_account("testprov", Some("u@example.com"))
            .unwrap();
        assert_eq!(named.handle, first);

        // a new consent of the same account writes the same rows, so a
        // device on an older runtime keeps working
        consent(&state, &url_slot, None, None, &["r1"]).0.unwrap();
        assert_eq!(
            state.secret("connector.oauth.testprov.refresh").as_deref(),
            Some("refresh-again")
        );
        assert!(state
            .secret(&format!("{}.refresh", slot_handle("u@example.com")))
            .is_none());
        // another account gets its slot; the first slot stays the default
        consent(&state, &url_slot, None, None, &["r1"]).0.unwrap();
        assert_eq!(
            state
                .secret(&format!("{}.refresh", slot_handle("work@example.com")))
                .as_deref(),
            Some("refresh-work")
        );
        assert_eq!(handle_of_default(&state), first);
        assert!(state.meta_str("connector.oauth.testprov.default").is_none());

        // after a disconnect the first slot is never filled again
        let names = ["read".to_string()];
        state
            .disconnect("testprov", Some("u@example.com"), &names, None)
            .unwrap();
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
        assert_eq!(handle_of_default(&state), slot_handle("work@example.com"));
        consent(&state, &url_slot, None, None, &["r1"]).0.unwrap();
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
        assert_eq!(
            state
                .secret(&format!("{}.refresh", slot_handle("u@example.com")))
                .as_deref(),
            Some("refresh-third")
        );
    }

    #[test]
    fn several_accounts_and_no_default_need_a_name() {
        let state = OauthState::new(test_provider("http://127.0.0.1:1/token"), None);
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        let err = state.resolve_account("testprov", None).unwrap_err();
        assert_eq!(err.type_, "account_required");
        assert!(err.message.contains("home@example.com"));
        assert!(err.message.contains("work@example.com"));
        // status still answers, with the list
        let st = state.status("testprov", None, &[]).unwrap();
        assert_eq!(st["connected"], json!(false));
        assert_eq!(st["account"], Value::Null);
        assert_eq!(st["accounts"].as_array().unwrap().len(), 2);
        // the host does not guess which account to end
        let err = state.disconnect("testprov", None, &[], None).unwrap_err();
        assert_eq!(err.type_, "account_required");
        let out = state
            .disconnect("testprov", Some("Home@example.com"), &[], None)
            .unwrap();
        assert_eq!(out["account"], json!("home@example.com"));
        // one account is left: it is the one a request means
        assert_eq!(handle_of_default(&state), slot_handle("work@example.com"));
        let out = state.disconnect("testprov", None, &[], None).unwrap();
        assert_eq!(out["account"], json!("work@example.com"));
        assert_eq!(
            state.status("testprov", None, &[]).unwrap()["accounts"],
            json!([])
        );
    }

    #[test]
    fn disconnect_of_the_default_account_clears_the_default() {
        let state = OauthState::new(test_provider("http://127.0.0.1:1/token"), None);
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        state.set_default("testprov", "work@example.com").unwrap();
        state
            .disconnect("testprov", Some("work@example.com"), &[], None)
            .unwrap();
        assert!(state.meta_str("connector.oauth.testprov.default").is_none());
        assert_eq!(handle_of_default(&state), slot_handle("home@example.com"));
        // the other account kept its token
        assert_eq!(
            state
                .secret(&format!("{}.refresh", slot_handle("home@example.com")))
                .as_deref(),
            Some("refresh-home")
        );
    }

    #[test]
    fn refresh_and_invalid_grant_touch_one_account() {
        let (url, bodies) = capturing_endpoint(json!({"access_token": "tok", "expires_in": 3600}));
        let state = OauthState::new(test_provider(&url), None);
        state.seed(&mut BTreeMap::from([(
            "connector.oauth.testprov.client_id".to_string(),
            "cid".to_string(),
        )]));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        let work = state
            .resolve_account("testprov", Some("work@example.com"))
            .unwrap();
        state.refresh("testprov", &work, None).unwrap();
        let body = parse_query(&bodies.lock().unwrap()[0]);
        assert_eq!(body["refresh_token"], "refresh-work");
        assert!(state.fresh_token(&work.handle).is_some());
        assert!(state
            .fresh_token(&slot_handle("home@example.com"))
            .is_none());

        let (url, _) = fake_token_endpoint(vec![(400, json!({"error": "invalid_grant"}))]);
        let state = OauthState::new(test_provider(&url), None);
        state.seed(&mut BTreeMap::from([(
            "connector.oauth.testprov.client_id".to_string(),
            "cid".to_string(),
        )]));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        let err = state.refresh("testprov", &work, None).unwrap_err();
        assert_eq!(err.type_, "oauth_reconsent_required");
        assert!(state.secret(&format!("{}.refresh", work.handle)).is_none());
        assert!(state
            .secret(&format!("{}.refresh", slot_handle("home@example.com")))
            .is_some());
        // the miss names the account
        let err = state.refresh("testprov", &work, None).unwrap_err();
        assert_eq!(err.type_, "not_connected");
        assert!(err.message.contains("work@example.com"));
    }

    #[test]
    fn the_address_in_the_reply_decides_the_account_not_the_hint() {
        let (token_url, _) = fake_token_endpoint(vec![(
            200,
            token_response("refresh-b", "b@example.com", "r1"),
        )]);
        let (state, url_slot, _) = grants_state(&token_url, "");
        let (out, q) = consent(&state, &url_slot, Some("A@example.com"), None, &["r1"]);
        let out = out.unwrap();
        assert_eq!(q["login_hint"], "a@example.com");
        // the user picked another account: the result says so, and the
        // token is under the account that approved
        assert_eq!(out["account"], json!("b@example.com"));
        assert_eq!(out["requested"], json!("a@example.com"));
        assert_eq!(
            state
                .secret(&format!("{}.refresh", slot_handle("b@example.com")))
                .as_deref(),
            Some("refresh-b")
        );
        assert!(state
            .secret(&format!("{}.refresh", slot_handle("a@example.com")))
            .is_none());
    }

    #[test]
    fn a_grant_goes_to_the_account_it_is_asked_for() {
        let (token_url, _) = fake_token_endpoint(vec![(
            200,
            token_response("refresh-work-drafts", "work@example.com", "w1"),
        )]);
        let (state, url_slot, _) = grants_state(&token_url, "");
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        state.set_default("testprov", "home@example.com").unwrap();
        let (out, q) = consent(
            &state,
            &url_slot,
            Some("work@example.com"),
            Some("drafts"),
            &["w1"],
        );
        assert_eq!(out.unwrap()["account"], json!("work@example.com"));
        assert_eq!(q["login_hint"], "work@example.com");
        assert_eq!(
            state
                .secret(&format!(
                    "{}.drafts.refresh",
                    slot_handle("work@example.com")
                ))
                .as_deref(),
            Some("refresh-work-drafts")
        );
        let names = ["read".to_string(), "drafts".to_string()];
        let st = state.status("testprov", None, &names).unwrap();
        let grants_of = |i: usize| -> Vec<&str> {
            st["accounts"][i]["grants"]
                .as_array()
                .unwrap()
                .iter()
                .map(|g| g["name"].as_str().unwrap())
                .collect()
        };
        assert_eq!(grants_of(0), ["read"]);
        assert_eq!(grants_of(1), ["read", "drafts"]);
        // an account that is not connected cannot get the grant
        let err = state
            .connect(
                "testprov",
                ask(
                    Some("nobody@example.com"),
                    Some("drafts"),
                    ConsentScopes::Declared(vec!["w1".into()]),
                ),
                Some(1.0),
                None,
            )
            .unwrap_err();
        assert_eq!(err.type_, "not_connected");
        assert!(err.message.contains("nobody@example.com"));
    }

    #[test]
    fn a_connect_for_another_account_does_not_join_a_pending_consent() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, _, calls) = connect_state(&token_url, "");
        let wait = |account: Option<&str>| {
            state
                .connect(
                    "testprov",
                    ask(account, None, undeclared()),
                    Some(0.2),
                    None,
                )
                .unwrap_err()
                .type_
        };
        assert_eq!(wait(Some("a@example.com")), "consent_timeout");
        // the same account, or none, joins: one receiver, one URL
        assert_eq!(wait(Some("A@example.com")), "consent_timeout");
        assert_eq!(wait(None), "consent_timeout");
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        // another account would get the result of the wrong consent
        let err = state
            .connect(
                "testprov",
                ask(Some("b@example.com"), None, undeclared()),
                Some(0.2),
                None,
            )
            .unwrap_err();
        assert_eq!(err.type_, "consent_busy");
        assert!(err.message.contains("a@example.com"));
        assert_eq!(calls.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn connect_effect_records_no_secret_material() {
        // through the broker: the recorded oauth.connect effect carries
        // provider+scopes in, grantedScopes out — nothing else (§9)
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode9", false, None));
        let mut b = crate::broker::Broker::new(
            crate::trace::TraceWriter::new(json!({"id": "run_connect"})),
            BTreeMap::new(),
            BTreeMap::new(),
            None,
            crate::routes::Classifier::new(None),
        );
        b.oauth = Some(state);
        let out = b
            .call(
                "oauth.connect",
                json!({"provider": "testprov", "timeout": 5.0}),
            )
            .unwrap();
        clicker.join().unwrap();
        assert_eq!(out["ok"], json!(true));
        let rec = b
            .writer
            .records
            .iter()
            .find(|r| r["effect"] == "oauth.connect")
            .unwrap();
        assert_eq!(rec["meta"]["class"], json!("mutate"));
        assert_eq!(rec["output"]["grantedScopes"], json!(["s1", "s2"]));
        let dump = serde_json::to_string(&b.writer.records).unwrap();
        for secret in ["tok-a", "refresh-new", "authcode9", "code_verifier"] {
            assert!(!dump.contains(secret), "trace leaked {secret}");
        }
    }

    // --- the client of an account (ADR-011 §13) ----------------------------

    fn pair(id: &str, secret: &str) -> Option<(String, String)> {
        Some((id.into(), secret.into()))
    }

    /// A connectable state with no seeded client: the connector passes
    /// the client of its space.
    fn space_client_state(token_url: &str) -> (Arc<OauthState>, Arc<Mutex<Option<String>>>) {
        let (state, url_slot, _) = space_client_state_with(token_url, "");
        (state, url_slot)
    }

    /// The same, with a revoke endpoint and the count of opened consents.
    fn space_client_state_with(
        token_url: &str,
        revoke_url: &str,
    ) -> (
        Arc<OauthState>,
        Arc<Mutex<Option<String>>>,
        Arc<AtomicUsize>,
    ) {
        let (state, url_slot, calls) = connect_state(token_url, revoke_url);
        state.secrets.lock().unwrap().clear();
        (state, url_slot, calls)
    }

    /// An account on client `id` that holds the base grant and `drafts`.
    fn seed_two_grants(state: &OauthState, address: &str, id: &str) {
        seed_account(state, address, "refresh-old");
        seed_client(state, address, id, "sec-old");
        let handle = slot_handle(address);
        state.seed(&mut BTreeMap::from([(
            format!("{handle}.drafts.refresh"),
            "refresh-old-drafts".to_string(),
        )]));
        state.seed_meta(&format!("{handle}.drafts.granted_scopes"), json!(["w1"]));
    }

    /// The pair a consent on client `id` left in the slot of `address`.
    fn seed_client(state: &OauthState, address: &str, id: &str, secret: &str) {
        let handle = slot_handle(address);
        state.seed_meta(&format!("{handle}.client_id"), json!(id));
        state.seed_meta(&format!("{handle}.client_secret"), json!(secret));
    }

    fn refresh_body(
        state: &OauthState,
        address: &str,
        bodies: &Mutex<Vec<String>>,
    ) -> BTreeMap<String, String> {
        let account = state.resolve_account("testprov", Some(address)).unwrap();
        state.refresh("testprov", &account, None).unwrap();
        parse_query(bodies.lock().unwrap().last().unwrap())
    }

    #[test]
    fn a_consent_that_does_not_finish_writes_no_client() {
        let (token_url, bodies) =
            capturing_endpoint(json!({"access_token": "tok", "expires_in": 3600}));
        let (state, url_slot) = space_client_state(&token_url);
        seed_account(&state, "u@example.com", "refresh-a");
        seed_client(&state, "u@example.com", "cid-a", "sec-a");
        // the space has client B now; the user opens a consent and leaves
        let err = state
            .connect(
                "testprov",
                ask(None, None, undeclared()),
                Some(0.05),
                pair("cid-b", "sec-b"),
            )
            .unwrap_err();
        assert_eq!(err.type_, "consent_timeout");
        state.shutdown.store(true, Ordering::SeqCst);
        // the consent itself ran on B
        let url = url_slot.lock().unwrap().clone().unwrap();
        assert_eq!(
            parse_query(url.split_once('?').unwrap().1)["client_id"],
            "cid-b"
        );
        // and no row changed: the account keeps A, the provider has no pair
        let handle = slot_handle("u@example.com");
        assert_eq!(
            state.meta_str(&format!("{handle}.client_id")).as_deref(),
            Some("cid-a")
        );
        assert!(state
            .meta_str("connector.oauth.testprov.client_id")
            .is_none());
        let body = refresh_body(&state, "u@example.com", &bodies);
        assert_eq!(body["client_id"], "cid-a");
        assert_eq!(body["client_secret"], "sec-a");
    }

    #[test]
    fn the_exchange_stores_the_client_in_the_slot_of_its_account() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, url_slot) = space_client_state(&token_url);
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "code", false, None));
        state
            .connect(
                "testprov",
                ask(None, None, undeclared()),
                Some(5.0),
                pair("cid-b", "sec-b"),
            )
            .unwrap();
        assert_eq!(clicker.join().unwrap()["client_id"], "cid-b");
        let exchange = parse_query(&bodies.lock().unwrap()[0]);
        assert_eq!(exchange["client_id"], "cid-b");
        assert_eq!(exchange["client_secret"], "sec-b");
        let handle = slot_handle("u@example.com");
        assert_eq!(
            state.meta_str(&format!("{handle}.client_id")).as_deref(),
            Some("cid-b")
        );
        assert_eq!(
            state
                .meta_str(&format!("{handle}.client_secret"))
                .as_deref(),
            Some("sec-b")
        );
        // the pair belongs to the account, not to the provider
        assert!(state
            .meta_str("connector.oauth.testprov.client_id")
            .is_none());
        let body = refresh_body(&state, "u@example.com", &bodies);
        assert_eq!(body["grant_type"], "refresh_token");
        assert_eq!(body["client_id"], "cid-b");
        assert_eq!(body["client_secret"], "sec-b");
    }

    #[test]
    fn each_account_refreshes_with_its_own_client() {
        let (url, bodies) = capturing_endpoint(json!({"access_token": "tok", "expires_in": 3600}));
        let state = OauthState::new(test_provider(&url), None);
        state.seed(&mut BTreeMap::from([
            (
                "connector.oauth.testprov.client_id".to_string(),
                "cid-seeded".to_string(),
            ),
            (
                "connector.oauth.testprov.client_secret".to_string(),
                "sec-seeded".to_string(),
            ),
        ]));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        seed_client(&state, "home@example.com", "cid-a", "sec-a");
        let body = refresh_body(&state, "home@example.com", &bodies);
        assert_eq!(body["refresh_token"], "refresh-home");
        assert_eq!(body["client_id"], "cid-a");
        // an account with no pair of its own has the seeded client
        let body = refresh_body(&state, "work@example.com", &bodies);
        assert_eq!(body["refresh_token"], "refresh-work");
        assert_eq!(body["client_id"], "cid-seeded");
        assert_eq!(body["client_secret"], "sec-seeded");
    }

    #[test]
    fn a_consent_on_the_seeded_client_leaves_no_pair_in_the_slot() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        // the account was on a space client; the space has none now
        seed_account(&state, "u@example.com", "refresh-old");
        seed_client(&state, "u@example.com", "cid-a", "sec-a");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "code", false, None));
        state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0), None)
            .unwrap();
        clicker.join().unwrap();
        assert_eq!(parse_query(&bodies.lock().unwrap()[0])["client_id"], "cid");
        let handle = slot_handle("u@example.com");
        assert!(state.meta_str(&format!("{handle}.client_id")).is_none());
        assert!(state.meta_str(&format!("{handle}.client_secret")).is_none());
        assert_eq!(
            refresh_body(&state, "u@example.com", &bodies)["client_id"],
            "cid"
        );
    }

    /// A store that holds whole rows: the secret in `value`, a metadata
    /// value in `meta.value`.
    struct RowStore(BTreeMap<String, Value>);
    impl crate::broker::SecretSource for RowStore {
        fn read(&self, key: &str) -> Result<Option<String>, String> {
            Ok(self
                .0
                .get(key)
                .and_then(|row| row["value"].as_str().map(str::to_string)))
        }
        fn mark_missing(&self, _key: &str, _about: &Value, _run_id: &str) {}
        fn mark_rejected(&self, _key: &str, _about: &Value, _run_id: &str, _status: u16) {}
        fn read_row(&self, key: &str) -> Result<Option<Value>, String> {
            Ok(self.0.get(key).cloned())
        }
    }

    #[test]
    fn the_store_answers_for_the_client_of_an_account() {
        // another device reconnected the account on client B after this
        // runtime loaded A at boot (ADR-011 §13.4)
        let (url, bodies) = capturing_endpoint(json!({"access_token": "tok", "expires_in": 3600}));
        let mut state = OauthState::new(test_provider(&url), None);
        seed_account(&state, "u@example.com", "refresh-a");
        seed_client(&state, "u@example.com", "cid-a", "sec-a");
        let handle = slot_handle("u@example.com");
        state.source = Some(Arc::new(RowStore(BTreeMap::from([
            (format!("{handle}.refresh"), json!({"value": "refresh-b"})),
            (
                format!("{handle}.client_id"),
                json!({"meta": {"value": "cid-b"}}),
            ),
            (
                format!("{handle}.client_secret"),
                json!({"meta": {"value": "sec-b"}}),
            ),
        ]))));
        let body = refresh_body(&state, "u@example.com", &bodies);
        assert_eq!(body["refresh_token"], "refresh-b");
        assert_eq!(body["client_id"], "cid-b");
        assert_eq!(body["client_secret"], "sec-b");
    }

    #[test]
    fn a_grant_is_refused_when_its_account_is_on_another_client() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, _, calls) = space_client_state_with(&token_url, "");
        seed_account(&state, "u@example.com", "refresh-a");
        seed_client(&state, "u@example.com", "cid-a", "sec-a");
        let err = state
            .connect(
                "testprov",
                ask(None, Some("drafts"), undeclared()),
                Some(5.0),
                pair("cid-b", "sec-b"),
            )
            .unwrap_err();
        assert_eq!(err.type_, "client_changed");
        assert!(err.message.contains("u@example.com"), "{}", err.message);
        assert!(err.message.contains("drafts"), "{}", err.message);
        // before a consent opens: no URL, no request, no row
        assert_eq!(calls.load(Ordering::SeqCst), 0);
        assert!(bodies.lock().unwrap().is_empty());
        let handle = slot_handle("u@example.com");
        assert_eq!(
            state.meta_str(&format!("{handle}.client_id")).as_deref(),
            Some("cid-a")
        );
        // the same client with a rotated secret is not another client
        let slot = state.clone();
        let waiter = std::thread::spawn(move || {
            slot.connect(
                "testprov",
                ask(None, Some("drafts"), undeclared()),
                Some(0.05),
                pair("cid-a", "sec-a2"),
            )
        });
        assert_eq!(waiter.join().unwrap().unwrap_err().type_, "consent_timeout");
        state.shutdown.store(true, Ordering::SeqCst);
    }

    #[test]
    fn a_grant_approved_as_an_account_on_another_client_is_revoked() {
        // the consent names u@example.com; `connect` checked the hinted
        // account, which is on the client of the consent
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (revoke_url, revoked) = capturing_endpoint(json!({}));
        let (state, url_slot, _) = space_client_state_with(&token_url, &revoke_url);
        seed_account(&state, "hint@example.com", "refresh-hint");
        seed_client(&state, "hint@example.com", "cid-b", "sec-b");
        seed_account(&state, "u@example.com", "refresh-a");
        seed_client(&state, "u@example.com", "cid-a", "sec-a");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "code", false, None));
        let err = state
            .connect(
                "testprov",
                ask(Some("hint@example.com"), Some("drafts"), undeclared()),
                Some(5.0),
                pair("cid-b", "sec-b"),
            )
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "client_changed");
        assert!(err.message.contains("u@example.com"), "{}", err.message);
        // the new token is not kept, so it does not stay alive
        assert_eq!(
            parse_query(&revoked.lock().unwrap()[0])["token"],
            "refresh-new"
        );
        for address in ["u@example.com", "hint@example.com"] {
            let key = format!("{}.drafts.refresh", slot_handle(address));
            assert!(state.secret(&key).is_none(), "{key}");
        }
        assert_eq!(
            state
                .meta_str(&format!("{}.client_id", slot_handle("u@example.com")))
                .as_deref(),
            Some("cid-a")
        );
    }

    #[test]
    fn a_reconnect_on_another_client_replaces_it_and_ends_the_other_grants() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (revoke_url, revoked) = capturing_endpoint(json!({}));
        let (state, url_slot, _) = space_client_state_with(&token_url, &revoke_url);
        seed_two_grants(&state, "u@example.com", "cid-a");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "code", false, None));
        let out = state
            .connect(
                "testprov",
                ask(None, None, undeclared()),
                Some(5.0),
                pair("cid-b", "sec-b"),
            )
            .unwrap();
        clicker.join().unwrap();
        assert_eq!(out["ended"], json!(["drafts"]));
        let handle = slot_handle("u@example.com");
        // the same slot, the new token and the new pair
        assert_eq!(
            state.secret(&format!("{handle}.refresh")).as_deref(),
            Some("refresh-new")
        );
        assert_eq!(
            state.meta_str(&format!("{handle}.client_id")).as_deref(),
            Some("cid-b")
        );
        // the drafts token belonged to the old client
        assert!(state.secret(&format!("{handle}.drafts.refresh")).is_none());
        assert!(state
            .meta_str(&format!("{handle}.drafts.granted_scopes"))
            .is_none());
        // one revoke ends every grant of the old client
        let revoked = revoked.lock().unwrap();
        assert_eq!(revoked.len(), 1);
        assert_eq!(parse_query(&revoked[0])["token"], "refresh-old");
        let st = state
            .status("testprov", None, &["read".into(), "drafts".into()])
            .unwrap();
        assert_eq!(st["accounts"][0]["client"], json!("cid-b"));
        assert_eq!(st["grants"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn a_reconnect_on_the_same_client_keeps_the_other_grants() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (revoke_url, revoked) = capturing_endpoint(json!({}));
        let (state, url_slot, _) = space_client_state_with(&token_url, &revoke_url);
        seed_two_grants(&state, "u@example.com", "cid-a");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "code", false, None));
        let out = state
            .connect(
                "testprov",
                ask(None, None, undeclared()),
                Some(5.0),
                pair("cid-a", "sec-rotated"),
            )
            .unwrap();
        clicker.join().unwrap();
        assert!(out.get("ended").is_none(), "{out}");
        let handle = slot_handle("u@example.com");
        assert_eq!(
            state.secret(&format!("{handle}.drafts.refresh")).as_deref(),
            Some("refresh-old-drafts")
        );
        assert!(revoked.lock().unwrap().is_empty());
        // the same client with a new secret: the new secret is stored
        assert_eq!(
            state
                .meta_str(&format!("{handle}.client_secret"))
                .as_deref(),
            Some("sec-rotated")
        );
    }

    #[test]
    fn disconnect_deletes_the_pair_of_the_account() {
        let state = OauthState::new(test_provider("http://127.0.0.1:1/token"), None);
        seed_account(&state, "home@example.com", "refresh-home");
        seed_client(&state, "home@example.com", "cid-a", "sec-a");
        seed_account(&state, "work@example.com", "refresh-work");
        seed_client(&state, "work@example.com", "cid-b", "sec-b");
        let st = state
            .status("testprov", Some("home@example.com"), &[])
            .unwrap();
        assert_eq!(st["accounts"][0]["client"], json!("cid-a"));
        assert_eq!(st["accounts"][1]["client"], json!("cid-b"));
        state
            .disconnect("testprov", Some("home@example.com"), &[], None)
            .unwrap();
        let home = slot_handle("home@example.com");
        assert!(state.meta_str(&format!("{home}.client_id")).is_none());
        assert!(state.meta_str(&format!("{home}.client_secret")).is_none());
        // the other account keeps its own
        assert_eq!(
            state
                .meta_str(&format!("{}.client_id", slot_handle("work@example.com")))
                .as_deref(),
            Some("cid-b")
        );
    }
}
