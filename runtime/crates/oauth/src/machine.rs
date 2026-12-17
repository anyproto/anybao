//! The state machine of one OAuth provider (ADR-011 §14). `step` takes
//! one event and returns the effects to perform; the shell
//! (`runtime/src/oauth.rs`) performs them and reports each answer as the
//! next event. The machine owns the order of the steps: no effect waits
//! for another one unless this file says so.
//!
//! The store: one operation is in flight at a time. A call that needs
//! the rows is a `Job`; a decision that writes is the last one of its
//! read, and the jobs behind it read again. So a decision never uses
//! rows from before a write of this process.
//!
//! The provider: one exchange is in flight for one grant (§6). Every act
//! that changes a grant moves its generation, and an answer for an
//! earlier generation is late (§14.3 rule 1): nothing is stored, cached
//! or deleted from it.

use crate::rows::{grant_key, provider_handle, token_row, Account, Change, Rows, Write};
use crate::{fail, revoke_plan, Ending, Failure, OauthClient, ProviderDescriptor, Token};
use serde_json::{json, Value};
use std::collections::{BTreeMap, VecDeque};
use std::sync::Arc;

/// Use the cached access token only while it outlives this margin; below
/// it, refresh first (ADR-011 §6).
pub const EXPIRY_MARGIN_S: f64 = 120.0;

/// The fixed lifetime of a consent that waits for the browser (ADR-011
/// §5): it outlives a timed-out `connect` — slow consent is the common
/// case — and ends with its window regardless.
pub const CONSENT_WINDOW_S: f64 = 300.0;

/// The shell numbers the calls; every call gets exactly one `Reply`.
pub type CallId = u64;
/// One request to the provider.
pub type RequestId = u64;
pub type ConsentId = u64;

#[derive(Debug, Clone)]
pub enum Call {
    /// The access token of a grant. `exchange` false: when only the
    /// provider can give one, reply `Answer::Stale` and ask nothing —
    /// the broker records the refresh as an effect of its own.
    Token {
        account: Option<String>,
        grant: Option<String>,
        exchange: bool,
    },
    Connect {
        ask: ConnectAsk,
        /// When the caller stops to wait; the consent goes on.
        deadline: f64,
    },
    /// `only`: one grant that is not the base grant; None: the account.
    Disconnect {
        account: Option<String>,
        only: Option<String>,
    },
    SetDefault {
        account: String,
    },
    /// `grants`: the declared names, the base grant first.
    Status {
        account: Option<String>,
        grants: Vec<String>,
    },
}

/// What one `oauth.connect` asks for.
#[derive(Debug, Clone)]
pub struct ConnectAsk {
    /// The account the caller means: a hint to the provider. The
    /// address in the token response decides where the grant is stored.
    pub account: Option<String>,
    /// None = the base grant.
    pub grant: Option<String>,
    pub scopes: ConsentScopes,
    /// The space client (ADR-011 §13.1): the pair the connector read
    /// from its connectors space. None: the seeded client.
    pub client: Option<OauthClient>,
}

/// The scopes one consent asks for.
#[derive(Debug, Clone)]
pub enum ConsentScopes {
    /// A ref with no declared grants: the guest's list, else the
    /// descriptor's `default_scopes` (ADR-011 §5).
    Undeclared(Option<Vec<String>>),
    /// A declared grant: exactly its scopes, plus the descriptor's
    /// identity scopes (ADR-036 §4).
    Declared(Vec<String>),
}

#[derive(Debug, Clone)]
pub enum Event {
    Call {
        id: CallId,
        call: Call,
    },
    /// The answer of `Effect::Read`. Err: the store did not answer.
    Rows(Result<Rows, String>),
    /// The answer of `Effect::Write`.
    Wrote(Wrote),
    /// The answer of `Effect::Exchange`.
    Token {
        id: RequestId,
        answer: TokenAnswer,
    },
    /// The answer of `Effect::Revoke`.
    Revoked {
        id: RequestId,
        ok: bool,
    },
    /// The browser came back, or the receiver could not start.
    Redirect {
        consent: ConsentId,
        redirect: Redirect,
    },
    /// The time moved.
    Tick,
    /// The process ends: nobody waits for a consent any more.
    Shutdown,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Wrote {
    Done,
    /// The guard did not hold: nothing is written.
    Refused,
    /// The guard could not be read: nothing is written.
    Unreadable(String),
    /// A row was not written; the rows before it are.
    Failed(String),
}

#[derive(Debug, Clone)]
pub enum TokenAnswer {
    Granted(Granted),
    /// The provider refused, with its error code and nothing else of the
    /// body (ADR-011 §9).
    Refused {
        status: u16,
        code: String,
    },
    Failed(String),
}

#[derive(Debug, Clone)]
pub struct Granted {
    pub access: Token,
    pub expires_in: f64,
    pub scope: String,
    pub refresh: Option<Token>,
    /// The address in the id_token.
    pub address: Option<String>,
}

#[derive(Debug, Clone)]
pub enum Redirect {
    Code(Token),
    Denied(String),
    WrongState,
    NoCode,
    /// The receiver could not start.
    NotOpened(String),
}

#[derive(Debug, Clone)]
pub enum Effect {
    /// Read every row of the provider.
    Read,
    Write(Write),
    Exchange {
        id: RequestId,
        client: OauthClient,
        with: Exchange,
    },
    Revoke {
        id: RequestId,
        token: Token,
    },
    /// Start the receiver and show the consent URL to the user.
    Open {
        consent: ConsentId,
        client_id: String,
        scopes: Vec<String>,
        login_hint: Option<String>,
    },
    /// The consent is over before a code came: stop the receiver.
    Close {
        consent: ConsentId,
    },
    Reply {
        call: CallId,
        result: Result<Answer, Failure>,
    },
}

#[derive(Debug, Clone)]
pub enum Exchange {
    Refresh(Token),
    Code { consent: ConsentId, code: Token },
}

#[derive(Debug, Clone)]
pub enum Answer {
    /// The output of the effect: no token material.
    Out(Value),
    Access {
        token: Token,
        account: Account,
        /// The output of the `oauth.refresh` effect.
        out: Value,
    },
    /// The grant holds a refresh token and no fresh access token.
    Stale { account: Account },
}

struct Cached {
    access: Token,
    expires_at: f64,
    scope: String,
}

/// A call that waits for an access token.
#[derive(Debug, Clone)]
struct TokenCall {
    call: CallId,
    account: Option<String>,
    grant: Option<String>,
    exchange: bool,
}

/// The exchange in flight for one grant, until its answer is stored.
struct Flight {
    id: RequestId,
    /// The generation of the grant when the request was sent.
    generation: u64,
    account: Account,
    grant: Option<String>,
    /// What the row held when the request was sent.
    row: Token,
    waiters: Vec<TokenCall>,
    /// A good answer whose rotated refresh token is not stored yet.
    granted: Option<Granted>,
}

/// A rotated refresh token that the store did not take: it is used
/// while the row still holds the token it replaced.
struct Unsaved {
    row: Token,
    token: Token,
}

struct ConsentWaiter {
    call: CallId,
    deadline: f64,
    hint: Option<String>,
}

enum Phase {
    /// The browser is with the user, until then.
    Waiting {
        until: f64,
    },
    /// A code is in, and it waits: a revoke that reaches the whole
    /// project is in flight and would end the new token.
    Held(Token),
    Exchanging(RequestId),
    /// The token is in and waits for its rows.
    Storing(Granted),
    /// Cancelled during the exchange: its token is never stored.
    Cancelled(Option<RequestId>),
}

struct Consent {
    id: ConsentId,
    hint: Option<String>,
    grant: Option<String>,
    /// The client of this consent (ADR-011 §13.2): written to no row
    /// before the exchange succeeds.
    client: OauthClient,
    /// The client is not the seeded one: it goes to the slot of the
    /// account (§13.3).
    store_client: bool,
    phase: Phase,
    waiters: Vec<ConsentWaiter>,
    /// The accounts the user disconnected while this consent was
    /// pending: it is not stored for any of them (§14.6).
    disconnected: Vec<Account>,
}

/// A decision that waits for its turn at the store.
enum Job {
    Token(TokenCall),
    Connect {
        call: CallId,
        ask: ConnectAsk,
        deadline: f64,
    },
    Disconnect {
        call: CallId,
        account: Option<String>,
        only: Option<String>,
    },
    SetDefault {
        call: CallId,
        account: String,
    },
    Status {
        call: CallId,
        account: Option<String>,
        grants: Vec<String>,
    },
    StoreConsent(ConsentId),
    /// The two writes after a refresh. They carry a guard and need no
    /// rows. By grant key.
    StoreRotated(String),
    DropDead(String),
}

impl Job {
    fn needs_rows(&self) -> bool {
        !matches!(self, Job::StoreRotated(_) | Job::DropDead(_))
    }
}

/// What a write was for.
enum After {
    Rotated(String),
    Dropped(String),
    Default {
        call: CallId,
        out: Value,
    },
    Consent {
        id: ConsentId,
        key: String,
        granted: Granted,
        out: Value,
        replaced: Vec<Token>,
    },
    Disconnect(Disconnect),
}

struct Disconnect {
    call: CallId,
    out: Value,
    revoke: Vec<Token>,
}

enum Store {
    Idle,
    /// A read is in flight for the first `jobs` jobs.
    Reading {
        jobs: usize,
    },
    Writing {
        write: Write,
        after: Box<After>,
    },
}

/// A disconnect whose revokes are in flight.
struct Revoking {
    left: usize,
    all_ok: bool,
    out: Value,
    /// The rows that could not be deleted.
    failed: Option<String>,
}

/// A rule of ADR-011 §14.3 that a test switches off: the property test
/// must find each one (ADR-038 §3.3).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(not(test), allow(dead_code))]
pub(crate) enum Fault {
    LateAnswerCounts,
    NoGuard,
    UnreadableIsEmpty,
    FailedWriteIsOk,
    DefaultIgnoresTokens,
    RevokeAlways,
    CancelOnlyBeforeCode,
    ExchangeDuringRevoke,
}

pub struct Provider {
    name: String,
    desc: ProviderDescriptor,
    now: f64,
    ids: u64,
    /// The rows of the last read, with the writes since.
    rows: Arc<Rows>,
    tokens: BTreeMap<String, Cached>,
    generations: BTreeMap<String, u64>,
    flights: BTreeMap<String, Flight>,
    unsaved: BTreeMap<String, Unsaved>,
    consents: Vec<Consent>,
    store: Store,
    jobs: VecDeque<Job>,
    /// The revokes in flight, with the disconnect that waits for each.
    revokes: BTreeMap<RequestId, Option<CallId>>,
    revoking: BTreeMap<CallId, Revoking>,
    out: Vec<Effect>,
    #[cfg(test)]
    pub(crate) fault: Option<Fault>,
}

fn clean(account: Option<String>) -> Option<String> {
    account
        .map(|a| a.trim().to_lowercase())
        .filter(|a| !a.is_empty())
}

fn addresses(accounts: &[Account]) -> String {
    let named: Vec<&str> = accounts
        .iter()
        .map(|a| a.address.as_deref().unwrap_or("(no address)"))
        .collect();
    named.join(", ")
}

impl Provider {
    pub fn new(name: &str, desc: ProviderDescriptor) -> Self {
        Provider {
            name: name.to_string(),
            desc,
            now: 0.0,
            ids: 0,
            rows: Arc::default(),
            tokens: BTreeMap::new(),
            generations: BTreeMap::new(),
            flights: BTreeMap::new(),
            unsaved: BTreeMap::new(),
            consents: Vec::new(),
            store: Store::Idle,
            jobs: VecDeque::new(),
            revokes: BTreeMap::new(),
            revoking: BTreeMap::new(),
            out: Vec::new(),
            #[cfg(test)]
            fault: None,
        }
    }

    fn has(&self, _fault: Fault) -> bool {
        #[cfg(test)]
        return self.fault == Some(_fault);
        #[cfg(not(test))]
        false
    }

    /// The only way the machine moves. `now`: seconds, any fixed epoch.
    pub fn step(&mut self, now: f64, event: Event) -> Vec<Effect> {
        self.now = now;
        match event {
            Event::Call { id, call } => self.on_call(id, call),
            Event::Rows(answer) => self.on_rows(answer),
            Event::Wrote(wrote) => self.on_wrote(wrote),
            Event::Token { id, answer } => self.on_token(id, answer),
            Event::Revoked { id, ok } => self.on_revoked(id, ok),
            Event::Redirect { consent, redirect } => self.on_redirect(consent, redirect),
            Event::Tick => self.on_tick(),
            Event::Shutdown => self.on_shutdown(),
        }
        self.pump();
        std::mem::take(&mut self.out)
    }

    /// For tests of the shell: the access token of a grant key.
    pub fn cached_token(&self, key: &str) -> Option<&Token> {
        self.tokens.get(key).map(|c| &c.access)
    }

    /// For tests of the shell, which has no clock to move: every access
    /// token is past its life.
    pub fn expire_tokens(&mut self) {
        self.tokens.clear();
    }

    // --- calls ------------------------------------------------------------

    fn on_call(&mut self, id: CallId, call: Call) {
        match call {
            Call::Token {
                account,
                grant,
                exchange,
            } => {
                let t = TokenCall {
                    call: id,
                    account: clean(account),
                    grant,
                    exchange,
                };
                // a cached token reads nothing
                if !self.reply_cached(&t) {
                    self.jobs.push_back(Job::Token(t));
                }
            }
            Call::Connect { ask, deadline } => self.jobs.push_back(Job::Connect {
                call: id,
                ask,
                deadline,
            }),
            Call::Disconnect { account, only } => self.jobs.push_back(Job::Disconnect {
                call: id,
                account: clean(account),
                only,
            }),
            Call::SetDefault { account } => {
                self.jobs.push_back(Job::SetDefault { call: id, account })
            }
            Call::Status { account, grants } => self.jobs.push_back(Job::Status {
                call: id,
                account: clean(account),
                grants,
            }),
        }
    }

    fn reply(&mut self, call: CallId, result: Result<Answer, Failure>) {
        self.out.push(Effect::Reply { call, result });
    }

    fn request_id(&mut self) -> RequestId {
        self.ids += 1;
        self.ids
    }

    fn who(&self, account: &Account) -> String {
        match &account.address {
            Some(a) => format!("{} account {a}", self.name),
            None => self.name.clone(),
        }
    }

    /// The typed miss of a grant with no token (ADR-036 §2).
    fn no_token(&self, account: &Account, grant: Option<&str>) -> Failure {
        let who = self.who(account);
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

    fn account_required(&self, accounts: &[Account], why: &str) -> Failure {
        fail(
            "account_required",
            format!(
                "{} has more than one connected account{why} — pass `account`: {}",
                self.name,
                addresses(accounts)
            ),
        )
    }

    fn unavailable(&self, e: &str) -> Failure {
        fail(
            "store_unavailable",
            format!(
                "the credential store did not answer for {} ({e}) — nothing changed, try again",
                self.name
            ),
        )
    }

    /// The typed refusal of ADR-011 §13.5: a grant that is not the base
    /// grant never changes the client of its account.
    fn client_changed(&self, account: &Account, grant: &str) -> Failure {
        let who = account.address.as_deref().unwrap_or("this account");
        fail(
            "client_changed",
            format!(
                "{} account {who} is connected through an earlier OAuth client — \
                 reconnect it first (the provider's connect with account={who:?} and no \
                 grant), then run connect with grant={grant:?} again",
                self.name
            ),
        )
    }

    // --- the store: one operation at a time ---------------------------------

    /// Start the next store operation when none is in flight.
    fn pump(&mut self) {
        while matches!(self.store, Store::Idle) {
            match self.jobs.front() {
                None => return,
                Some(job) if job.needs_rows() => {
                    self.store = Store::Reading {
                        jobs: self.jobs.len(),
                    };
                    self.out.push(Effect::Read);
                }
                Some(_) => {
                    let job = self.jobs.pop_front().expect("a front job");
                    self.decide(job);
                }
            }
        }
    }

    fn on_rows(&mut self, answer: Result<Rows, String>) {
        let Store::Reading { jobs } = self.store else {
            return;
        };
        self.store = Store::Idle;
        let answer = match answer {
            Err(_) if self.has(Fault::UnreadableIsEmpty) => Ok(Rows::default()),
            other => other,
        };
        let failed = match answer {
            Ok(rows) => {
                // a grant that another device ended: its access token
                // goes, and so does a rotated token with no row left
                self.tokens.retain(|key, _| rows.token(key).is_some());
                self.unsaved
                    .retain(|key, u| rows.token(key) == Some(&u.row));
                self.rows = Arc::new(rows);
                None
            }
            Err(e) => Some(e),
        };
        for _ in 0..jobs {
            let Some(job) = self.jobs.pop_front() else {
                break;
            };
            match &failed {
                Some(e) if job.needs_rows() => self.unreadable(job, e),
                _ => self.decide(job),
            }
            // the rows are from before this write: the jobs behind it
            // read again
            if !matches!(self.store, Store::Idle) {
                break;
            }
        }
    }

    /// The store did not answer: the call fails typed, and nothing is
    /// deleted or revoked (§14.3 rule 3).
    fn unreadable(&mut self, job: Job, e: &str) {
        let failure = self.unavailable(e);
        match job {
            Job::Token(t) => {
                // a reconnect may have left one while this call waited
                if !self.reply_cached(&t) {
                    self.reply(t.call, Err(failure));
                }
            }
            Job::Connect { call, .. }
            | Job::Disconnect { call, .. }
            | Job::SetDefault { call, .. }
            | Job::Status { call, .. } => self.reply(call, Err(failure)),
            Job::StoreConsent(id) => self.end_consent(id, failure),
            Job::StoreRotated(_) | Job::DropDead(_) => unreachable!("these need no rows"),
        }
    }

    fn write(&mut self, guard: Option<(String, Token)>, changes: Vec<Change>, after: After) {
        let guard = guard.filter(|_| !self.has(Fault::NoGuard));
        let write = Write { guard, changes };
        self.out.push(Effect::Write(write.clone()));
        let after = Box::new(after);
        self.store = Store::Writing { write, after };
    }

    fn decide(&mut self, job: Job) {
        let rows = self.rows.clone();
        match job {
            Job::Token(t) => self.decide_token(&rows, t),
            Job::Connect {
                call,
                ask,
                deadline,
            } => {
                if let Err(e) = self.decide_connect(&rows, call, ask, deadline) {
                    self.reply(call, Err(e));
                }
            }
            Job::Disconnect {
                call,
                account,
                only,
            } => self.decide_disconnect(&rows, call, account, only),
            Job::SetDefault { call, account } => self.decide_default(&rows, call, &account),
            Job::Status {
                call,
                account,
                grants,
            } => {
                let out = self.status(&rows, account.as_deref(), &grants);
                self.reply(call, Ok(Answer::Out(out)));
            }
            Job::StoreConsent(id) => self.decide_consent(&rows, id),
            Job::StoreRotated(key) => self.decide_rotated(key),
            Job::DropDead(key) => self.decide_dead(key),
        }
    }

    fn on_wrote(&mut self, wrote: Wrote) {
        let Store::Writing { write, after } = std::mem::replace(&mut self.store, Store::Idle)
        else {
            return;
        };
        if wrote == Wrote::Done {
            let rows = Arc::make_mut(&mut self.rows);
            write.changes.iter().for_each(|c| rows.apply(c));
        }
        let error = match &wrote {
            Wrote::Done => None,
            Wrote::Refused => Some("the row changed".to_string()),
            Wrote::Unreadable(e) | Wrote::Failed(e) => Some(e.clone()),
        };
        match *after {
            After::Rotated(key) => self.rotated(key, wrote),
            After::Dropped(key) => self.dropped(key, wrote),
            After::Default { call, out } => {
                let result = match error {
                    None => Ok(Answer::Out(out)),
                    Some(e) => Err(self.unavailable(&e)),
                };
                self.reply(call, result);
            }
            After::Consent {
                id,
                key,
                granted,
                out,
                replaced,
            } => {
                let error = error.filter(|_| !self.has(Fault::FailedWriteIsOk));
                self.stored(id, key, granted, out, replaced, error)
            }
            After::Disconnect(d) => self.disconnected(d, error),
        }
    }

    // --- access tokens ------------------------------------------------------

    fn generation(&self, key: &str) -> u64 {
        self.generations.get(key).copied().unwrap_or(0)
    }

    /// The grant changed: its access token goes, its request in flight
    /// is late, and whoever waits for that request looks at the grant
    /// again (§14.3 rule 1).
    fn change_grant(&mut self, key: &str) {
        if self.has(Fault::LateAnswerCounts) {
            return;
        }
        *self.generations.entry(key.to_string()).or_default() += 1;
        self.tokens.remove(key);
        self.unsaved.remove(key);
        if let Some(f) = self.flights.get_mut(key) {
            let waiters = std::mem::take(&mut f.waiters);
            self.jobs.extend(waiters.into_iter().map(Job::Token));
        }
    }

    fn resolve(&self, rows: &Rows, account: Option<&str>) -> Result<Account, Vec<Account>> {
        if self.has(Fault::DefaultIgnoresTokens) && account.is_none() {
            let known = rows.accounts(&self.name);
            let default = rows.meta_str(&format!("{}.default", provider_handle(&self.name)));
            if let Some(a) = default.and_then(|d| known.iter().find(|a| a.is_named(d))) {
                return Ok(a.clone());
            }
        }
        rows.resolve(&self.name, account)
    }

    /// Reply with the cached access token, if one is fresh.
    fn reply_cached(&mut self, t: &TokenCall) -> bool {
        let Ok(account) = self.resolve(&self.rows, t.account.as_deref()) else {
            return false;
        };
        let key = grant_key(&account.handle, t.grant.as_deref());
        let Some(c) = self
            .tokens
            .get(&key)
            .filter(|c| c.expires_at - self.now > EXPIRY_MARGIN_S)
        else {
            return false;
        };
        let answer = Answer::Access {
            token: c.access.clone(),
            account,
            out: json!({"ok": true, "expiresAt": c.expires_at, "scope": c.scope,
                        "rotated": false}),
        };
        self.reply(t.call, Ok(answer));
        true
    }

    fn decide_token(&mut self, rows: &Rows, t: TokenCall) {
        if self.reply_cached(&t) {
            return;
        }
        let account = match self.resolve(rows, t.account.as_deref()) {
            Ok(a) => a,
            Err(many) => {
                let e = self.account_required(&many, " and no default");
                return self.reply(t.call, Err(e));
            }
        };
        let key = grant_key(&account.handle, t.grant.as_deref());
        let Some(row) = rows.token(&key).cloned() else {
            let e = self.no_token(&account, t.grant.as_deref());
            return self.reply(t.call, Err(e));
        };
        // one exchange for one grant, a late one included
        if let Some(f) = self.flights.get_mut(&key) {
            return f.waiters.push(t);
        }
        if !t.exchange {
            return self.reply(t.call, Ok(Answer::Stale { account }));
        }
        // the client that minted this token: the one of its account
        // (ADR-011 §13.4). A Desktop-client secret is a public-client
        // secret (§3): sent when present, proves nothing, never required.
        let Some(client) = rows.client_of(&self.name, &account) else {
            let e = fail(
                "not_configured",
                format!(
                    "no OAuth client for {} — the connector must pass client_id to connect()",
                    self.name
                ),
            );
            return self.reply(t.call, Err(e));
        };
        if self.desc.client_auth != "post_body" {
            let e = fail(
                "token_exchange_failed",
                format!("unsupported client_auth {:?}", self.desc.client_auth),
            );
            return self.reply(t.call, Err(e));
        }
        let token = self.newest(&key, &row);
        let id = self.request_id();
        self.out.push(Effect::Exchange {
            id,
            client,
            with: Exchange::Refresh(token),
        });
        let flight = Flight {
            id,
            generation: self.generation(&key),
            account,
            grant: t.grant.clone(),
            row,
            waiters: vec![t],
            granted: None,
        };
        self.flights.insert(key, flight);
    }

    /// The token of a grant whose row holds `row`: a rotated one that
    /// the store did not take, else the row's.
    fn newest(&self, key: &str, row: &Token) -> Token {
        match self.unsaved.get(key) {
            Some(u) if u.row == *row => u.token.clone(),
            _ => row.clone(),
        }
    }

    fn on_token(&mut self, id: RequestId, answer: TokenAnswer) {
        let of_flight = self.flights.iter().find(|(_, f)| f.id == id);
        if let Some(key) = of_flight.map(|(key, _)| key.clone()) {
            return self.on_refreshed(key, answer);
        }
        self.on_exchanged(id, answer);
    }

    fn is_late(&self, key: &str, f: &Flight) -> bool {
        f.generation != self.generation(key)
    }

    /// The request of this grant is over and its answer does not count:
    /// whoever waits looks at the grant again.
    fn land_late(&mut self, key: &str, refresh: Option<Token>) {
        if let Some(f) = self.flights.remove(key) {
            self.jobs.extend(f.waiters.into_iter().map(Job::Token));
        }
        self.never_stored(refresh);
    }

    fn fail_flight(&mut self, key: &str, e: Failure) {
        if let Some(f) = self.flights.remove(key) {
            for w in f.waiters {
                self.reply(w.call, Err(e.clone()));
            }
        }
    }

    fn on_refreshed(&mut self, key: String, answer: TokenAnswer) {
        let late = self.is_late(&key, &self.flights[&key]);
        match answer {
            TokenAnswer::Granted(g) if late => self.land_late(&key, g.refresh),
            _ if late => self.land_late(&key, None),
            TokenAnswer::Granted(g) => {
                let row = self.flights[&key].row.clone();
                let rotated = g.refresh.clone().filter(|t| *t != row);
                if let Some(token) = rotated {
                    let row = row.clone();
                    self.unsaved.insert(key.clone(), Unsaved { row, token });
                }
                if !self.unsaved.contains_key(&key) {
                    return self.land(&key, g);
                }
                // rotation-safe order (ADR-011 §6): the old token is
                // dead the moment the provider answered — store the new
                // one BEFORE the access token is used
                self.flights.get_mut(&key).expect("the flight").granted = Some(g);
                self.jobs.push_back(Job::StoreRotated(key));
            }
            TokenAnswer::Refused { code, .. } if code == "invalid_grant" => {
                self.jobs.push_back(Job::DropDead(key));
            }
            TokenAnswer::Refused { status, code } => self.fail_flight(
                &key,
                fail(
                    "token_exchange_failed",
                    format!("token endpoint returned {status} ({code})"),
                ),
            ),
            TokenAnswer::Failed(e) => self.fail_flight(&key, fail("token_exchange_failed", e)),
        }
    }

    /// A good answer that counts: cache the access token and reply.
    fn land(&mut self, key: &str, g: Granted) {
        let Some(f) = self.flights.remove(key) else {
            return;
        };
        let expires_at = self.now + g.expires_in;
        let out = json!({"ok": true, "expiresAt": expires_at, "scope": g.scope,
                         "rotated": g.refresh.is_some()});
        for w in f.waiters {
            let answer = Answer::Access {
                token: g.access.clone(),
                account: f.account.clone(),
                out: out.clone(),
            };
            self.reply(w.call, Ok(answer));
        }
        self.cache(key, g);
    }

    fn cache(&mut self, key: &str, g: Granted) {
        let cached = Cached {
            access: g.access,
            expires_at: self.now + g.expires_in,
            scope: g.scope,
        };
        self.tokens.insert(key.to_string(), cached);
    }

    fn decide_rotated(&mut self, key: String) {
        let f = &self.flights[&key];
        if self.is_late(&key, f) {
            let refresh = f.granted.as_ref().and_then(|g| g.refresh.clone());
            return self.land_late(&key, refresh);
        }
        let guard = (token_row(&key), f.row.clone());
        let token = self.newest(&key, &f.row);
        let change = Change::Value(token_row(&key), Some(token));
        self.write(Some(guard), vec![change], After::Rotated(key));
    }

    fn rotated(&mut self, key: String, wrote: Wrote) {
        let granted = self.flights.get_mut(&key).and_then(|f| f.granted.take());
        let Some(granted) = granted else { return };
        match wrote {
            Wrote::Done => {
                self.unsaved.remove(&key);
            }
            // another device changed the grant: this answer is late
            Wrote::Refused => {
                self.unsaved.remove(&key);
                return self.land_late(&key, granted.refresh);
            }
            // the next refresh uses the rotated token and stores it again
            Wrote::Unreadable(_) | Wrote::Failed(_) => {}
        }
        self.land(&key, granted);
    }

    /// `invalid_grant` is a lifecycle event (ADR-011 §6): revoked,
    /// expired, the 7-day Testing cap, ~6 months idle. Delete the token,
    /// only while the row still holds it. Only this grant dies (ADR-036
    /// §4).
    fn decide_dead(&mut self, key: String) {
        let f = &self.flights[&key];
        if self.is_late(&key, f) {
            return self.land_late(&key, None);
        }
        let guard = (token_row(&key), f.row.clone());
        let change = Change::Value(token_row(&key), None);
        self.write(Some(guard), vec![change], After::Dropped(key));
    }

    fn dropped(&mut self, key: String, wrote: Wrote) {
        match wrote {
            Wrote::Refused => {
                self.unsaved.remove(&key);
                self.land_late(&key, None)
            }
            Wrote::Unreadable(e) => {
                let e = self.unavailable(&e);
                self.fail_flight(&key, e)
            }
            // not deleted: the row keeps a dead token, and the next
            // refresh ends here again
            Wrote::Done | Wrote::Failed(_) => {
                let grant = self.flights.get(&key).and_then(|f| f.grant.as_deref());
                let which = grant
                    .map(|g| format!(" with grant={g:?}"))
                    .unwrap_or_default();
                let e = fail(
                    "oauth_reconsent_required",
                    format!(
                        "{} refresh token is no longer valid (invalid_grant) — \
                         re-run the provider's connect{which}",
                        self.name
                    ),
                );
                self.fail_flight(&key, e);
                self.change_grant(&key);
            }
        }
    }

    // --- revokes ------------------------------------------------------------

    fn revoke(&mut self, token: Token, call: Option<CallId>) {
        let id = self.request_id();
        self.revokes.insert(id, call);
        self.out.push(Effect::Revoke { id, token });
    }

    /// The tokens to revoke, by the one rule of §14.4.
    fn plan(&self, why: Ending, tokens: &[Token]) -> Vec<Token> {
        if self.has(Fault::RevokeAlways) {
            return tokens.iter().take(1).cloned().collect();
        }
        revoke_plan(&self.desc, why, tokens)
    }

    /// A token that no row holds: end it when that ends nothing else.
    fn never_stored(&mut self, token: Option<Token>) {
        let tokens: Vec<Token> = token.into_iter().collect();
        for t in self.plan(Ending::NeverStored, &tokens) {
            self.revoke(t, None);
        }
    }

    /// A revoke in flight that would end a token the provider mints now.
    fn revoke_blocks_exchange(&self) -> bool {
        !self.desc.revoke_is_per_token
            && !self.revokes.is_empty()
            && !self.has(Fault::ExchangeDuringRevoke)
    }

    fn on_revoked(&mut self, id: RequestId, ok: bool) {
        let Some(call) = self.revokes.remove(&id) else {
            return;
        };
        if let Some(call) = call {
            if let Some(r) = self.revoking.get_mut(&call) {
                r.left -= 1;
                r.all_ok &= ok;
                if r.left == 0 {
                    let r = self.revoking.remove(&call).expect("the disconnect");
                    self.reply_disconnect(call, r.out, r.all_ok, r.failed);
                }
            }
        }
        if !self.revoke_blocks_exchange() {
            let held: Vec<(ConsentId, Token)> = self
                .consents
                .iter()
                .filter_map(|c| match &c.phase {
                    Phase::Held(code) => Some((c.id, code.clone())),
                    _ => None,
                })
                .collect();
            for (consent, code) in held {
                self.exchange_code(consent, code);
            }
        }
    }

    // --- disconnect ---------------------------------------------------------

    fn decide_disconnect(
        &mut self,
        rows: &Rows,
        call: CallId,
        account: Option<String>,
        only: Option<String>,
    ) {
        let target = match &account {
            Some(a) => rows.account_of(&self.name, a),
            None => match rows.only_account(&self.name) {
                Ok(a) => a,
                Err(many) => {
                    let e = self.account_required(&many, "");
                    return self.reply(call, Err(e));
                }
            },
        };
        self.cancel_consents(&target, account.is_some(), only.as_deref());

        let base = &target.handle;
        let grants: Vec<(String, Token)> = rows
            .grants_of(base)
            .into_iter()
            .filter(|(g, _)| only.is_none() || *g == only)
            .map(|(g, t)| (grant_key(base, g.as_deref()), t))
            .collect();
        let tokens: Vec<Token> = grants.iter().map(|(k, t)| self.newest(k, t)).collect();
        let why = match only {
            Some(_) => Ending::Grant,
            None => Ending::Account,
        };
        let revoke = self.plan(why, &tokens);

        // the token rows first and the account row last: each step in
        // between is a known account that is not connected, and a second
        // disconnect finds it (§14.3)
        let mut changes: Vec<Change> = grants
            .iter()
            .map(|(key, _)| Change::Value(token_row(key), None))
            .collect();
        let default = format!("{}.default", provider_handle(&self.name));
        let names_target = rows.meta_str(&default).is_some_and(|d| target.is_named(d));
        let mut meta: Vec<String> = match &only {
            Some(g) => vec![format!("{}.granted_scopes", grant_key(base, Some(g)))],
            None => {
                let prefix = format!("{base}.");
                let scopes = |k: &&String| k.starts_with(&prefix) && k.ends_with(".granted_scopes");
                let mut all: Vec<String> = rows.meta.keys().filter(scopes).cloned().collect();
                all.extend(["client_id", "client_secret"].map(|s| format!("{base}.{s}")));
                all.extend(names_target.then_some(default));
                all.push(format!("{base}.account"));
                all
            }
        };
        meta.retain(|k| rows.meta.contains_key(k));
        changes.extend(meta.into_iter().map(|k| Change::Meta(k, None)));

        for key in self.keys_of(base, only.as_deref(), &grants) {
            self.change_grant(&key);
        }
        let mut out = json!({"ok": true, "provider": self.name, "account": target.address});
        if let Some(g) = &only {
            out["grant"] = json!(g);
        }
        let d = Disconnect { call, out, revoke };
        if changes.is_empty() {
            self.disconnected(d, None);
        } else {
            self.write(None, changes, After::Disconnect(d));
        }
    }

    /// The grants a disconnect ends: those with a row, and those this
    /// process has a token or a request for.
    fn keys_of(&self, base: &str, only: Option<&str>, grants: &[(String, Token)]) -> Vec<String> {
        if let Some(g) = only {
            return vec![grant_key(base, Some(g))];
        }
        let prefix = format!("{base}.");
        let mut keys: Vec<String> = grants
            .iter()
            .map(|(k, _)| k)
            .chain(self.tokens.keys())
            .chain(self.flights.keys())
            .filter(|k| *k == base || k.starts_with(&prefix))
            .cloned()
            .collect();
        keys.sort();
        keys.dedup();
        keys
    }

    /// The rows are deleted, or not: now the revoke (§14.3: no delete
    /// happens after a wait for the provider). It is sent also after a
    /// failed delete — it is the part that ends the access.
    fn disconnected(&mut self, d: Disconnect, failed: Option<String>) {
        if d.revoke.is_empty() {
            return self.reply_disconnect(d.call, d.out, false, failed);
        }
        let revoking = Revoking {
            left: d.revoke.len(),
            all_ok: true,
            out: d.out,
            failed,
        };
        self.revoking.insert(d.call, revoking);
        for token in d.revoke {
            self.revoke(token, Some(d.call));
        }
    }

    fn reply_disconnect(
        &mut self,
        call: CallId,
        mut out: Value,
        revoked: bool,
        failed: Option<String>,
    ) {
        let result = match failed {
            None => {
                out["revoked"] = json!(revoked);
                Ok(Answer::Out(out))
            }
            Some(e) => Err(fail(
                "disconnect_failed",
                format!(
                    "{}: provider revoke {} but the stored rows could not all be \
                     deleted ({e}) — retry disconnect",
                    self.name,
                    if revoked {
                        "succeeded"
                    } else {
                        "was not confirmed"
                    }
                ),
            )),
        };
        self.reply(call, result);
    }

    // --- set_default, status ------------------------------------------------

    fn decide_default(&mut self, rows: &Rows, call: CallId, account: &str) {
        let account = clean(Some(account.to_string()));
        let target = match (&account, rows.resolve(&self.name, account.as_deref())) {
            (Some(_), Ok(a)) if rows.is_connected(&a) => a,
            (_, resolved) => {
                let target = resolved.unwrap_or(Account {
                    handle: provider_handle(&self.name),
                    address: None,
                });
                let e = self.no_token(&target, None);
                return self.reply(call, Err(e));
            }
        };
        let key = format!("{}.default", provider_handle(&self.name));
        let out = json!({"ok": true, "provider": self.name, "account": target.address});
        self.write(
            None,
            vec![Change::Meta(key, Some(json!(target.address)))],
            After::Default { call, out },
        );
    }

    /// The grants of `account` that hold a token, as `{name, scopes}`.
    fn held_grants(&self, rows: &Rows, account: &Account, grants: &[String]) -> Vec<Value> {
        grants
            .iter()
            .enumerate()
            .map(|(i, name)| (name, grant_key(&account.handle, (i > 0).then_some(name))))
            .filter(|(_, key)| rows.token(key).is_some())
            .map(|(name, key)| {
                json!({"name": name, "scopes": rows.meta.get(&format!("{key}.granted_scopes"))})
            })
            .collect()
    }

    /// `oauth.status` (ADR-011 §5, §11.4): the account the request
    /// means, and `accounts`, every connected account with its grants.
    fn status(&self, rows: &Rows, account: Option<&str>, grants: &[String]) -> Value {
        let known = rows.accounts(&self.name);
        let default = rows.resolve(&self.name, None).ok();
        let scopes = |a: &Account| json!(rows.meta.get(&format!("{}.granted_scopes", a.handle)));
        let accounts: Vec<Value> = known
            .iter()
            .filter(|a| rows.is_connected(a))
            .map(|a| {
                json!({"account": a.address, "scopes": scopes(a),
                       "default": default.as_ref().is_some_and(|d| d.handle == a.handle),
                       "grants": self.held_grants(rows, a, grants),
                       // the client id is public: every consent URL
                       // carries it (ADR-011 §13.6)
                       "client": rows.client_of(&self.name, a).map(|c| c.id)})
            })
            .collect();
        let mut out = json!({"connected": false, "pending": self.live_consent().is_some(),
                             "scopes": null, "account": null, "expiresAt": null,
                             "grants": [], "accounts": accounts});
        // no account resolves (several, no default): `connected: false`
        if let Ok(a) = rows.resolve(&self.name, account) {
            // the stored spelling of the address, when the account is known
            let stored = known.iter().find(|k| k.handle == a.handle);
            let address = stored.and_then(|k| k.address.clone()).or(a.address.clone());
            out["account"] = json!(address);
            out["connected"] = json!(rows.is_connected(&a));
            out["scopes"] = scopes(&a);
            out["grants"] = json!(self.held_grants(rows, &a, grants));
            out["expiresAt"] = json!(self.tokens.get(&a.handle).map(|t| t.expires_at));
        }
        out
    }

    // --- the consent (§14.6) ------------------------------------------------

    /// The one pending consent of the provider (§11.4). A cancelled one
    /// whose exchange is still in flight does not count.
    fn live_consent(&self) -> Option<&Consent> {
        self.consents
            .iter()
            .find(|c| !matches!(c.phase, Phase::Cancelled(_)))
    }

    fn consent_mut(&mut self, id: ConsentId) -> Option<&mut Consent> {
        self.consents.iter_mut().find(|c| c.id == id)
    }

    fn take_consent(&mut self, id: ConsentId) -> Option<Consent> {
        let at = self.consents.iter().position(|c| c.id == id)?;
        Some(self.consents.remove(at))
    }

    fn decide_connect(
        &mut self,
        rows: &Rows,
        call: CallId,
        ask: ConnectAsk,
        deadline: f64,
    ) -> Result<(), Failure> {
        let seeded = rows.seeded_client(&self.name);
        let passed = ask.client.filter(|c| !c.id.is_empty());
        // the seeded client is never copied to the slot of an account
        let store_client = passed
            .as_ref()
            .is_some_and(|p| seeded.as_ref().is_none_or(|s| s.id != p.id));
        let client = passed.or(seeded).ok_or_else(|| {
            fail(
                "not_configured",
                format!(
                    "no OAuth client for {} — the connector must pass client_id (and \
                     client_secret) to connect(); a self-hosted override can be entered \
                     in Credentials as {}.client_id",
                    self.name,
                    provider_handle(&self.name)
                ),
            )
        })?;
        let hint = clean(ask.account);
        // the address the provider is asked to preselect
        let login_hint = match &ask.grant {
            None => hint.clone(),
            // a grant goes to an account that is already connected
            // (ADR-036 §4); refused before a consent opens
            Some(g) => {
                let target = self
                    .resolve(rows, hint.as_deref())
                    .map_err(|many| self.account_required(&many, " and no default"))?;
                if !rows.is_connected(&target) {
                    return Err(self.no_token(&target, None));
                }
                if rows.on_another_client(&self.name, &target, &client) {
                    return Err(self.client_changed(&target, g));
                }
                target.address
            }
        };
        let waiter = ConsentWaiter {
            call,
            deadline,
            hint: hint.clone(),
        };
        if let Some(c) = self.live_consent() {
            // join (§5): the same grant, and the same account or none
            if c.grant == ask.grant && (hint.is_none() || c.hint == hint) {
                let id = c.id;
                self.consent_mut(id).expect("live").waiters.push(waiter);
                return Ok(());
            }
            // joining would return the result of another consent
            let account = c.hint.as_ref().map(|a| format!(" account {a}"));
            let grant = c.grant.as_ref().map(|g| format!(", grant {g:?}"));
            return Err(fail(
                "consent_busy",
                format!(
                    "a consent for {}{}{} is pending — finish it, or wait until its \
                     window closes (~5 minutes), then connect again",
                    self.name,
                    account.unwrap_or_default(),
                    grant.unwrap_or_default()
                ),
            ));
        }
        let scopes = match ask.scopes {
            ConsentScopes::Undeclared(s) => s.unwrap_or_else(|| self.desc.default_scopes.clone()),
            ConsentScopes::Declared(s) => {
                let mut all = self.desc.identity_scopes.clone();
                all.extend(
                    s.into_iter()
                        .filter(|x| !self.desc.identity_scopes.contains(x)),
                );
                all
            }
        };
        let id = self.request_id();
        self.out.push(Effect::Open {
            consent: id,
            client_id: client.id.clone(),
            scopes,
            login_hint,
        });
        self.consents.push(Consent {
            id,
            hint,
            grant: ask.grant,
            client,
            store_client,
            phase: Phase::Waiting {
                until: self.now + CONSENT_WINDOW_S,
            },
            waiters: vec![waiter],
            disconnected: Vec::new(),
        });
        Ok(())
    }

    fn on_redirect(&mut self, id: ConsentId, redirect: Redirect) {
        let waits = |c: &Consent| c.id == id && matches!(c.phase, Phase::Waiting { .. });
        if !self.consents.iter().any(waits) {
            return;
        }
        let failure = match redirect {
            Redirect::Code(code) if self.revoke_blocks_exchange() => {
                self.consent_mut(id).expect("waits").phase = Phase::Held(code);
                return;
            }
            Redirect::Code(code) => return self.exchange_code(id, code),
            Redirect::Denied(e) => fail("consent_denied", format!("the provider reported {e:?}")),
            Redirect::WrongState => fail(
                "state_mismatch",
                "the authorization response carried a wrong state — re-run connect",
            ),
            Redirect::NoCode => fail(
                "token_exchange_failed",
                "the redirect carried neither code nor error",
            ),
            Redirect::NotOpened(e) => fail(
                "RuntimeError",
                format!("could not bind the oauth callback receiver: {e}"),
            ),
        };
        self.end_consent(id, failure);
    }

    fn exchange_code(&mut self, consent: ConsentId, code: Token) {
        let id = self.request_id();
        let c = self.consent_mut(consent).expect("a live consent");
        c.phase = Phase::Exchanging(id);
        let client = c.client.clone();
        self.out.push(Effect::Exchange {
            id,
            client,
            with: Exchange::Code { consent, code },
        });
    }

    /// The consent failed: every caller that still waits hears why.
    fn end_consent(&mut self, id: ConsentId, failure: Failure) {
        let Some(c) = self.take_consent(id) else {
            return;
        };
        if matches!(c.phase, Phase::Waiting { .. } | Phase::Held(_)) {
            self.out.push(Effect::Close { consent: id });
        }
        for w in c.waiters {
            self.reply(w.call, Err(failure.clone()));
        }
    }

    /// What a disconnect does to the pending consent (§14.6). It covers
    /// a consent for the account it names, or any consent when it names
    /// none. A consent whose account is not known yet remembers the
    /// disconnect: the address in the token answer decides.
    fn cancel_consents(&mut self, target: &Account, named: bool, only: Option<&str>) {
        let Some(c) = self.live_consent() else { return };
        if only.is_some() && c.grant.as_deref() != only {
            return;
        }
        let id = c.id;
        if self.has(Fault::CancelOnlyBeforeCode) && !matches!(c.phase, Phase::Waiting { .. }) {
            return;
        }
        let now = !named || c.hint.as_deref().is_some_and(|h| target.is_named(h));
        let c = self.consent_mut(id).expect("live");
        if !now {
            c.disconnected.push(target.clone());
            return;
        }
        let waiters = std::mem::take(&mut c.waiters);
        match &c.phase {
            Phase::Exchanging(request) => c.phase = Phase::Cancelled(Some(*request)),
            // its job finds it cancelled
            Phase::Storing(_) => {
                let phase = std::mem::replace(&mut c.phase, Phase::Cancelled(None));
                if let Phase::Storing(g) = phase {
                    self.never_stored(g.refresh);
                }
            }
            _ => self.end_consent(id, Self::cancelled()),
        }
        for w in waiters {
            self.reply(w.call, Err(Self::cancelled()));
        }
    }

    fn cancelled() -> Failure {
        fail("consent_denied", "disconnected while consent was pending")
    }

    fn on_exchanged(&mut self, request: RequestId, answer: TokenAnswer) {
        let of = |c: &&Consent| match c.phase {
            Phase::Exchanging(r) | Phase::Cancelled(Some(r)) => r == request,
            _ => false,
        };
        let Some(c) = self.consents.iter().find(of) else {
            return;
        };
        let id = c.id;
        if matches!(c.phase, Phase::Cancelled(_)) {
            self.take_consent(id);
            if let TokenAnswer::Granted(g) = answer {
                self.never_stored(g.refresh);
            }
            return;
        }
        let failure = match answer {
            TokenAnswer::Granted(g) if g.refresh.is_some() => {
                self.consent_mut(id).expect("found").phase = Phase::Storing(g);
                return self.jobs.push_back(Job::StoreConsent(id));
            }
            // for Google this means access_type=offline/prompt=consent
            // were lost — a descriptor bug worth naming loudly (§5)
            TokenAnswer::Granted(_) => fail(
                "no_refresh_token",
                "the provider returned no refresh token — for Google this means \
                 access_type=offline/prompt=consent were lost from the request",
            ),
            TokenAnswer::Refused { status, code } => fail(
                "token_exchange_failed",
                format!("token endpoint returned {status} ({code})"),
            ),
            TokenAnswer::Failed(e) => fail("token_exchange_failed", e),
        };
        self.end_consent(id, failure);
    }

    /// The token is in, and the rows are here: store it, or refuse it.
    fn decide_consent(&mut self, rows: &Rows, id: ConsentId) {
        let Some(c) = self.consents.iter().find(|c| c.id == id) else {
            return;
        };
        let granted = match &c.phase {
            Phase::Storing(g) => g.clone(),
            _ => {
                self.take_consent(id);
                return;
            }
        };
        let refresh = granted.refresh.clone().expect("checked at the answer");
        // The address decides where the grant is stored, never the hint
        // (ADR-011 §11.2). No address: the first slot, as before §11.
        let target = match &granted.address {
            Some(a) => rows.account_of(&self.name, a),
            None => Account {
                handle: provider_handle(&self.name),
                address: None,
            },
        };
        let on_another = rows.on_another_client(&self.name, &target, &c.client);
        // by address too: after its disconnect, the account of the first
        // slot gets the slot of its address
        let is_target = |a: &Account| {
            a.handle == target.handle || target.address.as_deref().is_some_and(|t| a.is_named(t))
        };
        let refusal = if c.disconnected.iter().any(is_target) {
            Some(Self::cancelled())
        } else if c.grant.is_some() && !rows.is_connected(&target) {
            // alone it would be a token with no account (ADR-036 §4)
            Some(fail(
                "account_mismatch",
                format!(
                    "the consent came from {}, which is not a connected {} account — \
                     approve as a connected account, or connect that one first",
                    target.address.as_deref().unwrap_or("an unnamed account"),
                    self.name
                ),
            ))
        } else {
            // the user approved as another connected account than the
            // one `connect` checked (ADR-011 §13.5)
            c.grant
                .as_deref()
                .filter(|_| on_another)
                .map(|g| self.client_changed(&target, g))
        };
        if let Some(e) = refusal {
            self.end_consent(id, e);
            return self.never_stored(Some(refresh));
        }

        let base = target.handle.clone();
        let key = grant_key(&base, c.grant.as_deref());
        let scopes: Vec<&str> = granted.scope.split_whitespace().collect();
        let mut changes = Vec::new();
        let mut touched = vec![key.clone()];
        let mut replaced = Vec::new();
        let mut ended = Vec::new();
        if c.grant.is_none() {
            // A reconnect on another client replaces the client of the
            // account, and ends every grant of the old one (§13.5). Those
            // tokens go first: none is left beside the new pair.
            if on_another {
                for (grant, token) in rows.grants_of(&base) {
                    let old = grant_key(&base, grant.as_deref());
                    replaced.push(self.newest(&old, &token));
                    changes.push(Change::Value(token_row(&old), None));
                    if let Some(g) = grant {
                        let row = format!("{old}.granted_scopes");
                        if rows.meta.contains_key(&row) {
                            changes.push(Change::Meta(row, None));
                        }
                        touched.push(old);
                        ended.push(g);
                    }
                }
            }
            let pair = c.store_client.then_some(&c.client);
            for (sub, value) in [
                ("client_id", pair.map(|p| &p.id)),
                ("client_secret", pair.map(|p| &p.secret)),
            ] {
                let row = format!("{base}.{sub}");
                if value.is_some() || rows.meta.contains_key(&row) {
                    changes.push(Change::Meta(row, value.map(|v| json!(v))));
                }
            }
        }
        changes.push(Change::Meta(
            format!("{key}.granted_scopes"),
            Some(json!(scopes)),
        ));
        if let (None, Some(a)) = (&c.grant, &granted.address) {
            changes.push(Change::Meta(format!("{base}.account"), Some(json!(a))));
            let connected = |a: &Account| rows.is_connected(a);
            if !rows.accounts(&self.name).iter().any(connected) {
                let row = format!("{}.default", provider_handle(&self.name));
                changes.push(Change::Meta(row, Some(json!(a))));
            }
        }
        // the token row last: until then the account is not connected
        changes.push(Change::Value(token_row(&key), Some(refresh)));

        let mut out = json!({"ok": true, "provider": self.name, "grantedScopes": scopes,
                             "account": granted.address});
        // the grants the user must allow again (§13.5)
        if !ended.is_empty() {
            out["ended"] = json!(ended);
        }
        for key in &touched {
            self.change_grant(key);
        }
        self.write(
            None,
            changes,
            After::Consent {
                id,
                key,
                granted,
                out,
                replaced,
            },
        );
    }

    /// `connect` says ok only when the token row is written (§14.3).
    fn stored(
        &mut self,
        id: ConsentId,
        key: String,
        granted: Granted,
        out: Value,
        replaced: Vec<Token>,
        error: Option<String>,
    ) {
        if let Some(e) = error {
            let failure = fail(
                "store_unavailable",
                format!(
                    "the {} consent could not be stored ({e}) — run connect again",
                    self.name
                ),
            );
            self.end_consent(id, failure);
            return self.never_stored(granted.refresh);
        }
        let got = granted.address.as_deref().map(str::to_lowercase);
        self.cache(&key, granted);
        let Some(c) = self.take_consent(id) else {
            return;
        };
        for w in c.waiters {
            let mut out = out.clone();
            // the user approved as another account than asked
            if w.hint.is_some() && got != w.hint {
                out["requested"] = json!(w.hint);
            }
            self.reply(w.call, Ok(Answer::Out(out)));
        }
        for token in self.plan(Ending::Replaced, &replaced) {
            self.revoke(token, None);
        }
    }

    // --- time ---------------------------------------------------------------

    fn still_pending(&self) -> Failure {
        fail(
            "consent_timeout",
            format!(
                "consent for {} is still pending — the browser window stays valid \
                 ~5 minutes; poll oauth.status",
                self.name
            ),
        )
    }

    fn on_tick(&mut self) {
        let now = self.now;
        let expired: Vec<ConsentId> = self
            .consents
            .iter()
            .filter(|c| matches!(c.phase, Phase::Waiting { until } if now >= until))
            .map(|c| c.id)
            .collect();
        for id in expired {
            self.end_consent(
                id,
                fail(
                    "consent_timeout",
                    "the consent window expired — re-run connect",
                ),
            );
        }
        self.drop_waiters(|w| now >= w.deadline);
    }

    /// These callers stop to wait; the consent goes on.
    fn drop_waiters(&mut self, gone: impl Fn(&ConsentWaiter) -> bool) {
        let mut calls = Vec::new();
        for c in &mut self.consents {
            c.waiters.retain(|w| {
                let stays = !gone(w);
                if !stays {
                    calls.push(w.call);
                }
                stays
            });
        }
        for call in calls {
            self.reply(call, Err(self.still_pending()));
        }
    }

    fn on_shutdown(&mut self) {
        self.drop_waiters(|_| true);
        let waiting: Vec<ConsentId> = self
            .consents
            .iter()
            .filter(|c| matches!(c.phase, Phase::Waiting { .. }))
            .map(|c| c.id)
            .collect();
        for id in waiting {
            self.end_consent(id, fail("consent_timeout", "cancelled"));
        }
    }
}
