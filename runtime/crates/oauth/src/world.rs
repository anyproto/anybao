//! The world around the machine (ADR-011 §14.7): a store, a provider, a
//! user, another device and a clock. Every effect has two steps, done
//! and answered, so any other event can come before, between and after
//! them. The property test runs the machine through random orders and
//! checks the rules after every step; a machine with a known fault must
//! fail the same test.

use crate::machine::*;
use crate::rows::*;
use crate::{Failure, OauthClient, ProviderDescriptor, Token};
use proptest::prelude::*;
use proptest::test_runner::{Config, RngAlgorithm, TestCaseError, TestRng, TestRunner};
use serde_json::{json, Value};
use std::collections::BTreeMap;

const P: &str = "connector.oauth.p";
const USERS: [&str; 2] = ["a@x", "b@x"];
/// The seeded client first. All of them are in one project: a revoke of
/// the provider reaches every one.
const CLIENTS: [&str; 3] = ["seeded", "space1", "space2"];

type Check = Result<(), String>;

#[derive(Debug, Clone, Copy)]
struct Shape {
    per_token: bool,
    rotates: bool,
    /// a@x is connected from before ADR-011 §11: in the first slot.
    old_rows: bool,
}

#[derive(Debug, Clone, PartialEq)]
enum Origin {
    Host,
    OtherDevice,
}

/// A refresh token as the provider knows it.
#[derive(Debug, Clone)]
struct Minted {
    user: &'static str,
    client: String,
    origin: Origin,
    alive: bool,
    /// When the user approved the consent it comes from.
    approved: usize,
    /// The grant key whose row held it or the token it replaced.
    key: Option<String>,
}

#[derive(Debug)]
struct Open {
    call: Call,
    from: usize,
    /// Who the first slot belonged to when the call began.
    first: Option<String>,
    /// The step that asked for its revoke.
    revoked: Option<usize>,
}

#[derive(Debug, Clone)]
enum Act {
    Token(Option<usize>, bool),
    Connect(Option<usize>, bool, usize),
    Approve(usize),
    Deny,
    Disconnect(Option<usize>, bool),
    SetDefault(usize),
    Status,
    /// The world performs one waiting effect; the number picks a failure.
    Do(usize, u8),
    /// One performed effect is answered.
    Answer(usize),
    Wait(u16),
    OtherConnects(usize),
    OtherDisconnects(usize),
    UserRevokes(usize),
}

struct World {
    machine: Provider,
    shape: Shape,
    step: usize,
    now: f64,
    rows: Rows,
    minted: BTreeMap<String, Minted>,
    codes: BTreeMap<String, (&'static str, usize)>,
    effects: Vec<Effect>,
    answers: Vec<Event>,
    /// Consents with an open browser window.
    windows: Vec<ConsentId>,
    /// The exchanges without an answer yet, by grant key.
    exchanging: BTreeMap<RequestId, String>,
    open: BTreeMap<CallId, Open>,
    replies: BTreeMap<CallId, Result<Answer, Failure>>,
    /// The grant keys that `disconnect` ended: when the call began, and
    /// when its answer was out.
    ended: BTreeMap<String, (usize, usize)>,
    /// The refresh token behind each access token.
    access: BTreeMap<String, String>,
    revokes: Vec<String>,
    /// When another device last wrote the rows of a user.
    other_wrote: BTreeMap<&'static str, usize>,
    count: u64,
}

fn descriptor(shape: Shape) -> ProviderDescriptor {
    serde_json::from_value(json!({
        "authorize_url": "a", "token_url": "t", "revoke_url": "r",
        "revoke_is_per_token": shape.per_token, "rotates_refresh_token": shape.rotates
    }))
    .unwrap()
}

fn slot(user: &str) -> String {
    format!("{P}:{}", slot_of(user))
}

impl World {
    fn new(shape: Shape) -> Self {
        let mut w = World {
            machine: Provider::new("p", descriptor(shape)),
            shape,
            step: 0,
            now: 1000.0,
            rows: Rows::default(),
            minted: BTreeMap::new(),
            codes: BTreeMap::new(),
            effects: vec![],
            answers: vec![],
            windows: vec![],
            exchanging: BTreeMap::new(),
            open: BTreeMap::new(),
            replies: BTreeMap::new(),
            ended: BTreeMap::new(),
            access: BTreeMap::new(),
            revokes: vec![],
            other_wrote: BTreeMap::new(),
            count: 0,
        };
        w.rows
            .values
            .insert(format!("{P}.client_id"), Token::new(CLIENTS[0]));
        if shape.old_rows {
            let t = w.mint(USERS[0], CLIENTS[0], Origin::Host, 0);
            w.put(P, &t);
            w.rows.meta.insert(format!("{P}.account"), json!(USERS[0]));
        }
        w
    }

    fn next(&mut self) -> u64 {
        self.count += 1;
        self.count
    }

    fn mint(&mut self, user: &'static str, client: &str, origin: Origin, at: usize) -> String {
        let name = format!("token{}", self.next());
        let minted = Minted {
            user,
            client: client.into(),
            origin,
            alive: true,
            approved: at,
            key: None,
        };
        self.minted.insert(name.clone(), minted);
        name
    }

    fn put(&mut self, key: &str, token: &str) {
        self.rows.values.insert(token_row(key), Token::new(token));
        self.minted.get_mut(token).unwrap().key = Some(key.into());
    }

    fn row(&self, key: &str) -> Option<String> {
        self.rows.token(key).map(|t| t.expose().to_string())
    }

    // --- events to the machine ----------------------------------------------

    fn send(&mut self, event: Event) -> Check {
        self.step += 1;
        let unreadable = matches!(event, Event::Rows(Err(_)));
        let snapshot = match &event {
            Event::Rows(Ok(r)) => Some(r.clone()),
            _ => None,
        };
        let mut follow = vec![];
        for effect in self.machine.step(self.now, event) {
            match effect {
                Effect::Reply { call, result } => {
                    if unreadable {
                        let typed = match &result {
                            Ok(a) => matches!(a, Answer::Access { .. }),
                            Err(e) => e.kind == "store_unavailable",
                        };
                        if !typed {
                            return Err(format!("no store answer, and the reply is {result:?}"));
                        }
                    }
                    let next = self.on_reply(call, result, snapshot.as_ref())?;
                    follow.extend(next);
                }
                Effect::Open { consent, .. } => self.windows.push(consent),
                Effect::Close { consent } => self.windows.retain(|c| *c != consent),
                effect => {
                    // a token that no row ever held needs no read
                    if let (true, Effect::Revoke { token, .. }) = (unreadable, &effect) {
                        if self.rows.values.values().any(|t| t == token) {
                            return Err("a revoke while the store does not answer".into());
                        }
                    }
                    self.on_effect(&effect)?;
                    self.effects.push(effect);
                }
            }
        }
        let store = |e: &&Effect| matches!(e, Effect::Read | Effect::Write(_));
        let store_answer = |e: &&Event| matches!(e, Event::Rows(_) | Event::Wrote(_));
        let at_store = self.effects.iter().filter(store).count()
            + self.answers.iter().filter(store_answer).count();
        if at_store > 1 {
            return Err("two store operations in flight".into());
        }
        for call in follow {
            self.call(call)?;
        }
        Ok(())
    }

    fn call(&mut self, call: Call) -> Result<(), String> {
        let id = self.next();
        let open = Open {
            call: call.clone(),
            from: self.step,
            first: self
                .rows
                .meta_str(&format!("{P}.account"))
                .map(str::to_string),
            revoked: None,
        };
        self.open.insert(id, open);
        self.send(Event::Call { id, call })
    }

    fn on_effect(&mut self, effect: &Effect) -> Check {
        match effect {
            Effect::Exchange {
                id,
                with: Exchange::Refresh(t),
                ..
            } => {
                let m = &self.minted[t.expose()];
                let key = m.key.clone().ok_or("a token that no row ever held")?;
                if self.exchanging.values().any(|k| *k == key) {
                    return Err(format!("two exchanges in flight for {key}"));
                }
                self.exchanging.insert(*id, key);
            }
            Effect::Revoke { token, .. } => {
                let user = self.minted[token.expose()].user;
                let step = self.step;
                for o in self.open.values_mut() {
                    if let Call::Disconnect { account, .. } = &o.call {
                        if account.as_deref().is_none_or(|a| a == user) {
                            o.revoked.get_or_insert(step);
                        }
                    }
                }
            }
            _ => {}
        }
        Ok(())
    }

    fn on_reply(
        &mut self,
        id: CallId,
        result: Result<Answer, Failure>,
        snapshot: Option<&Rows>,
    ) -> Result<Option<Call>, String> {
        let open = self.open.remove(&id).ok_or("a second reply to one call")?;
        let mut follow = None;
        match (&open.call, &result) {
            // the broker: no fresh token, so it records a refresh
            (Call::Token { grant, .. }, Ok(Answer::Stale { account })) => {
                follow = Some(Call::Token {
                    account: account.address.clone(),
                    grant: grant.clone(),
                    exchange: true,
                });
            }
            (
                Call::Token {
                    account: None,
                    grant: None,
                    ..
                },
                Err(e),
            ) if e.kind == "not_connected" => {
                if let Some(r) = snapshot {
                    let all = r.accounts("p");
                    if all.iter().filter(|a| r.is_connected(a)).count() == 1 {
                        return Err("one account is connected, and the request missed it".into());
                    }
                }
            }
            // Safety 1, for the access token: a request from after the
            // disconnect gets none of the grant that ended
            (Call::Token { grant, .. }, Ok(Answer::Access { token, account, .. })) => {
                let key = grant_key(&account.handle, grant.as_deref());
                let approved = self.minted[&self.access[token.expose()]].approved;
                let ended = self.ended.get(&key);
                if ended.is_some_and(|(at, out)| approved <= *at && open.from >= *out) {
                    return Err(format!(
                        "{key} was disconnected, and a request gets its token"
                    ));
                }
            }
            (Call::Connect { ask, .. }, Ok(Answer::Out(out))) => {
                let user = out["account"].as_str().ok_or("no account")?;
                let base = self.rows.account_of("p", user).handle;
                let key = grant_key(&base, ask.grant.as_deref());
                if self.other_wrote.get(user).is_none_or(|at| *at < open.from) {
                    let row = self.row(&key).ok_or(format!("connect ok, no row {key}"))?;
                    let m = &self.minted[&row];
                    if m.origin == Origin::Host && !m.alive {
                        return Err(format!("connect ok, and {row} is dead"));
                    }
                }
            }
            (Call::Disconnect { only, .. }, Ok(Answer::Out(out))) => {
                let named = out["account"].as_str();
                let mut bases: Vec<String> = named.map(slot).into_iter().collect();
                // the first slot, when the account was there; another
                // device can leave a token in it that names no account
                // (§14.8: two devices share no machine)
                let other = named.is_some_and(|a| self.other_wrote.contains_key(a));
                if named == open.first.as_deref() && !other {
                    bases.push(P.to_string());
                }
                // two devices that connect one account at the same time
                // can leave it in both places (§14.8); this ended one
                let known = self.rows.accounts("p");
                if other && known.iter().any(|a| named.is_some_and(|n| a.is_named(n))) {
                    bases.clear();
                }
                for base in bases {
                    self.ended
                        .insert(grant_key(&base, Some("drafts")), (open.from, self.step));
                    if only.is_none() {
                        self.ended.insert(base, (open.from, self.step));
                    }
                }
                self.check_ended()?;
            }
            _ => {}
        }
        self.replies.insert(id, result);
        Ok(follow)
    }

    /// Safety 1: a grant the user ended holds no token, until one from a
    /// consent that the user approved after the disconnect began.
    fn check_ended(&self) -> Check {
        for (key, (at, _)) in &self.ended {
            if let Some(t) = self.row(key) {
                if self.minted[&t].approved <= *at {
                    return Err(format!("{key} was disconnected and holds {t}"));
                }
            }
        }
        Ok(())
    }

    // --- the world acts -------------------------------------------------------

    fn kill(&mut self, token: &str, why_host: bool) -> Check {
        let user = self.minted[token].user;
        let reach: Vec<String> = self
            .minted
            .iter()
            .filter(|(n, m)| m.alive && (*n == token || (!self.shape.per_token && m.user == user)))
            .map(|(n, _)| n.clone())
            .collect();
        for name in reach {
            let m = self.minted.get_mut(&name).unwrap();
            m.alive = false;
            let (approved, origin) = (m.approved, m.origin.clone());
            let key = m.key.clone();
            let held = key.is_some_and(|k| self.row(&k).as_deref() == Some(&name));
            if !why_host || !held || origin == Origin::OtherDevice {
                continue;
            }
            // Safety 3: only a disconnect ends a token that a row holds,
            // and only one from before the revoke was asked for
            let covered = self.open.values().any(|o| {
                matches!(&o.call, Call::Disconnect { account, .. }
                    if account.as_deref().is_none_or(|a| a == user))
                    && o.revoked.is_some_and(|at| approved < at)
            });
            if !covered {
                return Err(format!("the host ended {name}, which a row holds"));
            }
        }
        Ok(())
    }

    fn write(&mut self, w: Write, failure: u8) -> Result<Wrote, String> {
        if let Some((row, token)) = &w.guard {
            if failure == 1 {
                return Ok(Wrote::Unreadable("down".into()));
            }
            if self.rows.values.get(row) != Some(token) {
                return Ok(Wrote::Refused);
            }
        }
        let stop = match failure {
            2 => 0,
            3 => w.changes.len() / 2,
            4 => w.changes.len() - 1,
            _ => w.changes.len(),
        };
        // a consent that replaces the client of its account
        let consent = matches!(w.changes.last(), Some(Change::Value(_, Some(_))));
        for change in &w.changes[..stop] {
            match change {
                Change::Value(row, None) => {
                    let token = self.rows.values.get(row).map(|t| t.expose().to_string());
                    if let Some(m) = token.and_then(|t| self.minted.get(&t)) {
                        // Safety 2
                        let asked = self.open.values().any(|o| {
                            matches!(&o.call, Call::Disconnect { account, .. }
                                if account.as_deref().is_none_or(|a| a == m.user))
                        });
                        if m.alive && !asked && !consent {
                            return Err(format!("{row}: a good token is deleted"));
                        }
                    }
                    self.rows.apply(change);
                }
                Change::Value(row, Some(t)) => {
                    self.rows.apply(change);
                    let key = row.strip_suffix(".refresh").unwrap().to_string();
                    self.minted.get_mut(t.expose()).unwrap().key = Some(key);
                }
                Change::Meta(..) => self.rows.apply(change),
            }
        }
        self.check_ended()?;
        Ok(if stop == w.changes.len() {
            Wrote::Done
        } else {
            Wrote::Failed("disk".into())
        })
    }

    fn exchange(&mut self, client: &OauthClient, with: Exchange, failure: u8) -> TokenAnswer {
        let lost = TokenAnswer::Failed("no route".into());
        if failure == 1 {
            return lost;
        }
        let access = format!("access{}", self.next());
        let mut granted = Granted {
            access: Token::new(access.clone()),
            expires_in: 3600.0,
            scope: "s".into(),
            refresh: None,
            address: None,
        };
        match with {
            Exchange::Refresh(t) => {
                let old = self.minted[t.expose()].clone();
                self.access.insert(access, t.expose().to_string());
                let refused = |code: &str| TokenAnswer::Refused {
                    status: 400,
                    code: code.into(),
                };
                if !old.alive {
                    return refused("invalid_grant");
                }
                if old.client != client.id {
                    return refused("unauthorized_client");
                }
                if self.shape.rotates {
                    self.minted.get_mut(t.expose()).unwrap().alive = false;
                    let new = self.mint(old.user, &old.client, old.origin, old.approved);
                    self.minted.get_mut(&new).unwrap().key = old.key;
                    granted.refresh = Some(Token::new(new));
                }
            }
            Exchange::Code { code, .. } => {
                let (user, at) = self.codes[code.expose()];
                let new = self.mint(user, &client.id, Origin::Host, at);
                self.access.insert(access, new.clone());
                granted.refresh = Some(Token::new(new));
                granted.address = Some(user.to_string());
            }
        }
        if failure == 2 {
            return lost;
        }
        TokenAnswer::Granted(granted)
    }

    fn perform(&mut self, at: usize, failure: u8) -> Check {
        if self.effects.is_empty() {
            return Ok(());
        }
        let at = at % self.effects.len();
        let answer = match self.effects.remove(at) {
            Effect::Read if failure == 1 => Event::Rows(Err("down".into())),
            Effect::Read => Event::Rows(Ok(self.rows.clone())),
            Effect::Write(w) => Event::Wrote(self.write(w, failure)?),
            Effect::Exchange { id, client, with } => Event::Token {
                id,
                answer: self.exchange(&client, with, failure),
            },
            Effect::Revoke { id, token } => {
                if failure != 1 {
                    self.kill(token.expose(), true)?;
                    self.revokes.push(token.expose().into());
                }
                Event::Revoked {
                    id,
                    ok: failure != 1,
                }
            }
            e => unreachable!("{e:?}"),
        };
        self.answers.push(answer);
        Ok(())
    }

    fn answer(&mut self, at: usize) -> Check {
        if self.answers.is_empty() {
            return Ok(());
        }
        let event = self.answers.remove(at % self.answers.len());
        if let Event::Token { id, .. } = &event {
            self.exchanging.remove(id);
        }
        self.send(event)
    }

    fn connect(&mut self, hint: Option<usize>, drafts: bool, client: usize) -> Check {
        let ask = ConnectAsk {
            account: hint.map(|u| USERS[u].to_string()),
            grant: drafts.then(|| "drafts".to_string()),
            scopes: ConsentScopes::Undeclared(None),
            client: (client > 0).then(|| OauthClient {
                id: CLIENTS[client].into(),
                secret: String::new(),
            }),
        };
        let deadline = self.now + 120.0;
        self.call(Call::Connect { ask, deadline })
    }

    fn approve(&mut self, user: usize) -> Check {
        let Some(consent) = self.windows.pop() else {
            return Ok(());
        };
        let code = format!("code{}", self.next());
        self.step += 1;
        self.codes.insert(code.clone(), (USERS[user], self.step));
        let redirect = Redirect::Code(Token::new(code));
        self.send(Event::Redirect { consent, redirect })
    }

    fn disconnect(&mut self, account: Option<usize>, drafts: bool) -> Check {
        self.call(Call::Disconnect {
            account: account.map(|u| USERS[u].to_string()),
            only: drafts.then(|| "drafts".to_string()),
        })
    }

    fn token(&mut self, account: Option<usize>, drafts: bool) -> Check {
        self.call(Call::Token {
            account: account.map(|u| USERS[u].to_string()),
            grant: drafts.then(|| "drafts".to_string()),
            exchange: false,
        })
    }

    fn act(&mut self, act: Act) -> Check {
        match act {
            Act::Token(a, d) => self.token(a, d),
            Act::Connect(h, d, c) => self.connect(h, d, c),
            Act::Approve(u) => self.approve(u),
            Act::Deny => match self.windows.pop() {
                Some(consent) => self.send(Event::Redirect {
                    consent,
                    redirect: Redirect::Denied("access_denied".into()),
                }),
                None => Ok(()),
            },
            Act::Disconnect(a, d) => self.disconnect(a, d),
            Act::SetDefault(u) => self.call(Call::SetDefault {
                account: USERS[u].into(),
            }),
            Act::Status => self.call(Call::Status {
                account: None,
                grants: vec!["read".into(), "drafts".into()],
            }),
            Act::Do(i, f) => self.perform(i, f),
            Act::Answer(i) => self.answer(i),
            Act::Wait(s) => {
                self.now += f64::from(s);
                self.send(Event::Tick)
            }
            Act::OtherConnects(u) => {
                self.step += 1;
                self.other_wrote.insert(USERS[u], self.step);
                let t = self.mint(USERS[u], CLIENTS[0], Origin::OtherDevice, self.step);
                let base = self.rows.account_of("p", USERS[u]).handle;
                for sub in ["client_id", "client_secret"] {
                    self.rows.meta.remove(&format!("{base}.{sub}"));
                }
                let drafts = grant_key(&base, Some("drafts"));
                self.rows.values.remove(&token_row(&drafts));
                self.put(&base, &t);
                self.rows
                    .meta
                    .insert(format!("{base}.account"), json!(USERS[u]));
                Ok(())
            }
            Act::OtherDisconnects(u) => {
                self.step += 1;
                self.other_wrote.insert(USERS[u], self.step);
                let base = self.rows.account_of("p", USERS[u]).handle;
                for key in [base.clone(), grant_key(&base, Some("drafts"))] {
                    self.rows.values.remove(&token_row(&key));
                }
                self.rows.meta.remove(&format!("{base}.account"));
                Ok(())
            }
            // in the account page of the provider
            Act::UserRevokes(u) => {
                for m in self.minted.values_mut().filter(|m| m.user == USERS[u]) {
                    m.alive = false;
                }
                // the orders of the tests look at what the host ended
                for m in self.minted.values_mut().filter(|m| m.user == USERS[u]) {
                    m.origin = Origin::OtherDevice;
                }
                Ok(())
            }
        }
    }

    /// Everything works from here on, until nothing is in flight.
    fn settle(&mut self) -> Check {
        for _ in 0..10_000 {
            if !self.effects.is_empty() {
                self.perform(0, 0)?;
            } else if !self.answers.is_empty() {
                self.answer(0)?;
            } else {
                return Ok(());
            }
        }
        Err("the machine does not come to rest".into())
    }

    /// Progress 7 and 8.
    fn finish(&mut self) -> Check {
        self.settle()?;
        self.now += 4000.0;
        self.send(Event::Tick)?;
        self.settle()?;
        if !self.open.is_empty() {
            return Err(format!("calls with no reply: {:?}", self.open));
        }
        for account in self.rows.accounts("p") {
            let Some(address) = account.address.clone() else {
                continue;
            };
            // two devices can leave an address in two slots (§14.8): a
            // request uses one of them
            let other = self.other_wrote.contains_key(address.as_str());
            if other && self.rows.account_of("p", &address).handle != account.handle {
                continue;
            }
            for (grant, t) in self.rows.grants_of(&account.handle) {
                let alive = self.minted[t.expose()].alive;
                let before = self.replies.len() as u64;
                self.call(Call::Token {
                    account: Some(address.clone()),
                    grant: grant.clone(),
                    exchange: false,
                })?;
                self.settle()?;
                assert!(self.replies.len() as u64 > before);
                let last = self.replies.values().next_back().unwrap();
                let ok = matches!(last, Ok(Answer::Access { .. }));
                let key = grant_key(&account.handle, grant.as_deref());
                // two devices that write one account at the same time can
                // mix a token and a client pair (§14.8)
                let mixed = self.other_wrote.contains_key(address.as_str())
                    && matches!(last, Err(e) if e.message.contains("unauthorized_client"));
                if alive && !ok && !mixed {
                    return Err(format!("{key} is good, and a request gets {last:?}"));
                }
            }
        }
        Ok(())
    }

    // --- what a named order asks ------------------------------------------------

    fn last(&self) -> &Result<Answer, Failure> {
        self.replies.values().next_back().expect("a reply")
    }

    fn out(&self) -> Value {
        match self.last() {
            Ok(Answer::Out(v)) => v.clone(),
            other => panic!("{other:?}"),
        }
    }

    fn error(&self) -> &str {
        match self.last() {
            Err(e) => &e.kind,
            other => panic!("{other:?}"),
        }
    }

    fn connected(&mut self, user: usize, client: usize) {
        self.connect(Some(user), false, client).unwrap();
        self.settle().unwrap();
        self.approve(user).unwrap();
        self.settle().unwrap();
        self.out();
    }

    /// Do and answer the effects until one of this kind waits.
    fn until(&mut self, kind: fn(&Effect) -> bool) {
        for _ in 0..50 {
            if self.effects.iter().any(kind) {
                return;
            }
            if self.effects.is_empty() {
                self.answer(0).unwrap();
            } else {
                self.perform(0, 0).unwrap();
            }
        }
        panic!("no such effect");
    }

    /// Do and answer everything but the effects of this kind.
    fn settle_but(&mut self, held: fn(&Effect) -> bool) {
        for _ in 0..200 {
            if let Some(at) = self.effects.iter().position(|e| !held(e)) {
                self.perform(at, 0).unwrap();
            } else if !self.answers.is_empty() {
                self.answer(0).unwrap();
            } else {
                return;
            }
        }
        panic!("no rest");
    }
}

fn is_exchange(e: &Effect) -> bool {
    matches!(e, Effect::Exchange { .. })
}
fn is_revoke(e: &Effect) -> bool {
    matches!(e, Effect::Revoke { .. })
}
fn is_write(e: &Effect) -> bool {
    matches!(e, Effect::Write(_))
}

// --- the property test -----------------------------------------------------

fn act() -> impl Strategy<Value = Act> {
    let who = || prop_oneof![Just(None), (0..2usize).prop_map(Some)];
    let fails = || prop_oneof![6 => Just(0u8), 1 => 1..5u8];
    prop_oneof![
        3 => (who(), any::<bool>()).prop_map(|(a, d)| Act::Token(a, d)),
        3 => (who(), prop::bool::weighted(0.3), 0..3usize)
            .prop_map(|(a, d, c)| Act::Connect(a, d, c)),
        4 => (0..2usize).prop_map(Act::Approve),
        1 => Just(Act::Deny),
        2 => (who(), prop::bool::weighted(0.3)).prop_map(|(a, d)| Act::Disconnect(a, d)),
        1 => (0..2usize).prop_map(Act::SetDefault),
        1 => Just(Act::Status),
        14 => (0..6usize, fails()).prop_map(|(i, f)| Act::Do(i, f)),
        14 => (0..6usize).prop_map(Act::Answer),
        1 => prop_oneof![Just(1u16), Just(130), Just(400), Just(3600)].prop_map(Act::Wait),
        1 => (0..2usize).prop_map(Act::OtherConnects),
        1 => (0..2usize).prop_map(Act::OtherDisconnects),
        1 => (0..2usize).prop_map(Act::UserRevokes),
    ]
}

fn run(shape: Shape, acts: Vec<Act>, fault: Option<Fault>) -> Check {
    let mut w = World::new(shape);
    w.machine.fault = fault;
    for a in acts {
        w.act(a)?;
    }
    w.finish()
}

fn search(cases: u32, fault: Option<Fault>) -> Result<(), String> {
    let config = Config {
        cases,
        failure_persistence: None,
        max_shrink_iters: if fault.is_some() { 0 } else { 20_000 },
        ..Config::default()
    };
    // a machine with a fault is searched on one fixed seed; the real one
    // on a new seed for each run
    let mut runner = match fault {
        Some(_) => {
            TestRunner::new_with_rng(config, TestRng::deterministic_rng(RngAlgorithm::ChaCha))
        }
        None => TestRunner::new(config),
    };
    let shape = any::<(bool, bool, bool)>().prop_map(|(per_token, rotates, old_rows)| Shape {
        per_token,
        rotates,
        old_rows,
    });
    runner
        .run(
            &(shape, prop::collection::vec(act(), 1..90)),
            |(s, acts)| run(s, acts, fault).map_err(TestCaseError::fail),
        )
        .map_err(|e| e.to_string())
}

#[test]
fn every_order_keeps_the_rules() {
    let cases = std::env::var("PROPTEST_CASES")
        .ok()
        .and_then(|n| n.parse().ok())
        .unwrap_or(20_000);
    if let Err(e) = search(cases, None) {
        panic!("{e}");
    }
}

#[test]
fn a_machine_without_one_of_the_rules_fails() {
    // with what the search must say: another message would mean that it
    // found something else
    for (fault, says) in [
        (Fault::LateAnswerCounts, "a request gets its token"),
        (Fault::NoGuard, "a good token is deleted"),
        (Fault::UnreadableIsEmpty, "no store answer"),
        (Fault::FailedWriteIsOk, "connect ok, no row"),
        (Fault::DefaultIgnoresTokens, "the request missed it"),
        (Fault::RevokeAlways, "the host ended"),
        (Fault::CancelOnlyBeforeCode, "was disconnected and holds"),
        (Fault::ExchangeDuringRevoke, "is dead"),
    ] {
        let found = search(40_000, Some(fault)).err().unwrap_or_default();
        let first = found.lines().next().unwrap_or_default();
        assert!(first.contains(says), "{fault:?}: the search says {first:?}");
    }
}

// --- the orders of the review of PR #212 -------------------------------------
//
// Each one is an order of steps that lost a token, kept one, or ended the
// wrong one before the machine. The names say what must hold.

const GOOGLE: Shape = Shape {
    per_token: false,
    rotates: false,
    old_rows: false,
};
const PER_TOKEN: Shape = Shape {
    per_token: true,
    rotates: true,
    old_rows: false,
};

impl World {
    /// Expire the access tokens, ask for one, and hold the exchange.
    fn refresh_held(&mut self, user: usize) {
        self.now += 4000.0;
        self.token(Some(user), false).unwrap();
        self.until(is_exchange);
    }

    /// Approve as `user`, and hold the exchange of the code.
    fn approve_held(&mut self, hint: Option<usize>, client: usize, user: usize) {
        self.connect(hint, false, client).unwrap();
        self.settle().unwrap();
        self.approve(user).unwrap();
        assert!(self.effects.iter().any(is_exchange));
    }

    fn holds(&self, user: usize) -> Option<String> {
        self.row(&slot(USERS[user]))
    }

    fn error_of(&self, call: fn(&Failure) -> bool) -> bool {
        self.replies.values().any(|r| r.as_ref().is_err_and(call))
    }

    fn is_alive(&self, token: &str) -> bool {
        self.minted[token].alive
    }
}

/// RV1, RV1b, RV14.
#[test]
fn a_disconnect_during_the_exchange_of_a_reconnect_ends_the_account() {
    for client in [0, 2] {
        for hint in [None, Some(0)] {
            let mut w = World::new(GOOGLE);
            w.connected(0, 0);
            w.approve_held(hint, client, 0);
            w.disconnect(Some(0), false).unwrap();
            w.settle_but(is_exchange);
            assert_eq!(w.out()["ok"], json!(true));
            w.finish().unwrap();
            assert_eq!(w.holds(0), None);
            assert!(w.error_of(|e| e.kind == "consent_denied"));
        }
    }
}

/// RV2: the rows go before the revoke, so a held revoke deletes nothing;
/// a reconnect waits for it, so the revoke does not end the new token.
#[test]
fn a_reconnect_while_the_revoke_of_a_disconnect_is_held_survives() {
    let mut w = World::new(GOOGLE);
    w.connected(0, 0);
    w.disconnect(Some(0), false).unwrap();
    w.until(is_revoke);
    assert_eq!(w.holds(0), None);
    w.connect(Some(0), false, 0).unwrap();
    w.settle_but(is_revoke);
    w.approve(0).unwrap();
    w.settle_but(is_revoke);
    assert!(w.exchanging.is_empty() && w.holds(0).is_none());
    w.finish().unwrap();
    let t = w.holds(0).expect("connected");
    assert!(w.is_alive(&t));
}

/// RV3, RV3b.
#[test]
fn a_disconnect_while_the_consent_is_written_ends_what_was_stored() {
    for account in [None, Some(0)] {
        let mut w = World::new(GOOGLE);
        w.connect(None, false, 0).unwrap();
        w.settle().unwrap();
        w.approve(0).unwrap();
        w.until(is_write);
        w.disconnect(account, false).unwrap();
        w.finish().unwrap();
        assert_eq!(w.holds(0), None);
        assert!(!w.error_of(|_| true), "both calls say ok");
    }
}

/// RV4: the provider rotates, and the dropped answer holds the only live
/// token.
#[test]
fn the_rotated_token_of_a_late_answer_is_revoked() {
    let mut w = World::new(PER_TOKEN);
    w.connected(0, 0);
    w.refresh_held(0);
    w.perform(0, 0).unwrap();
    w.disconnect(Some(0), false).unwrap();
    while w.answers.len() < 2 {
        w.perform(0, 0).unwrap();
    }
    w.answer(1).unwrap();
    w.finish().unwrap();
    assert!(w.minted.values().all(|m| !m.alive));
    assert!(w.error_of(|e| e.kind == "not_connected"));
}

/// RV5, RV7, RV17, RV20: whatever the late answer is, the request gets
/// the token of the reconnect.
#[test]
fn a_late_answer_gives_the_token_of_the_reconnect() {
    for failure in [0, 1, 2] {
        let mut w = World::new(GOOGLE);
        w.connected(0, 0);
        w.refresh_held(0);
        let late = w.effects.remove(0);
        w.connected(0, 0);
        w.effects.insert(0, late);
        w.perform(0, failure).unwrap();
        w.settle().unwrap();
        assert!(!w.error_of(|_| true), "{:?}", w.replies);
        w.finish().unwrap();
    }
}

/// RV6, RV12, RV21: no store answer, so no delete.
#[test]
fn an_invalid_grant_while_the_store_is_down_deletes_nothing() {
    let mut w = World::new(GOOGLE);
    w.connected(0, 0);
    w.refresh_held(0);
    w.act(Act::UserRevokes(0)).unwrap();
    w.perform(0, 0).unwrap();
    // another device connected the account again meanwhile
    w.act(Act::OtherConnects(0)).unwrap();
    w.answer(0).unwrap();
    w.perform(0, 1).unwrap();
    w.settle().unwrap();
    assert_eq!(w.error(), "store_unavailable");
    let t = w.holds(0).expect("still there");
    assert!(w.is_alive(&t));
    w.finish().unwrap();
}

/// RV8: the outcome of a stored consent does not change.
#[test]
fn a_disconnect_of_another_account_does_not_change_a_stored_consent() {
    let mut w = World::new(GOOGLE);
    w.connected(1, 0);
    w.connect(None, false, 0).unwrap();
    w.settle().unwrap();
    w.approve(0).unwrap();
    w.until(is_write);
    w.disconnect(Some(1), false).unwrap();
    w.finish().unwrap();
    assert!(w.holds(0).is_some() && w.holds(1).is_none());
    assert!(!w.error_of(|_| true));
}

/// RV9: the account of the first slot comes back in the slot of its
/// address, and the request that waited finds it there.
#[test]
fn a_request_follows_the_account_to_its_new_slot() {
    let mut w = World::new(Shape {
        old_rows: true,
        ..GOOGLE
    });
    w.token(None, false).unwrap();
    w.until(is_exchange);
    w.disconnect(Some(0), false).unwrap();
    w.connect(None, false, 0).unwrap();
    w.settle_but(is_exchange);
    w.approve(0).unwrap();
    w.settle().unwrap();
    assert!(w.row(P).is_none() && w.holds(0).is_some());
    w.token(None, false).unwrap();
    assert!(matches!(w.last(), Ok(Answer::Access { .. })));
    w.finish().unwrap();
}

/// RV10.
#[test]
fn a_disconnect_with_no_account_ends_a_consent_that_names_one() {
    let mut w = World::new(GOOGLE);
    w.approve_held(Some(0), 0, 0);
    w.disconnect(None, false).unwrap();
    w.finish().unwrap();
    assert_eq!(w.holds(0), None);
}

/// RV11, RV15: Google's revoke ends every grant of the user, so a token
/// that was never stored is left alone.
#[test]
fn a_cancelled_consent_does_not_end_the_next_connection() {
    let mut w = World::new(GOOGLE);
    w.approve_held(Some(0), 0, 0);
    let first = w.effects.remove(0);
    w.disconnect(Some(0), false).unwrap();
    w.settle().unwrap();
    // it does not hold the one pending consent either
    w.connected(0, 0);
    w.effects.push(first);
    w.finish().unwrap();
    assert!(w.revokes.is_empty());
    let t = w.holds(0).unwrap();
    assert!(w.is_alive(&t));
}

/// RV13: the revoke of the old client waits for nothing and deletes
/// nothing.
#[test]
fn the_revoke_of_a_replaced_client_does_not_touch_a_newer_grant() {
    let mut w = World::new(PER_TOKEN);
    w.connected(0, 1);
    w.connect(Some(0), true, 1).unwrap();
    w.settle().unwrap();
    w.approve(0).unwrap();
    w.settle().unwrap();
    let drafts = grant_key(&slot(USERS[0]), Some("drafts"));
    assert!(w.row(&drafts).is_some());
    w.connect(Some(0), false, 2).unwrap();
    w.settle().unwrap();
    w.approve(0).unwrap();
    w.settle_but(is_revoke);
    assert_eq!(w.out()["ended"], json!(["drafts"]));
    assert_eq!(w.row(&drafts), None);
    w.connect(Some(0), true, 2).unwrap();
    w.settle_but(is_revoke);
    w.approve(0).unwrap();
    w.settle_but(is_revoke);
    w.finish().unwrap();
    assert_eq!(w.revokes.len(), 2);
    let t = w.row(&drafts).unwrap();
    assert!(w.is_alive(&t));
}

/// RV16.
#[test]
fn a_disconnect_of_one_account_keeps_the_consent_of_another() {
    let mut w = World::new(GOOGLE);
    w.connected(1, 0);
    w.approve_held(None, 0, 0);
    w.disconnect(Some(1), false).unwrap();
    w.finish().unwrap();
    assert!(w.holds(0).is_some() && w.holds(1).is_none());
}

/// RV18, RV18b: the retry ends what is left.
#[test]
fn a_disconnect_that_failed_part_way_can_be_repeated() {
    for failure in [2, 3, 4] {
        let mut w = World::new(GOOGLE);
        w.connected(0, 1);
        w.connect(Some(0), true, 1).unwrap();
        w.settle().unwrap();
        w.approve(0).unwrap();
        w.settle().unwrap();
        w.disconnect(None, false).unwrap();
        w.until(is_write);
        w.perform(0, failure).unwrap();
        w.settle().unwrap();
        assert_eq!(w.error(), "disconnect_failed");
        w.disconnect(None, false).unwrap();
        w.finish().unwrap();
        assert_eq!(w.out()["ok"], json!(true));
        let left: Vec<&String> = w.rows.meta.keys().chain(w.rows.values.keys()).collect();
        assert_eq!(left, [&format!("{P}.client_id")]);
    }
}

/// RV19.
#[test]
fn every_token_is_revoked_also_after_one_failed() {
    let mut w = World::new(PER_TOKEN);
    w.connected(0, 0);
    w.connect(Some(0), true, 0).unwrap();
    w.settle().unwrap();
    w.approve(0).unwrap();
    w.settle().unwrap();
    w.disconnect(Some(0), false).unwrap();
    w.until(is_revoke);
    w.perform(0, 1).unwrap();
    w.settle().unwrap();
    assert_eq!(w.revokes.len(), 1);
    assert_eq!(w.out()["revoked"], json!(false));
}

/// RV22: the default account lost its token.
#[test]
fn a_dead_default_does_not_shadow_a_new_account() {
    let mut w = World::new(GOOGLE);
    w.connected(0, 0);
    w.act(Act::UserRevokes(0)).unwrap();
    w.refresh_held(0);
    w.settle().unwrap();
    assert_eq!(w.error(), "oauth_reconsent_required");
    w.connected(1, 0);
    w.token(None, false).unwrap();
    assert!(matches!(w.last(), Ok(Answer::Access { account, .. }) if account.is_named(USERS[1])));
    w.finish().unwrap();
}

/// RV23.
#[test]
fn an_account_of_another_device_is_found_without_a_restart() {
    let mut w = World::new(GOOGLE);
    w.act(Act::OtherConnects(0)).unwrap();
    w.disconnect(None, false).unwrap();
    w.settle().unwrap();
    assert_eq!(w.out()["account"], json!(USERS[0]));
    assert_eq!(w.holds(0), None);
}

/// A consent whose rows could not be written is not connected.
#[test]
fn a_consent_that_is_not_stored_fails() {
    for failure in [2, 3, 4] {
        let mut w = World::new(GOOGLE);
        w.connect(None, false, 1).unwrap();
        w.settle().unwrap();
        w.approve(0).unwrap();
        w.until(is_write);
        w.perform(0, failure).unwrap();
        w.settle().unwrap();
        assert_eq!(w.error(), "store_unavailable");
        assert_eq!(w.holds(0), None);
        w.finish().unwrap();
    }
}

/// A caller stops to wait; the consent goes on, and ends with its window.
#[test]
fn a_consent_outlives_its_caller_until_its_window_closes() {
    let mut w = World::new(GOOGLE);
    w.connect(None, false, 0).unwrap();
    w.settle().unwrap();
    w.act(Act::Wait(130)).unwrap();
    assert_eq!(w.error(), "consent_timeout");
    w.act(Act::Status).unwrap();
    w.settle().unwrap();
    assert_eq!(w.out()["pending"], json!(true));
    w.act(Act::Wait(200)).unwrap();
    assert!(w.windows.is_empty());
    w.act(Act::Status).unwrap();
    w.settle().unwrap();
    assert_eq!(w.out()["pending"], json!(false));
}
