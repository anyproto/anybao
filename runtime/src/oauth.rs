//! The shell of managed OAuth (ADR-011 §14.2): it performs the effects
//! of the provider machines of `anyrt-oauth` and reports every answer as
//! the next event. It decides nothing — which account, which token,
//! what to write and when to revoke are all in the machine.
//!
//! Custody rule (ADR-011 §1): no token — access, refresh, or
//! authorization code — is ever returned to guest code, written to a
//! synced field, or recorded in a trace.

use crate::broker::EffectFailure;
use anyrt_oauth::machine::{
    Answer, Call, CallId, ConsentId, Effect, Event, Exchange, Granted, Provider, Redirect,
    TokenAnswer, Wrote, CONSENT_WINDOW_S,
};
use anyrt_oauth::rows::{provider_handle, Account, Change, Rows, Write};
use anyrt_oauth::{Failure, Token};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{channel, Receiver as Replies, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub use anyrt_oauth::machine::{ConnectAsk, ConsentScopes};
pub use anyrt_oauth::{OauthClient, ProviderDescriptor, OAUTH_REF_PREFIX};

/// Built-in provider table (ADR-011 §2) — host-only data, never merged
/// into guest-readable config (embedded in the binary, not the
/// config_defaults one).
const PROVIDERS: &str = include_str!("oauth_providers.json");

const TOKEN_TIMEOUT_S: u64 = 30;

/// `oauth.connect`'s default blocking wait (ADR-011 §5, resolved Q3);
/// afterwards the guest polls `oauth.status`.
const CONNECT_TIMEOUT_S: f64 = 120.0;

/// How often a wait looks at the clock and at the shutdown flag.
const POLL: Duration = Duration::from_millis(250);

pub fn builtin_providers() -> BTreeMap<String, ProviderDescriptor> {
    serde_json::from_str(PROVIDERS).expect("oauth_providers.json is valid JSON")
}

/// Where the rows of the providers live (ADR-006 §3, ADR-021 §4). serve
/// implements it over the secrets object; a runtime with no store uses
/// `MemoryStore` behind the same interface (ADR-011 §14.3 rule 3).
pub trait OauthStore: Send + Sync {
    /// Every row whose key starts with `prefix`, from one query. Err =
    /// the store did not answer, which is not the same as no rows.
    fn read(&self, prefix: &str) -> Result<Rows, String>;
    /// Write or delete one row.
    fn write(&self, change: &Change) -> Result<(), String>;
}

/// The rows of a runtime with no secrets object: nothing survives the
/// process.
#[derive(Default)]
pub struct MemoryStore(Mutex<Rows>);

impl OauthStore for MemoryStore {
    fn read(&self, _prefix: &str) -> Result<Rows, String> {
        Ok(self.0.lock().expect("oauth rows lock poisoned").clone())
    }

    fn write(&self, change: &Change) -> Result<(), String> {
        self.0
            .lock()
            .expect("oauth rows lock poisoned")
            .apply(change);
        Ok(())
    }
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

/// What a request gets for its credential (ADR-011 §6).
pub enum Access {
    Fresh {
        token: String,
        account: Account,
    },
    /// The grant is there, and only the provider can give an access
    /// token: call `refresh`.
    Stale {
        account: Account,
    },
}

/// The receiver of one open consent: what the exchange of its code
/// needs, made here and never leaving this process (ADR-011 §5.1).
#[derive(Clone)]
struct Consent {
    verifier: String,
    redirect_uri: String,
    /// Set when the consent is over: the receiver thread ends.
    closed: Arc<AtomicBool>,
}

type Reply = Result<Answer, Failure>;

/// One per process, shared across runs/threads: per-run broker
/// snapshots never hold oauth material (`seed` drains it).
pub struct OauthState {
    pub providers: BTreeMap<String, ProviderDescriptor>,
    /// One machine for each provider, made on first use. The lock is
    /// held for a step, never during I/O.
    machines: Mutex<BTreeMap<String, Arc<Mutex<Provider>>>>,
    store: Arc<dyn OauthStore>,
    /// The same store, when it is the one in memory: `seed` fills it.
    memory: Option<Arc<MemoryStore>>,
    /// The calls that wait for their reply.
    callers: Mutex<BTreeMap<CallId, Sender<Reply>>>,
    calls: AtomicU64,
    /// The open consents, by provider and consent id.
    consents: Mutex<BTreeMap<(String, ConsentId), Consent>>,
    /// Wiring sets these before the Arc: lib-mode consent delivery, the
    /// lib-mode return URL the receiver's page sends the browser to, and
    /// the serve shutdown flag flow threads observe.
    pub consent: Option<ConsentHook>,
    pub return_url: Option<String>,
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

/// Escape text for an HTML attribute or element body.
fn html_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            c => out.push(c),
        }
    }
    out
}

fn fail(type_: &str, message: String) -> EffectFailure {
    EffectFailure {
        type_: type_.into(),
        message,
    }
}

impl OauthState {
    /// `store`: None = a runtime with no secrets object.
    pub fn new(
        providers: BTreeMap<String, ProviderDescriptor>,
        store: Option<Arc<dyn OauthStore>>,
    ) -> Self {
        let memory = store.is_none().then(Arc::<MemoryStore>::default);
        let store = match (store, &memory) {
            (Some(s), _) => s,
            (None, m) => m.clone().expect("made above"),
        };
        OauthState {
            providers,
            machines: Mutex::new(BTreeMap::new()),
            store,
            memory,
            callers: Mutex::new(BTreeMap::new()),
            calls: AtomicU64::new(0),
            consents: Mutex::new(BTreeMap::new()),
            consent: None,
            return_url: None,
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

    /// Drain every `connector.oauth.*` entry OUT of the map brokers are
    /// cloned from (ADR-011 §4/§6): a per-run secret snapshot never
    /// contains a refresh token, so the static injection path
    /// structurally cannot leak one. With a store the rows are the
    /// truth (ADR-021 §4) and the drained values are dropped.
    pub fn seed(&self, secrets: &mut BTreeMap<String, String>) {
        let own = |k: &String, _: &mut String| k.starts_with(OAUTH_REF_PREFIX);
        for (key, value) in secrets.extract_if(.., own) {
            if let Some(m) = self.memory.as_ref().filter(|_| !value.is_empty()) {
                let _ = m.write(&Change::Value(key, Some(Token::new(value))));
            }
        }
    }

    // --- the calls ----------------------------------------------------------

    /// The access token of a grant, if one is cached or on its way.
    /// `account`: None = the default account (ADR-011 §11). `grant`:
    /// None = the base grant.
    pub fn access(
        self: &Arc<Self>,
        provider: &str,
        account: Option<&str>,
        grant: Option<&str>,
    ) -> Result<Access, EffectFailure> {
        let call = Call::Token {
            account: account.map(str::to_string),
            grant: grant.map(str::to_string),
            exchange: false,
        };
        match self.call(provider, call)? {
            Answer::Access { token, account, .. } => Ok(Access::Fresh {
                token: token.expose().to_string(),
                account,
            }),
            Answer::Stale { account } => Ok(Access::Stale { account }),
            Answer::Out(_) => unreachable!("the answer of another call"),
        }
    }

    /// The same, with the refresh-token exchange (ADR-011 §6). Returns
    /// the effect output `{ok, expiresAt, scope, rotated}`, which has no
    /// token material, and beside it the access token for the request.
    pub fn refresh(
        self: &Arc<Self>,
        provider: &str,
        account: Option<&str>,
        grant: Option<&str>,
    ) -> Result<(Value, String), EffectFailure> {
        let call = Call::Token {
            account: account.map(str::to_string),
            grant: grant.map(str::to_string),
            exchange: true,
        };
        match self.call(provider, call)? {
            Answer::Access { token, out, .. } => Ok((out, token.expose().to_string())),
            _ => unreachable!("the answer of another call"),
        }
    }

    /// `oauth.connect` (ADR-011 §5): run consent, return no tokens.
    /// Blocks up to `timeout_s` (default 120s, capped at the 5-minute
    /// window); the receiver runs on to window end — a late completion
    /// is observable via `oauth.status`.
    pub fn connect(
        self: &Arc<Self>,
        provider: &str,
        ask: ConnectAsk,
        timeout_s: Option<f64>,
    ) -> Result<Value, EffectFailure> {
        let timeout = timeout_s
            .unwrap_or(CONNECT_TIMEOUT_S)
            .clamp(0.05, CONSENT_WINDOW_S);
        let deadline = now_s() + timeout;
        self.out(provider, Call::Connect { ask, deadline })
    }

    /// `oauth.status` (ADR-011 §5, §11.4): no network. `grants`: the
    /// declared grant names, the base grant first (empty = none).
    pub fn status(
        self: &Arc<Self>,
        provider: &str,
        account: Option<&str>,
        grants: &[String],
    ) -> Result<Value, EffectFailure> {
        let call = Call::Status {
            account: account.map(str::to_string),
            grants: grants.to_vec(),
        };
        self.out(provider, call)
    }

    /// `oauth.set_default` (ADR-011 §11.4): the account a request with
    /// no `account` reads from here on.
    pub fn set_default(
        self: &Arc<Self>,
        provider: &str,
        account: &str,
    ) -> Result<Value, EffectFailure> {
        let account = account.to_string();
        self.out(provider, Call::SetDefault { account })
    }

    /// `oauth.disconnect` (ADR-011 §8, §11.4, §14): delete the rows,
    /// then revoke at the provider. `only`: one grant that is not the
    /// base grant; None = the whole account.
    pub fn disconnect(
        self: &Arc<Self>,
        provider: &str,
        account: Option<&str>,
        only: Option<&str>,
    ) -> Result<Value, EffectFailure> {
        let call = Call::Disconnect {
            account: account.map(str::to_string),
            only: only.map(str::to_string),
        };
        self.out(provider, call)
    }

    fn out(self: &Arc<Self>, provider: &str, call: Call) -> Result<Value, EffectFailure> {
        match self.call(provider, call)? {
            Answer::Out(v) => Ok(v),
            _ => unreachable!("the answer of another call"),
        }
    }

    // --- the loop: events in, effects out -----------------------------------

    fn machine(&self, provider: &str) -> Option<Arc<Mutex<Provider>>> {
        let desc = self.providers.get(provider)?;
        let mut machines = self.machines.lock().expect("oauth machines lock poisoned");
        let machine = machines
            .entry(provider.to_string())
            .or_insert_with(|| Arc::new(Mutex::new(Provider::new(provider, desc.clone()))));
        Some(machine.clone())
    }

    fn call(self: &Arc<Self>, provider: &str, call: Call) -> Result<Answer, EffectFailure> {
        let machine = self
            .machine(provider)
            .ok_or_else(|| fail("not_configured", format!("no oauth provider {provider:?}")))?;
        let deadline = match &call {
            Call::Connect { deadline, .. } => Some(*deadline),
            _ => None,
        };
        let id = self.calls.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = channel();
        self.callers
            .lock()
            .expect("oauth callers lock poisoned")
            .insert(id, tx);
        self.step(provider, Event::Call { id, call });
        let reply = self.wait(provider, &machine, &rx, deadline);
        self.callers
            .lock()
            .expect("oauth callers lock poisoned")
            .remove(&id);
        reply.map_err(|f| fail(&f.kind, f.message))
    }

    fn wait(
        self: &Arc<Self>,
        provider: &str,
        machine: &Mutex<Provider>,
        rx: &Replies<Reply>,
        deadline: Option<f64>,
    ) -> Reply {
        loop {
            let left = deadline.map_or(POLL, |d| {
                Duration::from_secs_f64((d - now_s()).clamp(0.005, POLL.as_secs_f64()))
            });
            match rx.recv_timeout(left) {
                Ok(reply) => return reply,
                Err(RecvTimeoutError::Timeout) if !machine.is_poisoned() => {}
                // a panic inside a step: nobody will reply
                Err(_) => {
                    return Err(Failure {
                        kind: "RuntimeError".into(),
                        message: format!("the oauth machine of {provider} stopped"),
                    })
                }
            }
            // only a consent waits for time (every other wait ends with
            // the timeout of its own request)
            if let Some(d) = deadline {
                if self.shutdown.load(Ordering::Relaxed) {
                    self.step(provider, Event::Shutdown);
                } else if now_s() >= d {
                    self.step(provider, Event::Tick);
                }
            }
        }
    }

    /// One event into the machine, and its effects into the world. Each
    /// slow effect has a thread of its own: the caller that made this
    /// step may already have its reply, and the work may be for another.
    fn step(self: &Arc<Self>, provider: &str, event: Event) {
        let Some(machine) = self.machine(provider) else {
            return;
        };
        let effects = match machine.lock() {
            Ok(mut m) => m.step(now_s(), event),
            Err(_) => return, // the callers see it (`wait`)
        };
        for effect in effects {
            match effect {
                Effect::Reply { call, result } => {
                    let callers = self.callers.lock().expect("oauth callers lock poisoned");
                    if let Some(tx) = callers.get(&call) {
                        let _ = tx.send(result);
                    }
                }
                Effect::Close { consent } => self.close(provider, consent),
                slow => {
                    let (state, name, work) = (self.clone(), provider.to_string(), slow.clone());
                    let run = move || state.perform(&name, work);
                    if std::thread::Builder::new()
                        .name("oauth".into())
                        .spawn(run)
                        .is_err()
                    {
                        self.perform(provider, slow);
                    }
                }
            }
        }
    }

    /// Perform one effect and report its answer. A panic in a store or
    /// in the consent hook of an embedder is a failed effect: the
    /// machine always gets an answer.
    fn perform(self: &Arc<Self>, provider: &str, effect: Effect) {
        fn guarded<T>(work: impl FnOnce() -> T, failed: impl FnOnce(String) -> T) -> T {
            catch_unwind(AssertUnwindSafe(work)).unwrap_or_else(|_| failed("it panicked".into()))
        }
        let event = match effect {
            Effect::Read => {
                Event::Rows(guarded(|| self.store.read(&provider_handle(provider)), Err))
            }
            Effect::Write(w) => Event::Wrote(guarded(|| self.write(provider, &w), Wrote::Failed)),
            Effect::Exchange { id, client, with } => Event::Token {
                id,
                answer: guarded(
                    || self.exchange(provider, &client, with),
                    TokenAnswer::Failed,
                ),
            },
            Effect::Revoke { id, token } => Event::Revoked {
                id,
                ok: guarded(|| self.revoke(provider, &token), |_| false),
            },
            Effect::Open {
                consent,
                client_id,
                scopes,
                login_hint,
            } => {
                let open = || self.open(provider, consent, &client_id, &scopes, login_hint);
                match guarded(open, Err) {
                    Ok(()) => return,
                    Err(e) => Event::Redirect {
                        consent,
                        redirect: Redirect::NotOpened(e),
                    },
                }
            }
            Effect::Reply { .. } | Effect::Close { .. } => unreachable!("performed in `step`"),
        };
        self.step(provider, event);
    }

    // --- the effects --------------------------------------------------------

    /// The rows, in their order. The machine has one store operation in
    /// flight, so nothing of this process comes between the guard and
    /// the write.
    fn write(&self, provider: &str, w: &Write) -> Wrote {
        if let Some((row, token)) = &w.guard {
            match self.store.read(&provider_handle(provider)) {
                Err(e) => return Wrote::Unreadable(e),
                Ok(rows) if rows.values.get(row) != Some(token) => return Wrote::Refused,
                Ok(_) => {}
            }
        }
        for change in &w.changes {
            if let Err(e) = self.store.write(change) {
                let (Change::Value(key, _) | Change::Meta(key, _)) = change;
                tracing::warn!("oauth: could not write {key} ({e})");
                return Wrote::Failed(e);
            }
        }
        Wrote::Done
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

    /// The token endpoint: a refresh token, or the code of a consent
    /// with its verifier (ADR-011 §5, §6).
    fn exchange(&self, provider: &str, client: &OauthClient, with: Exchange) -> TokenAnswer {
        let own = [
            ("client_id", client.id.as_str()),
            ("client_secret", client.secret.as_str()),
        ];
        let url = &self.providers[provider].token_url;
        let resp = match &with {
            Exchange::Refresh(token) => {
                let form = [
                    ("grant_type", "refresh_token"),
                    ("refresh_token", token.expose()),
                ];
                self.post_form(url, &[&form[..], &own[..]].concat())
            }
            Exchange::Code { consent, code } => {
                let Some(c) = self.take_consent(provider, *consent) else {
                    return TokenAnswer::Failed("the consent is closed".into());
                };
                let form = [
                    ("grant_type", "authorization_code"),
                    ("code", code.expose()),
                    ("redirect_uri", &c.redirect_uri),
                    ("code_verifier", &c.verifier),
                ];
                self.post_form(url, &[&form[..], &own[..]].concat())
            }
        };
        match resp {
            // only the provider's error CODE travels into messages —
            // never the raw body (structural redaction, ADR-011 §9)
            Ok((status, body)) if status >= 400 => TokenAnswer::Refused {
                status,
                code: body["error"].as_str().unwrap_or("").to_string(),
            },
            Ok((_, body)) => granted(&body),
            Err(e) => TokenAnswer::Failed(format!("token endpoint unreachable: {e}")),
        }
    }

    fn revoke(&self, provider: &str, token: &Token) -> bool {
        self.post_form(
            &self.providers[provider].revoke_url,
            &[("token", token.expose())],
        )
        .is_ok_and(|(code, _)| code < 400)
    }

    fn consents(&self) -> std::sync::MutexGuard<'_, BTreeMap<(String, ConsentId), Consent>> {
        self.consents.lock().expect("oauth consents lock poisoned")
    }

    fn take_consent(&self, provider: &str, id: ConsentId) -> Option<Consent> {
        self.consents().remove(&(provider.to_string(), id))
    }

    /// The effects of two steps can run in any order: a close that comes
    /// before its open leaves a closed entry for it to find.
    fn close(&self, provider: &str, id: ConsentId) {
        let mut consents = self.consents();
        match consents.remove(&(provider.to_string(), id)) {
            Some(c) => c.closed.store(true, Ordering::Relaxed),
            None => {
                let closed = Consent {
                    verifier: String::new(),
                    redirect_uri: String::new(),
                    closed: Arc::new(AtomicBool::new(true)),
                };
                consents.insert((provider.to_string(), id), closed);
            }
        }
    }

    /// Bind the loopback receiver FIRST (a URL whose receiver isn't
    /// listening is a dead-end consent), build the consent URL (PKCE
    /// S256 + state, ADR-011 §5.1), start the receiver thread, deliver
    /// the URL.
    fn open(
        self: &Arc<Self>,
        provider: &str,
        id: ConsentId,
        client_id: &str,
        scopes: &[String],
        login_hint: Option<String>,
    ) -> Result<(), String> {
        let desc = &self.providers[provider];
        let (verifier, challenge) = pkce_pair();
        let state_tok = rand_hex(32);
        let server = tiny_http::Server::http("127.0.0.1:0").map_err(|e| e.to_string());
        let port = server
            .as_ref()
            .ok()
            .and_then(|s| s.server_addr().to_ip())
            .map(|a| a.port())
            .unwrap_or(0);
        let redirect_uri = format!("http://127.0.0.1:{port}/oauth/callback");
        let closed = Arc::new(AtomicBool::new(false));
        let consent = Consent {
            verifier,
            redirect_uri: redirect_uri.clone(),
            closed: closed.clone(),
        };
        {
            let mut consents = self.consents();
            let key = (provider.to_string(), id);
            if consents.remove(&key).is_some() {
                return Ok(()); // closed before it opened
            }
            consents.insert(key, consent);
        }
        let server = server?;

        let mut params: Vec<(String, String)> = vec![
            ("response_type".into(), "code".into()),
            ("client_id".into(), client_id.to_string()),
            ("redirect_uri".into(), redirect_uri),
            ("scope".into(), scopes.join(" ")),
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
        let (state, name) = (self.clone(), provider.to_string());
        std::thread::Builder::new()
            .name("oauth-consent".into())
            .spawn(move || state.receive(&name, id, server, &state_tok, &closed))
            .map_err(|e| e.to_string())?;
        self.deliver_consent(ConsentRequest {
            provider: provider.to_string(),
            url,
        });
        Ok(())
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

    /// The receiver's last word to the browser once consent ends (ADR-011
    /// §5.1). With a non-empty embedder return URL the page sends the
    /// browser there — the app's own scheme, so the OS brings the app
    /// forward — and keeps a link for a browser that asks first or
    /// refuses. Without one (or with a blank value, which would produce
    /// `href=""` and reload the closed callback URL) it is the plain text
    /// the CLI has always shown.
    fn finished_page(&self, outcome: &str) -> tiny_http::Response<std::io::Cursor<Vec<u8>>> {
        let Some(url) = self
            .return_url
            .as_deref()
            .map(str::trim)
            .filter(|u| !u.is_empty())
        else {
            return tiny_http::Response::from_string(format!("{outcome} — you can close this tab"));
        };
        let outcome = html_escape(outcome);
        let page = format!(
            "<!doctype html>\n\
             <meta charset=\"utf-8\">\n\
             <meta name=\"color-scheme\" content=\"light dark\">\n\
             <title>{outcome}</title>\n\
             <p>{outcome} — returning you to the app. You can close this tab.</p>\n\
             <p><a id=\"return\" href=\"{href}\">Return to the app</a></p>\n\
             <script>location.href = document.getElementById(\"return\").href</script>\n",
            href = html_escape(url),
        );
        let html =
            tiny_http::Header::from_bytes(&b"Content-Type"[..], &b"text/html; charset=utf-8"[..])
                .expect("static header is valid");
        tiny_http::Response::from_string(page).with_header(html)
    }

    /// The receiver: single-use, it ends when its consent closes. A
    /// `state` mismatch tears it down (a forged or replayed redirect
    /// gets no retries against a live verifier).
    fn receive(
        self: &Arc<Self>,
        provider: &str,
        consent: ConsentId,
        server: tiny_http::Server,
        state_tok: &str,
        closed: &AtomicBool,
    ) {
        let window = Instant::now() + Duration::from_secs_f64(CONSENT_WINDOW_S);
        while !closed.load(Ordering::Relaxed) {
            if self.shutdown.load(Ordering::Relaxed) {
                return self.step(provider, Event::Shutdown);
            }
            if Instant::now() >= window {
                // the machine closes the consent by its own clock
                self.step(provider, Event::Tick);
            }
            let Ok(Some(req)) = server.recv_timeout(POLL) else {
                continue;
            };
            let url = req.url().to_string();
            let (path, query) = url.split_once('?').unwrap_or((url.as_str(), ""));
            if path != "/oauth/callback" {
                let _ = req
                    .respond(tiny_http::Response::from_string("not found").with_status_code(404));
                continue;
            }
            let mut q = parse_query(query);
            let (redirect, resp) = if q.get("state").map(String::as_str) != Some(state_tok) {
                (
                    Redirect::WrongState,
                    tiny_http::Response::from_string("state mismatch").with_status_code(400),
                )
            } else if let Some(e) = q.remove("error") {
                (
                    Redirect::Denied(e),
                    self.finished_page("authorization was denied"),
                )
            } else if let Some(code) = q.remove("code") {
                (
                    Redirect::Code(Token::new(code)),
                    self.finished_page("consent received"),
                )
            } else {
                (
                    Redirect::NoCode,
                    tiny_http::Response::from_string("missing code").with_status_code(400),
                )
            };
            let _ = req.respond(resp);
            return self.step(provider, Event::Redirect { consent, redirect });
        }
    }
}

/// A 2xx body of the token endpoint.
fn granted(body: &Value) -> TokenAnswer {
    let token = |k: &str| body[k].as_str().filter(|t| !t.is_empty()).map(Token::new);
    let Some(access) = token("access_token") else {
        return TokenAnswer::Failed("token endpoint answered 2xx without an access_token".into());
    };
    TokenAnswer::Granted(Granted {
        access,
        expires_in: body["expires_in"].as_f64().unwrap_or(3600.0),
        scope: body["scope"].as_str().unwrap_or("").to_string(),
        refresh: token("refresh_token"),
        // the id_token's email claim, decoded unverified: it arrived over
        // TLS from the token endpoint WE chose (ADR-011 §5)
        address: body["id_token"].as_str().and_then(id_token_email),
    })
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

/// What the tests of this module and of the broker look at.
#[cfg(test)]
impl OauthState {
    fn rows(&self) -> Rows {
        self.store.read(OAUTH_REF_PREFIX).unwrap()
    }

    pub fn secret(&self, key: &str) -> Option<String> {
        let rows = self.rows();
        rows.values.get(key).map(|t| t.expose().to_string())
    }

    pub fn meta_str(&self, key: &str) -> Option<String> {
        self.rows().meta_str(key).map(str::to_string)
    }

    pub fn seed_meta(&self, key: &str, value: Value) {
        self.store
            .write(&Change::Meta(key.to_string(), Some(value)))
            .unwrap();
    }

    /// The account a request means, or its typed miss.
    fn account_of(
        self: &Arc<Self>,
        provider: &str,
        account: Option<&str>,
    ) -> Result<Account, EffectFailure> {
        match self.access(provider, account, None)? {
            Access::Fresh { account, .. } | Access::Stale { account } => Ok(account),
        }
    }

    fn with_machine<T>(&self, f: impl FnOnce(&mut Provider) -> T) -> T {
        f(&mut self.machine("testprov").unwrap().lock().unwrap())
    }

    fn fresh_token(&self, key: &str) -> Option<String> {
        self.with_machine(|m| m.cached_token(key).map(|t| t.expose().to_string()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use anyrt_oauth::rows::slot_of;
    use serde_json::json;
    use std::sync::atomic::AtomicUsize;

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
            client: None,
        }
    }

    /// `ask`, on the client of a space.
    fn ask_on(
        (id, secret): (&str, &str),
        account: Option<&str>,
        grant: Option<&str>,
    ) -> ConnectAsk {
        ConnectAsk {
            client: Some(OauthClient {
                id: id.into(),
                secret: secret.into(),
            }),
            ..ask(account, grant, undeclared())
        }
    }

    /// A store with a log, whose writes fail when `broken`.
    #[derive(Default)]
    struct TestStore {
        rows: MemoryStore,
        log: Mutex<Vec<(String, String)>>,
        broken: bool,
    }
    impl OauthStore for TestStore {
        fn read(&self, prefix: &str) -> Result<Rows, String> {
            self.rows.read(prefix)
        }
        fn write(&self, change: &Change) -> Result<(), String> {
            if self.broken {
                return Err("store write failed".into());
            }
            if let Change::Value(k, v) = change {
                let v = v.as_ref().map_or("", |t| t.expose());
                self.log.lock().unwrap().push((k.clone(), v.into()));
            }
            self.rows.write(change)
        }
    }

    fn test_store(broken: bool) -> Arc<TestStore> {
        let store = TestStore {
            broken,
            ..TestStore::default()
        };
        for (sub, v) in [("refresh", "refresh-secret"), ("client_id", "cid")] {
            let key = format!("connector.oauth.testprov.{sub}");
            let _ = store.rows.write(&Change::Value(key, Some(Token::new(v))));
        }
        Arc::new(store)
    }

    fn state_on(token_url: &str, store: Arc<TestStore>) -> Arc<OauthState> {
        Arc::new(OauthState::new(test_provider(token_url), Some(store)))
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

    fn seeded_state(token_url: &str) -> Arc<OauthState> {
        let state = Arc::new(OauthState::new(test_provider(token_url), None));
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

    #[test]
    fn refresh_caches_and_reports_no_token_material() {
        let (url, hits) = fake_token_endpoint(vec![(
            200,
            json!({"access_token": "tok-access", "expires_in": 3600, "scope": "a b"}),
        )]);
        let state = seeded_state(&url);
        let (out, _) = state.refresh("testprov", None, None).unwrap();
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
        let store = test_store(false);
        let state = state_on(&url, store.clone());
        let (out, _) = state.refresh("testprov", None, None).unwrap();
        assert_eq!(out["rotated"], json!(true));
        assert_eq!(
            *store.log.lock().unwrap(),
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
        let store = test_store(false);
        let state = state_on(&url, store.clone());
        let err = state.refresh("testprov", None, None).unwrap_err();
        assert_eq!(err.type_, "oauth_reconsent_required");
        assert!(state.secret("connector.oauth.testprov.refresh").is_none());
        // stored value deleted through the empty-value path
        assert_eq!(
            *store.log.lock().unwrap(),
            vec![(
                "connector.oauth.testprov.refresh".to_string(),
                String::new()
            )]
        );
        // and the next attempt is not_connected, not another exchange
        let err = state.refresh("testprov", None, None).unwrap_err();
        assert_eq!(err.type_, "not_connected");
    }

    #[test]
    fn missing_client_id_is_not_configured() {
        let (url, hits) = fake_token_endpoint(vec![]);
        let state = Arc::new(OauthState::new(test_provider(&url), None));
        let mut seeds = BTreeMap::from([(
            "connector.oauth.testprov.refresh".to_string(),
            "r".to_string(),
        )]);
        state.seed(&mut seeds);
        let err = state.refresh("testprov", None, None).unwrap_err();
        assert_eq!(err.type_, "not_configured");
        assert!(err.message.contains("client_id"));
        assert_eq!(hits.load(Ordering::SeqCst), 0);
    }

    // --- the consent flow (ADR-011 §5, transport A) ---------------------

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
        connect_state_returning(token_url, revoke_url, None)
    }

    /// `connect_state` with the embedder's return URL set (§5.1).
    fn connect_state_returning(
        token_url: &str,
        revoke_url: &str,
        return_url: Option<&str>,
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
        state.return_url = return_url.map(String::from);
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

    /// The consent URL, once the host delivered it.
    fn consent_url(url_slot: &Mutex<Option<String>>) -> String {
        let deadline = Instant::now() + Duration::from_secs(3);
        loop {
            if let Some(u) = url_slot.lock().unwrap().clone() {
                return u;
            }
            assert!(Instant::now() < deadline, "consent URL never delivered");
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    /// Play the human+browser: wait for the consent URL, then hit the
    /// loopback receiver. Returns the consent URL's query params.
    fn complete_consent(
        url_slot: &Arc<Mutex<Option<String>>>,
        code: &str,
        wrong_state: bool,
        error: Option<&str>,
    ) -> BTreeMap<String, String> {
        consent_callback(url_slot, code, wrong_state, error).0
    }

    /// `complete_consent` that also returns what the browser was shown:
    /// the receiver page's `(content-type, body)`.
    fn consent_callback(
        url_slot: &Arc<Mutex<Option<String>>>,
        code: &str,
        wrong_state: bool,
        error: Option<&str>,
    ) -> (BTreeMap<String, String>, Option<(String, String)>) {
        let url = consent_url(url_slot);
        let q = parse_query(url.split_once('?').expect("consent url has a query").1);
        let redirect = q["redirect_uri"].clone();
        let state_tok = if wrong_state { "WRONG" } else { &q["state"] };
        let cb = match error {
            Some(e) => format!("{redirect}?error={e}&state={state_tok}"),
            None => format!("{redirect}?code={code}&state={state_tok}"),
        };
        let page = ureq::get(&cb)
            .config()
            .timeout_global(Some(Duration::from_secs(2)))
            .build()
            .call()
            .ok()
            .map(|mut resp| {
                let content_type = resp
                    .headers()
                    .get("content-type")
                    .and_then(|v| v.to_str().ok())
                    .unwrap_or("")
                    .to_string();
                let body = resp.body_mut().read_to_string().unwrap_or_default();
                (content_type, body)
            });
        (q, page)
    }

    #[test]
    fn consent_page_sends_the_browser_back_to_the_app() {
        // granted: the page hands the browser to the embedder's scheme
        // (so the OS brings the app forward) and keeps a link to it.
        // Says "consent received" (not "authorized") because token
        // exchange has not run yet and may still fail.
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state_returning(&token_url, "", Some("any://"));
        let slot = url_slot.clone();
        let clicker =
            std::thread::spawn(move || consent_callback(&slot, "authcode1", false, None).1);
        let out = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
            .unwrap();
        let (content_type, body) = clicker.join().unwrap().expect("receiver answered");
        assert_eq!(out["ok"], json!(true));
        assert!(content_type.starts_with("text/html"), "{content_type}");
        assert!(
            body.contains("consent received — returning you to the app"),
            "{body}"
        );
        assert!(body.contains(r#"<a id="return" href="any://">"#), "{body}");
        assert!(body.contains("location.href"), "{body}");

        // denied: the app reports the failure, so the browser goes back too
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state_returning(&token_url, "", Some("any://"));
        let slot = url_slot.clone();
        let clicker =
            std::thread::spawn(move || consent_callback(&slot, "", false, Some("access_denied")).1);
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
            .unwrap_err();
        let (content_type, body) = clicker.join().unwrap().expect("receiver answered");
        assert_eq!(err.type_, "consent_denied");
        assert!(content_type.starts_with("text/html"), "{content_type}");
        assert!(
            body.contains("authorization was denied — returning you to the app"),
            "{body}"
        );
        assert!(body.contains(r#"href="any://""#), "{body}");
    }

    #[test]
    fn consent_page_without_a_return_url_is_plain_text() {
        let (token_url, _) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker =
            std::thread::spawn(move || consent_callback(&slot, "authcode1", false, None).1);
        state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
            .unwrap();
        let (content_type, body) = clicker.join().unwrap().expect("receiver answered");
        assert!(content_type.starts_with("text/plain"), "{content_type}");
        assert_eq!(body, "consent received — you can close this tab");
    }

    #[test]
    fn consent_page_with_empty_return_url_is_plain_text() {
        for blank in ["", "   "] {
            let (token_url, _) = capturing_endpoint(full_token_response());
            let (state, url_slot, _) = connect_state_returning(&token_url, "", Some(blank));
            let slot = url_slot.clone();
            let clicker =
                std::thread::spawn(move || consent_callback(&slot, "authcode1", false, None).1);
            state
                .connect("testprov", ask(None, None, undeclared()), Some(5.0))
                .unwrap();
            let (content_type, body) = clicker.join().unwrap().expect("receiver answered");
            assert!(content_type.starts_with("text/plain"), "{content_type}");
            assert_eq!(body, "consent received — you can close this tab");
        }
    }

    #[test]
    fn html_escape_covers_attribute_breakouts() {
        assert_eq!(
            html_escape(r#"a"b'c<d>&e"#),
            "a&quot;b&#39;c&lt;d&gt;&amp;e"
        );
    }

    #[test]
    fn connect_full_flow() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, url_slot, calls) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode1", false, None));
        let out = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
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
    fn connect_state_mismatch_tears_down() {
        let (token_url, bodies) = capturing_endpoint(full_token_response());
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode1", true, None));
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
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
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "consent_denied");

        // a provider that omits the refresh token is named loudly (§5)
        let (token_url, _) = capturing_endpoint(json!({"access_token": "tok-a"}));
        let (state, url_slot, _) = connect_state(&token_url, "");
        let slot = url_slot.clone();
        let clicker = std::thread::spawn(move || complete_consent(&slot, "authcode2", false, None));
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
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
            .connect("testprov", ask(None, None, undeclared()), Some(0.2))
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
            s2.connect("testprov", ask(None, None, undeclared()), Some(5.0))
        });
        // second connect while pending: joins — one receiver, one URL
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(0.2))
            .unwrap_err();
        assert_eq!(err.type_, "consent_timeout");
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        complete_consent(&url_slot, "authcode4", false, None);
        let out = waiter.join().unwrap().unwrap();
        assert_eq!(out["ok"], json!(true));
    }

    /// ADR-021 §4: the rows are the truth — a seed neither shadows them
    /// nor stands in for a row that is not there.
    #[test]
    fn a_seed_does_not_shadow_the_store() {
        let (url, bodies) = capturing_endpoint(json!({"access_token": "tok", "expires_in": 3600}));
        let state = state_on(&url, test_store(false));
        state.seed(&mut BTreeMap::from([
            (
                "connector.oauth.testprov.client_id".to_string(),
                "cid-seed".to_string(),
            ),
            (
                "connector.oauth.testprov.drafts.refresh".to_string(),
                "refresh-seed".to_string(),
            ),
        ]));
        state.refresh("testprov", None, None).unwrap();
        assert_eq!(parse_query(&bodies.lock().unwrap()[0])["client_id"], "cid");
        let err = state.refresh("testprov", None, Some("drafts")).unwrap_err();
        assert_eq!(err.type_, "grant_required");
    }

    #[test]
    fn disconnect_fails_loudly_when_the_stored_token_survives() {
        let (revoke_url, _) = capturing_endpoint(json!({}));
        let mut providers = test_provider("http://127.0.0.1:1/token");
        providers.get_mut("testprov").unwrap().revoke_url = revoke_url;
        let state = Arc::new(OauthState::new(providers, Some(test_store(true))));
        let err = state.disconnect("testprov", None, None).unwrap_err();
        assert_eq!(err.type_, "disconnect_failed");
        assert!(err.message.contains("revoke succeeded"));
    }

    #[test]
    fn disconnect_revokes_and_deletes() {
        let (revoke_url, revoke_bodies) = capturing_endpoint(json!({}));
        let (token_url, _) = capturing_endpoint(full_token_response());
        let mut providers = test_provider(&token_url);
        providers.get_mut("testprov").unwrap().revoke_url = revoke_url;
        let state = Arc::new(OauthState::new(providers, None));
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
        let out = state.disconnect("testprov", None, None).unwrap();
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
        let out = state.connect("testprov", ask(account, grant, scopes), Some(5.0));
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
        // this provider's revoke would end every grant of the project: a
        // token that was never stored is left alone (ADR-011 §14.4)
        assert!(revoked.lock().unwrap().is_empty());
        let st = state
            .status("testprov", None, &["read".into(), "drafts".into()])
            .unwrap();
        assert_eq!(st["grants"].as_array().unwrap().len(), 1);
        assert_eq!(st["account"], json!("u@example.com"));
    }

    /// A state that holds the base grant and a `drafts` grant.
    fn two_grants_state(token_url: &str, revoke_url: &str, per_token: bool) -> Arc<OauthState> {
        let mut providers = test_provider(token_url);
        let p = providers.get_mut("testprov").unwrap();
        p.revoke_url = revoke_url.into();
        p.revoke_is_per_token = per_token;
        let state = Arc::new(OauthState::new(providers, None));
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
        state.refresh("testprov", None, Some("drafts")).unwrap();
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
        let err = state.refresh("testprov", None, Some("drafts")).unwrap_err();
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
        let err = state.refresh("testprov", None, Some("drafts")).unwrap_err();
        assert_eq!(err.type_, "grant_required");
        assert!(err.message.contains("drafts"));
    }

    #[test]
    fn disconnect_of_one_grant_keeps_the_rest() {
        let names = ["read".to_string(), "drafts".to_string()];
        let (revoke_url, revoke_bodies) = capturing_endpoint(json!({}));
        let state = two_grants_state("http://127.0.0.1:1/token", &revoke_url, false);
        let out = state.disconnect("testprov", None, Some("drafts")).unwrap();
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
        let out = state.disconnect("testprov", None, Some("drafts")).unwrap();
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
        let out = state.disconnect("testprov", None, None).unwrap();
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
    fn seed_account(state: &Arc<OauthState>, address: &str, refresh: &str) {
        let handle = slot_handle(address);
        state.seed(&mut BTreeMap::from([(
            format!("{handle}.refresh"),
            refresh.to_string(),
        )]));
        state.seed_meta(&format!("{handle}.account"), json!(address));
        state.seed_meta(&format!("{handle}.granted_scopes"), json!(["r1"]));
    }

    fn handle_of_default(state: &Arc<OauthState>) -> String {
        state.account_of("testprov", None).unwrap().handle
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
            let got = state.account_of("testprov", Some(given)).unwrap();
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
        let named = state.account_of("testprov", Some("u@example.com")).unwrap();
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
        state
            .disconnect("testprov", Some("u@example.com"), None)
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
        let state = Arc::new(OauthState::new(
            test_provider("http://127.0.0.1:1/token"),
            None,
        ));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        let err = state.account_of("testprov", None).unwrap_err();
        assert_eq!(err.type_, "account_required");
        assert!(err.message.contains("home@example.com"));
        assert!(err.message.contains("work@example.com"));
        // status still answers, with the list
        let st = state.status("testprov", None, &[]).unwrap();
        assert_eq!(st["connected"], json!(false));
        assert_eq!(st["account"], Value::Null);
        assert_eq!(st["accounts"].as_array().unwrap().len(), 2);
        // the host does not guess which account to end
        let err = state.disconnect("testprov", None, None).unwrap_err();
        assert_eq!(err.type_, "account_required");
        let out = state
            .disconnect("testprov", Some("Home@example.com"), None)
            .unwrap();
        assert_eq!(out["account"], json!("home@example.com"));
        // one account is left: it is the one a request means
        assert_eq!(handle_of_default(&state), slot_handle("work@example.com"));
        let out = state.disconnect("testprov", None, None).unwrap();
        assert_eq!(out["account"], json!("work@example.com"));
        assert_eq!(
            state.status("testprov", None, &[]).unwrap()["accounts"],
            json!([])
        );
    }

    #[test]
    fn disconnect_of_the_default_account_clears_the_default() {
        let state = Arc::new(OauthState::new(
            test_provider("http://127.0.0.1:1/token"),
            None,
        ));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        state.set_default("testprov", "work@example.com").unwrap();
        state
            .disconnect("testprov", Some("work@example.com"), None)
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
        let state = Arc::new(OauthState::new(test_provider(&url), None));
        state.seed(&mut BTreeMap::from([(
            "connector.oauth.testprov.client_id".to_string(),
            "cid".to_string(),
        )]));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        let work = state
            .account_of("testprov", Some("work@example.com"))
            .unwrap();
        state
            .refresh("testprov", Some("work@example.com"), None)
            .unwrap();
        let body = parse_query(&bodies.lock().unwrap()[0]);
        assert_eq!(body["refresh_token"], "refresh-work");
        assert!(state.fresh_token(&work.handle).is_some());
        assert!(state
            .fresh_token(&slot_handle("home@example.com"))
            .is_none());

        let (url, _) = fake_token_endpoint(vec![(400, json!({"error": "invalid_grant"}))]);
        let state = Arc::new(OauthState::new(test_provider(&url), None));
        state.seed(&mut BTreeMap::from([(
            "connector.oauth.testprov.client_id".to_string(),
            "cid".to_string(),
        )]));
        seed_account(&state, "home@example.com", "refresh-home");
        seed_account(&state, "work@example.com", "refresh-work");
        let err = state
            .refresh("testprov", Some("work@example.com"), None)
            .unwrap_err();
        assert_eq!(err.type_, "oauth_reconsent_required");
        assert!(state.secret(&format!("{}.refresh", work.handle)).is_none());
        assert!(state
            .secret(&format!("{}.refresh", slot_handle("home@example.com")))
            .is_some());
        // the miss names the account
        let err = state
            .refresh("testprov", Some("work@example.com"), None)
            .unwrap_err();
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
                .connect("testprov", ask(account, None, undeclared()), Some(0.2))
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
        for sub in ["client_id", "client_secret"] {
            let key = format!("connector.oauth.testprov.{sub}");
            state.store.write(&Change::Value(key, None)).unwrap();
        }
        (state, url_slot, calls)
    }

    /// An account on client `id` that holds the base grant and `drafts`.
    fn seed_two_grants(state: &Arc<OauthState>, address: &str, id: &str) {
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
    fn seed_client(state: &Arc<OauthState>, address: &str, id: &str, secret: &str) {
        let handle = slot_handle(address);
        state.seed_meta(&format!("{handle}.client_id"), json!(id));
        state.seed_meta(&format!("{handle}.client_secret"), json!(secret));
    }

    fn refresh_body(
        state: &Arc<OauthState>,
        address: &str,
        bodies: &Mutex<Vec<String>>,
    ) -> BTreeMap<String, String> {
        state.with_machine(Provider::expire_tokens);
        state.refresh("testprov", Some(address), None).unwrap();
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
                ask_on(("cid-b", "sec-b"), None, None),
                Some(0.05),
            )
            .unwrap_err();
        assert_eq!(err.type_, "consent_timeout");
        // the consent itself ran on B
        let url = consent_url(&url_slot);
        state.shutdown.store(true, Ordering::SeqCst);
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
                ask_on(("cid-b", "sec-b"), None, None),
                Some(5.0),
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
        let state = Arc::new(OauthState::new(test_provider(&url), None));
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
            .connect("testprov", ask(None, None, undeclared()), Some(5.0))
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

    #[test]
    fn the_store_answers_for_the_client_of_an_account() {
        // another device reconnects the account on client B while this
        // runtime runs (ADR-011 §13.4)
        let (url, bodies) = capturing_endpoint(json!({"access_token": "tok", "expires_in": 3600}));
        let store = test_store(false);
        let state = state_on(&url, store.clone());
        let handle = slot_handle("u@example.com");
        let connect = |n: &str| {
            let meta =
                |sub: &str, v: String| Change::Meta(format!("{handle}.{sub}"), Some(json!(v)));
            for change in [
                meta("account", "u@example.com".into()),
                meta("client_id", format!("cid-{n}")),
                meta("client_secret", format!("sec-{n}")),
                Change::Value(
                    format!("{handle}.refresh"),
                    Some(Token::new(format!("refresh-{n}"))),
                ),
            ] {
                store.rows.write(&change).unwrap();
            }
        };
        for n in ["a", "b"] {
            connect(n);
            let body = refresh_body(&state, "u@example.com", &bodies);
            assert_eq!(body["refresh_token"], format!("refresh-{n}"));
            assert_eq!(body["client_id"], format!("cid-{n}"));
            assert_eq!(body["client_secret"], format!("sec-{n}"));
        }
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
                ask_on(("cid-b", "sec-b"), None, Some("drafts")),
                Some(5.0),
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
                ask_on(("cid-a", "sec-a2"), None, Some("drafts")),
                Some(0.05),
            )
        });
        assert_eq!(waiter.join().unwrap().unwrap_err().type_, "consent_timeout");
        state.shutdown.store(true, Ordering::SeqCst);
    }

    #[test]
    fn a_grant_approved_as_an_account_on_another_client_is_not_kept() {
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
                ask_on(("cid-b", "sec-b"), Some("hint@example.com"), Some("drafts")),
                Some(5.0),
            )
            .unwrap_err();
        clicker.join().unwrap();
        assert_eq!(err.type_, "client_changed");
        assert!(err.message.contains("u@example.com"), "{}", err.message);
        // and its revoke would end the accounts that stay (ADR-011 §14.4)
        assert!(revoked.lock().unwrap().is_empty());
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
                ask_on(("cid-b", "sec-b"), None, None),
                Some(5.0),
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
        // a revoke of the old token would reach the project, and the new
        // token with it (ADR-011 §14.4)
        assert!(revoked.lock().unwrap().is_empty());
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
                ask_on(("cid-a", "sec-rotated"), None, None),
                Some(5.0),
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
        let state = Arc::new(OauthState::new(
            test_provider("http://127.0.0.1:1/token"),
            None,
        ));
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
            .disconnect("testprov", Some("home@example.com"), None)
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

    // --- the shell (ADR-011 §14.2) ------------------------------------------

    /// A store that does not answer, or that panics.
    struct DeadStore(bool);
    impl OauthStore for DeadStore {
        fn read(&self, _prefix: &str) -> Result<Rows, String> {
            assert!(!self.0, "a bug in the store");
            Err("connection refused".into())
        }
        fn write(&self, _change: &Change) -> Result<(), String> {
            unreachable!("nothing is written without a read")
        }
    }

    #[test]
    fn every_call_gets_a_typed_reply_when_the_store_does_not_answer() {
        for panics in [false, true] {
            let providers = test_provider("http://127.0.0.1:1/token");
            let state = Arc::new(OauthState::new(
                providers,
                Some(Arc::new(DeadStore(panics))),
            ));
            let errors = [
                state.status("testprov", None, &[]).unwrap_err(),
                state.disconnect("testprov", None, None).unwrap_err(),
                state.set_default("testprov", "u@example.com").unwrap_err(),
                state.access("testprov", None, None).err().unwrap(),
                state
                    .connect("testprov", ask(None, None, undeclared()), Some(1.0))
                    .unwrap_err(),
            ];
            for e in errors {
                assert_eq!(e.type_, "store_unavailable", "{}", e.message);
            }
        }
    }

    #[test]
    fn a_consent_closed_before_it_opens_shows_no_url() {
        let (state, url_slot, _) = connect_state("http://127.0.0.1:1/token", "");
        // the effects of two steps can run in any order
        state.close("testprov", 7);
        state.open("testprov", 7, "cid", &[], None).unwrap();
        assert!(url_slot.lock().unwrap().is_none());
        assert!(state.consents().is_empty());
    }

    #[test]
    fn a_disconnect_stops_the_receiver_of_a_pending_consent() {
        let (state, url_slot, _) = connect_state("http://127.0.0.1:1/token", "");
        let waiting = state.clone();
        let waiter = std::thread::spawn(move || {
            waiting.connect("testprov", ask(None, None, undeclared()), Some(5.0))
        });
        consent_url(&url_slot);
        state.disconnect("testprov", None, None).unwrap();
        let err = waiter.join().unwrap().unwrap_err();
        assert_eq!(err.type_, "consent_denied");
        assert!(state.consents().is_empty());
    }

    #[test]
    fn shutdown_ends_a_wait_for_a_consent() {
        let (state, _, _) = connect_state("http://127.0.0.1:1/token", "");
        state.shutdown.store(true, Ordering::Relaxed);
        let begin = Instant::now();
        let err = state
            .connect("testprov", ask(None, None, undeclared()), Some(60.0))
            .unwrap_err();
        assert_eq!(err.type_, "consent_timeout");
        assert!(begin.elapsed() < Duration::from_secs(5));
    }
}
