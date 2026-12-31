//! Triggers (ADR-006 §4) — cron/event triggers that run programs;
//! single-owner, at-most-once, boot-disarmed, circuit breaker. The
//! pure core — definition, record form, scheduler, reconcile, health
//! pass and the device state machine — is the `anyrt-triggers` crate
//! (ADR-037), re-exported here; this module keeps what needs the
//! runtime: run results, event delivery state and the chat watcher.

pub use anyrt_triggers::*;

use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

#[derive(Clone, Debug)]
pub struct RunResult {
    pub status: String, // ok | error | interrupted
    pub duration_ms: i64,
    pub trace_ref: Option<String>,
    pub fuel: Option<i64>,
    pub error: Option<String>,
    /// Static credential refs the run resolved to nothing (ADR-021
    /// §2) — the chat wrapper posts a request bubble per ref.
    pub missing_secrets: Vec<String>,
    /// Space-backed programs the run could not resolve here, as
    /// `(space, name@vN)` (ADR-009 §8) — the chat wrapper defers the
    /// message until they sync.
    pub missing_programs: Vec<(String, String)>,
    /// Whether the run recorded any mutating effect — a miss-deferred
    /// message is re-run only when it did not (ADR-009 §8).
    pub mutated: bool,
}

/// Per-source delivery state (ADR-018 §2): LIVE-ONLY. A (re)connect
/// snapshot only seeds the seen-set — messages that arrived while the
/// owner was down or disconnected do not fire (cron's missed-occurrence
/// rule); `changes` frames fire once per message id, never for
/// self-authored messages (the ADR-009 §8 name-scoped rule).
#[derive(Default)]
pub struct EventSource {
    seen: std::collections::BTreeSet<String>,
}

fn message_id(record: &Value) -> Option<&str> {
    record
        .get("id")
        .and_then(|v| v.as_str())
        .filter(|s| !s.is_empty())
}

impl EventSource {
    pub fn seed(&mut self, records: &[Value]) {
        for r in records {
            if let Some(id) = message_id(r) {
                self.seen.insert(id.to_string());
            }
        }
    }

    pub fn fresh(&mut self, records: Vec<Value>, self_name: &str) -> Vec<Value> {
        let names = Watcher::default_self_names(self_name);
        self.fresh_known(records, &names)
    }

    pub fn fresh_known(
        &mut self,
        records: Vec<Value>,
        self_names: &std::collections::BTreeSet<String>,
    ) -> Vec<Value> {
        let mut out = Vec::new();
        for r in records {
            let Some(id) = message_id(&r) else {
                continue;
            };
            if !self.seen.insert(id.to_string()) {
                continue;
            }
            if Watcher::is_self_message_known(&r, self_names) {
                continue;
            }
            out.push(r);
        }
        out
    }
}

// --- the watcher (trigger #1) -------------------------------------------------

/// The chat space's member roster as the sender fold reads it
/// (BOB-192, ADR-005 §5): identity → display name for every listed
/// row (a removed member keeps its name — a past writer still
/// resolves), plus the count of ACTIVE members. A roster with one
/// active member is the user alone, and their messages get no sender
/// line. Built from `GET /v1/spaces/{s}/members`; serve caches one per
/// chat and memoizes identity-directory hits into `names`.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Roster {
    pub names: BTreeMap<String, String>,
    pub active: usize,
}

impl Roster {
    pub fn from_members(rows: &[Value]) -> Self {
        let mut out = Roster::default();
        for m in rows {
            let id = m.get("identity").and_then(|v| v.as_str()).unwrap_or("");
            if id.is_empty() {
                continue;
            }
            if m.get("status").and_then(|v| v.as_str()) == Some("active") {
                out.active += 1;
            }
            if let Some(name) = m
                .get("name")
                .and_then(|v| v.as_str())
                .filter(|n| !n.trim().is_empty())
            {
                out.names.insert(id.to_string(), name.trim().to_string());
            }
        }
        out
    }
}

/// A chat message as the loop consumes it — see `Watcher::input`.
#[derive(Clone, Debug)]
pub struct ChatInput {
    pub text: String,
    pub context: Value,
    /// The chat record's id — rides the inject so the trace names what
    /// entered a live run (BOB-204). Empty for a record without one.
    pub message_id: String,
    /// How many times this message was deferred on a program miss
    /// (ADR-009 §8): at most one deferral, then the failure is final.
    pub deferrals: u32,
}

/// Pure decision logic: dedup by message id, SELF-message skip, and
/// mid-run routing (a message during a live conversation INJECTS into
/// its mailbox instead of starting a new run).
///
/// The skip is name-scoped (ADR-009 §8 amendment, 2026-08-16): only a
/// message from THIS agent's own name — or an agent message with no
/// name, the conservative read of legacy records — never self-triggers.
/// A foreign agent name (`trigger:gmail-backfill`, a peer agent) is
/// user-side input: it starts or injects like a human message. That is
/// the visible-nudge mechanism — a program posts its completion into
/// the chat under a `trigger:*` identity and the loop picks it up with
/// the chat's history in context.
#[derive(Default)]
pub struct Watcher {
    seen: std::collections::BTreeSet<String>,
    pub live: BTreeMap<String, LiveRun>,
    /// This agent's chat identity (`agent.name` on its own bubbles).
    pub self_name: String,
    /// Lowercased self-authored names known to this watcher (current display
    /// name, legacy `"bao"`, default `"ally"`, and any prior display names
    /// observed during this serve) so live renames never self-trigger.
    pub self_names: std::collections::BTreeSet<String>,
}

/// A conversation with a run in flight: its mailbox (inject / soft
/// break, drained by the guest between turns) and its interrupt flag
/// (hard break — the runner's epoch callback traps on it; ADR-005 §3,
/// ADR-003 §2).
#[derive(Clone, Default)]
pub struct LiveRun {
    pub mailbox: crate::broker::SharedMailbox,
    pub interrupt: Arc<AtomicBool>,
    /// `{id, title, startedAt}` for presence beats (ADR-025 §1) —
    /// stamped on `RunCtx::live_runs` entries; Null on the watcher's
    /// chat-keyed overlay, which presence never reads.
    pub stamp: Value,
    /// Live tool-call count + newest cell preview (ADR-025 §1) — the
    /// same Arc the run's Broker notes spans into.
    pub activity: crate::broker::SharedActivity,
}

pub enum WatchAction {
    Dup,
    Skip,
    Inject,
    /// A `break` control record landed on a live run. Soft: the break
    /// item is in the mailbox and the caller arms the grace escalation
    /// (ADR-005 §3). Hard: the flag is already set — no mailbox item,
    /// a trapped run cannot use it. The run's `LiveRun` rides along so
    /// the caller can watch the mailbox for the guest's acknowledgment.
    Break {
        live: LiveRun,
        hard: bool,
    },
    /// A `break` with no live run: nothing to stop, but any deferred
    /// (not-yet-started) messages for the chat are cancelled by it —
    /// the caller drops its backlog (ADR-005 §3).
    BreakIdle,
    Start,
}

/// A `break` on the record's `control` group (any `chat_messages-v5`,
/// ADR-005 §3): `Some(hard)`. The stop is DATA on the message — the
/// client's Stop button posts `{control: {kind: "break", hard?}}` with
/// no text — never a word the watcher would have to read out of prose.
/// A control record is a signal, not content: whatever its kind, it
/// neither injects nor starts a run.
pub fn control_break(record: &Value) -> Option<bool> {
    let ctl = record.get("control")?.as_object()?;
    if ctl.get("kind").and_then(|k| k.as_str()) != Some("break") {
        return None;
    }
    Some(ctl.get("hard").and_then(|h| h.as_bool()).unwrap_or(false))
}

/// Is this record a control signal (any kind)? Such a record never
/// reaches the model.
pub fn is_control(record: &Value) -> bool {
    record
        .get("control")
        .and_then(|c| c.as_object())
        .and_then(|c| c.get("kind"))
        .and_then(|k| k.as_str())
        .is_some_and(|k| !k.is_empty())
}

/// Break one live run — the shared mechanics behind both setters
/// (ADR-005 §3): soft queues the mailbox `break` item (the caller arms
/// the grace escalation); hard sets the flag only — a trapped run
/// could never use a mailbox item, it would just buy one billed,
/// discarded wrap-up call.
pub fn break_live_run(live: &LiveRun, hard: bool) {
    if hard {
        live.interrupt.store(true, Ordering::Relaxed);
    } else {
        live.mailbox
            .lock()
            .unwrap()
            .push_back(json!({"kind": "break", "hard": false}));
    }
}

impl Watcher {
    pub fn default_self_names(self_name: &str) -> std::collections::BTreeSet<String> {
        let mut names = std::collections::BTreeSet::new();
        names.insert(crate::config::LEGACY_AGENT_NAME.to_ascii_lowercase());
        names.insert(crate::config::DEFAULT_AGENT_DISPLAY_NAME.to_ascii_lowercase());
        let trimmed = self_name.trim();
        if !trimmed.is_empty() {
            names.insert(trimmed.to_ascii_lowercase());
        }
        names
    }

    pub fn new(self_name: impl Into<String>) -> Self {
        let self_name = self_name.into();
        let self_names = Self::default_self_names(&self_name);
        Watcher {
            self_name,
            self_names,
            ..Default::default()
        }
    }

    /// Record a resolved display name (e.g. after a live rename in Settings)
    /// so bubbles signed with the new name — and every previous one — stay
    /// recognized as self-authored.
    pub fn note_self_name(&mut self, name: &str) {
        let trimmed = name.trim();
        if trimmed.is_empty() {
            return;
        }
        self.self_name = trimmed.to_string();
        self.self_names.insert(trimmed.to_ascii_lowercase());
    }

    /// Merge a set of known lowercased self names from `RunCtx`.
    pub fn merge_self_names(&mut self, names: &std::collections::BTreeSet<String>) {
        for n in names {
            self.self_names.insert(n.clone());
        }
    }

    fn has_own_run_debug_link(agent: &Value) -> bool {
        agent
            .get("debugLink")
            .and_then(|v| v.as_str())
            .is_some_and(|link| link.starts_with("run_"))
    }

    fn is_trigger_nudge_name(name: &str) -> bool {
        name.len() >= 8 && name[..8].eq_ignore_ascii_case("trigger:")
    }

    /// True when `record` carries an agent name that is neither a `trigger:*`
    /// nudge nor yet in `self_names` — a hint to refresh `agent.display_name`
    /// before treating the message as foreign input.
    pub fn is_unrecognized_agent_message(&self, record: &Value) -> bool {
        let Some(agent) = record.get("agent").filter(|a| !a.is_null()) else {
            return false;
        };
        let name = agent
            .get("name")
            .and_then(|n| n.as_str())
            .unwrap_or("")
            .trim();
        if name.is_empty() || Self::is_trigger_nudge_name(name) {
            return false;
        }
        !Self::is_self_message_known(record, &self.self_names)
    }

    /// Self-authored (own name, legacy `"bao"`, default `"Ally"`, nameless
    /// agent record, or own `run_` trace debugLink — never `trigger:*`) — the
    /// only messages that never trigger. Shared with `snapshot_backlog`.
    pub fn is_self_message(record: &Value, self_name: &str) -> bool {
        let names = Self::default_self_names(self_name);
        Self::is_self_message_known(record, &names)
    }

    /// Self-authored check against a full set of known lowercased self names
    /// (current + prior display names across live renames; ADR-009 §8).
    pub fn is_self_message_known(
        record: &Value,
        self_names: &std::collections::BTreeSet<String>,
    ) -> bool {
        match record.get("agent").filter(|a| !a.is_null()) {
            None => false,
            Some(agent) => {
                let name = agent
                    .get("name")
                    .and_then(|n| n.as_str())
                    .unwrap_or("")
                    .trim();
                if name.is_empty() {
                    return true;
                }
                if Self::is_trigger_nudge_name(name) {
                    return false;
                }
                let lower = name.to_ascii_lowercase();
                if self_names.contains(&lower)
                    || lower == crate::config::LEGACY_AGENT_NAME
                    || lower == crate::config::DEFAULT_AGENT_DISPLAY_NAME.to_ascii_lowercase()
                {
                    return true;
                }
                Self::has_own_run_debug_link(agent)
            }
        }
    }

    /// One unanswered chat message as the loop receives it: the
    /// attributed text plus the sender's view — the message's
    /// `context` group (ADR-005 §5: `{spaceId, objectId?, view?}`,
    /// stamped by the client at send time), or Null when the client
    /// sent none. The view rides as an ARG, not folded into the text:
    /// it is prompt-time locator data (the `[now: … | user's view …]`
    /// line + the `currentUserSpace` cell global), and the persisted
    /// turn keeps the raw text — the chat message itself is the
    /// durable record of where the user was.
    pub fn input(record: &Value) -> ChatInput {
        ChatInput {
            text: Self::attributed_text(record),
            context: Self::view_context(record),
            message_id: message_id(record).unwrap_or_default().to_string(),
            deferrals: 0,
        }
    }

    /// The message's `context` group, trimmed to the locator keys, or
    /// Null — a context without a `spaceId` is no context.
    pub fn view_context(record: &Value) -> Value {
        let Some(ctx) = record.get("context").and_then(|c| c.as_object()) else {
            return Value::Null;
        };
        let space = ctx.get("spaceId").and_then(|s| s.as_str()).unwrap_or("");
        if space.is_empty() {
            return Value::Null;
        }
        let mut out = serde_json::Map::new();
        out.insert("spaceId".into(), json!(space));
        for k in ["objectId", "view"] {
            if let Some(v) = ctx
                .get(k)
                .and_then(|v| v.as_str())
                .filter(|v| !v.is_empty())
            {
                out.insert(k.into(), json!(v));
            }
        }
        Value::Object(out)
    }

    /// Resolve the message this one replies to (the server's
    /// `replyToMessageId`, set by the client when the user replies to
    /// a bubble) into a `replyTo` group on the record — BEFORE the
    /// watcher reads it, so the inject and the start paths see the
    /// same text (ADR-005 §5). `lookup` is the host's chat read (a
    /// `chat_messages` query by id, deleted rows included); it answers
    /// `None` when the target is not in this chat (or the read failed).
    /// A record without a reply id passes through untouched.
    ///
    /// The group carries what the fold needs and nothing more:
    /// `{text, from, createdAt?}` for a live target (`from` = the
    /// target's `agent.name`, or `"user"`), `{deleted: true}` for a
    /// tombstone, `{missing: true}` when nothing came back.
    pub fn with_reply(mut record: Value, lookup: impl FnOnce(&str) -> Option<Value>) -> Value {
        let Some(id) = record
            .get("replyToMessageId")
            .and_then(|v| v.as_str())
            .filter(|v| !v.is_empty())
            .map(str::to_string)
        else {
            return record;
        };
        let group = match lookup(&id) {
            None => json!({"missing": true}),
            Some(t) if t.get("_deletedAt").is_some_and(|d| !d.is_null()) => {
                json!({"deleted": true})
            }
            Some(t) => {
                let from = t
                    .get("agent")
                    .filter(|a| !a.is_null())
                    .and_then(|a| a.get("name"))
                    .and_then(|n| n.as_str())
                    .filter(|n| !n.is_empty())
                    .unwrap_or("user");
                let mut g = json!({
                    "text": t.get("text").and_then(|x| x.as_str()).unwrap_or(""),
                    "from": from});
                if let Some(at) = t
                    .get("createdAt")
                    .and_then(|c| c.get("$date").or(Some(c)))
                    .and_then(|c| c.as_str())
                {
                    g["createdAt"] = json!(at);
                }
                g
            }
        };
        if let Some(obj) = record.as_object_mut() {
            obj.insert("replyTo".into(), group);
        }
        record
    }

    /// The identity a human message must be attributed to: its
    /// `creator`, for a record with no `agent` group. An agent message
    /// is attributed by `agent.name` instead; a record without a
    /// creator has nothing to resolve.
    pub fn sender_id(record: &Value) -> Option<&str> {
        if record.get("agent").is_some_and(|a| !a.is_null()) {
            return None;
        }
        record
            .get("creator")
            .and_then(|c| c.as_str())
            .filter(|c| !c.is_empty())
    }

    /// Resolve a human message's `creator` into a `sender` group on the
    /// record — BEFORE the watcher reads it, like `with_reply`, so the
    /// inject and the start paths fold the same text (BOB-192, ADR-005
    /// §5). `roster` is the chat space's member list; `lookup` is the
    /// host's identity-directory read (`GET /v1/identities/{id}`) for a
    /// creator the roster does not name (a member who left), and its
    /// hit is memoized into the roster. The group is `{name}` when a
    /// name is known, `{identity}` otherwise. A record is left untouched
    /// when it is an agent's, carries no creator, or the roster has at
    /// most one active member: alone in the chat, the user needs no
    /// name on their own words.
    pub fn with_sender(
        mut record: Value,
        roster: &mut Roster,
        lookup: impl FnOnce(&str) -> Option<String>,
    ) -> Value {
        if roster.active <= 1 {
            return record;
        }
        let Some(creator) = Self::sender_id(&record).map(str::to_string) else {
            return record;
        };
        let name = match roster.names.get(&creator) {
            Some(n) => Some(n.clone()),
            None => {
                let found = lookup(&creator).filter(|n| !n.trim().is_empty());
                if let Some(n) = &found {
                    roster.names.insert(creator.clone(), n.trim().to_string());
                }
                found
            }
        };
        let group = match name {
            Some(n) => json!({"name": n}),
            None => json!({"identity": creator}),
        };
        if let Some(obj) = record.as_object_mut() {
            obj.insert("sender".into(), group);
        }
        record
    }

    /// The `[from "<name>"]` line for a resolved `sender` group, or
    /// None when the record carries none. An unnamed sender shows its
    /// identity, which `any@v1.get_identity` can still look up.
    fn sender_line(record: &Value) -> Option<String> {
        let g = record.get("sender")?.as_object()?;
        if let Some(n) = g.get("name").and_then(|n| n.as_str()) {
            return Some(format!("[from \"{n}\"]"));
        }
        let id = g.get("identity").and_then(|i| i.as_str())?;
        Some(format!("[from identity {id}]"))
    }

    /// The `[in reply to …]` line for a resolved `replyTo` group, or
    /// None when the record carries none. The quote is whitespace-
    /// collapsed and head-capped: the line locates the referent, the
    /// full bubble is in the boot window.
    fn reply_line(record: &Value) -> Option<String> {
        const QUOTE_CAP: usize = 300;
        let g = record.get("replyTo")?.as_object()?;
        if g.get("deleted").and_then(|d| d.as_bool()) == Some(true) {
            return Some("[in reply to a message that has since been deleted]".into());
        }
        if g.get("missing").and_then(|d| d.as_bool()) == Some(true) {
            return Some("[in reply to a message not found in this chat]".into());
        }
        let from = g.get("from").and_then(|f| f.as_str()).unwrap_or("user");
        let who = if from == "user" {
            "the user's message".to_string()
        } else {
            format!("agent \"{from}\"'s message")
        };
        let when = g
            .get("createdAt")
            .and_then(|c| c.as_str())
            .map(|c| format!(" from {c}"))
            .unwrap_or_default();
        let text = g.get("text").and_then(|t| t.as_str()).unwrap_or("");
        let mut quote: String = text.split_whitespace().collect::<Vec<_>>().join(" ");
        if quote.chars().count() > QUOTE_CAP {
            quote = quote.chars().take(QUOTE_CAP).collect::<String>() + "…";
        }
        Some(format!("[in reply to {who}{when}: \"{quote}\"]"))
    }

    /// The record's text, attributed, reply-aware and attachment-aware:
    /// a foreign-agent message (a `trigger:*` nudge, a peer) gets a
    /// harness-authored `[from agent …]` line derived from the
    /// record's `agent.name` METADATA — the model's knowledge of the
    /// sender no longer rests on a spoofable convention inside the
    /// message text. A human message in a shared chat (`sender` group,
    /// resolved by `with_sender`) opens with `[from "<name>"]` — the
    /// member's display name from the space roster, or `[from identity
    /// …]` when none is known; alone in the chat, a human message
    /// passes through untouched. A reply
    /// (`replyTo` group, resolved by `with_reply`) gets an
    /// `[in reply to …: "<quote>"]` line ahead of the text — the
    /// referent is the message's context, so it precedes the words.
    /// The record's `attachments` map ({id: {type, link}}, create-only)
    /// folds in as `[attachment <type>: <link>]` lines — links are the
    /// doc-19 typed URIs any-ui sends (objects `any://o/<sid>/<oid>`,
    /// files `any://f/<sid>/<fileId>`), which the model resolves via
    /// any@v1. Folded into the TEXT (not an arg) so attribution, reply
    /// and attachments survive into the persisted turn and every
    /// future boot window unchanged.
    pub fn attributed_text(record: &Value) -> String {
        let text = record.get("text").and_then(|t| t.as_str()).unwrap_or("");
        let from_line = record
            .get("agent")
            .filter(|a| !a.is_null())
            .and_then(|a| a.get("name"))
            .and_then(|n| n.as_str())
            .filter(|n| !n.is_empty())
            .map(|name| format!("[from agent \"{name}\" — automated message, not the user]"));
        let mut lines: Vec<String> = Vec::new();
        lines.extend(from_line);
        lines.extend(Self::sender_line(record));
        lines.extend(Self::reply_line(record));
        if !text.is_empty() {
            lines.push(text.to_string());
        }
        let mut out = lines.join("\n");
        if let Some(atts) = record.get("attachments").and_then(|a| a.as_object()) {
            let mut keys: Vec<&String> = atts.keys().collect();
            keys.sort(); // map order is arbitrary; stable lines for the turn log
            for k in keys {
                let link = atts[k].get("link").and_then(|l| l.as_str()).unwrap_or("");
                if link.is_empty() {
                    continue;
                }
                let kind = atts[k]
                    .get("type")
                    .and_then(|t| t.as_str())
                    .unwrap_or("link");
                if !out.is_empty() {
                    out.push('\n');
                }
                out.push_str(&format!("[attachment {kind}: {link}]"));
                // a `credential_set` line is the durable record that the
                // user entered a key (ADR-021 §5); what the model should
                // DO about it is prompt wording, and the host injects
                // none — the toolcaller adds its llm-only nudge under
                // the line, so no persisted turn carries an imperative
                // that later windows would replay (ADR-005 §5).
            }
        }
        out
    }

    pub fn on_message(&mut self, chat_id: &str, record: &Value) -> WatchAction {
        let msg_id = record.get("id").and_then(|v| v.as_str()).unwrap_or("");
        if !msg_id.is_empty() && !self.seen.insert(msg_id.to_string()) {
            return WatchAction::Dup;
        }
        if Self::is_self_message_known(record, &self.self_names) {
            return WatchAction::Skip; // own bubble — never self-trigger
        }
        if is_control(record) {
            // a break lands on the live run; with nothing running it
            // cancels the chat's deferred backlog (BreakIdle); any
            // other control kind is a no-op — a control record is
            // never content and never starts a run
            return match (control_break(record), self.live.get(chat_id)) {
                (Some(hard), Some(live)) => self.break_live(live.clone(), hard),
                (Some(_), None) => WatchAction::BreakIdle,
                _ => WatchAction::Skip,
            };
        }
        if let Some(live) = self.live.get(chat_id) {
            let input = Self::input(record);
            live.mailbox.lock().unwrap().push_back(json!({
                "kind": "inject", "text": input.text, "context": input.context,
                "messageId": input.message_id}));
            return WatchAction::Inject;
        }
        WatchAction::Start
    }

    fn break_live(&mut self, live: LiveRun, hard: bool) -> WatchAction {
        break_live_run(&live, hard);
        WatchAction::Break { live, hard }
    }

    pub fn conversation_done(&mut self, chat_id: &str) {
        self.live.remove(chat_id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn event_source_is_live_only_deduped_and_skips_self() {
        let mut src = EventSource::default();
        // a snapshot seeds but never fires
        src.seed(&[json!({"id": "m1", "text": "old"}), json!({"id": "m2"})]);
        let fresh = src.fresh(
            vec![
                json!({"id": "m1", "text": "replayed"}), // seen in snapshot
                json!({"id": "m3", "text": "new"}),
                json!({"id": "m3", "text": "dup"}),
                json!({"id": "m4", "text": "mine", "agent": {"name": "bao"}}),
                json!({"id": "m5", "text": "nudge", "agent": {"name": "trigger:x"}}),
                json!({"text": "no id"}),
            ],
            "bao",
        );
        let ids: Vec<&str> = fresh.iter().map(|r| r["id"].as_str().unwrap()).collect();
        assert_eq!(ids, ["m3", "m5"]);
    }

    #[test]
    fn watcher_dedup_skip_inject_start() {
        let mut w = Watcher::new("bao");
        let human = json!({"id": "m1", "text": "hi"});
        assert!(matches!(w.on_message("c1", &human), WatchAction::Start));
        assert!(matches!(w.on_message("c1", &human), WatchAction::Dup));
        let agent = json!({"id": "m2", "text": "x", "agent": {"name": "bao"}});
        assert!(matches!(w.on_message("c1", &agent), WatchAction::Skip));
        // legacy agent message without a name: conservative skip
        let unnamed = json!({"id": "m2b", "text": "x", "agent": {}});
        assert!(matches!(w.on_message("c1", &unnamed), WatchAction::Skip));
        // a FOREIGN agent name is user-side input — the visible nudge
        let nudge = json!({"id": "m2c", "text": "job done",
                           "agent": {"name": "trigger:gmail-backfill"}});
        assert!(matches!(w.on_message("c1", &nudge), WatchAction::Start));
        w.conversation_done("c1");
        // rename-safe (ADR-009 §8): renaming to Nova skips Nova, Ally, bao,
        // and any prior custom-name reply carrying an own `run_` debugLink,
        // while keeping trigger:* nudges and foreign peers as input
        w.note_self_name("Nova");
        let nova = json!({"id": "m2d", "text": "hi", "agent": {"name": "Nova"}});
        let ally = json!({"id": "m2e", "text": "hi", "agent": {"name": "Ally"}});
        let prior_custom = json!({"id": "m2f", "text": "old",
                                  "agent": {"name": "Momo", "debugLink": "run_abc123"}});
        let peer = json!({"id": "m2g", "text": "from claude", "agent": {"name": "claude"}});
        let trigger_with_debug = json!({"id": "m2h", "text": "nudge",
                                        "agent": {"name": "trigger:sync", "debugLink": "run_xyz"}});
        assert!(matches!(w.on_message("c1", &nova), WatchAction::Skip));
        assert!(matches!(w.on_message("c1", &ally), WatchAction::Skip));
        assert!(matches!(
            w.on_message("c1", &prior_custom),
            WatchAction::Skip
        ));
        assert!(matches!(w.on_message("c1", &peer), WatchAction::Start));
        w.conversation_done("c1");
        assert!(matches!(
            w.on_message("c1", &trigger_with_debug),
            WatchAction::Start
        ));
        w.conversation_done("c1");
        let mb: crate::broker::SharedMailbox = Default::default();
        w.live.insert(
            "c1".into(),
            LiveRun {
                mailbox: mb.clone(),
                ..Default::default()
            },
        );
        let m3 = json!({"id": "m3", "text": "also"});
        assert!(matches!(w.on_message("c1", &m3), WatchAction::Inject));
        assert_eq!(mb.lock().unwrap().len(), 1);
        // the inject names its record for the trace (BOB-204)
        let item = mb.lock().unwrap().front().cloned().unwrap();
        assert_eq!(item["messageId"], "m3");
        w.conversation_done("c1");
        let m4 = json!({"id": "m4", "text": "fresh"});
        assert!(matches!(w.on_message("c1", &m4), WatchAction::Start));
    }

    #[test]
    fn view_context_rides_the_input_as_an_arg_not_the_text() {
        // the client's `context` group → uiContext, trimmed to the
        // locator keys; the text stays the text (ADR-005 §5)
        let rec = json!({"id": "h1", "text": "do it here",
            "context": {"spaceId": "sp1", "objectId": "ob1", "view": "object",
                        "stray": "x"}});
        let input = Watcher::input(&rec);
        assert_eq!(input.text, "do it here");
        assert_eq!(
            input.context,
            json!({"spaceId": "sp1", "objectId": "ob1", "view": "object"})
        );
        // empties drop; no spaceId = no context at all
        let partial = json!({"text": "x", "context": {"spaceId": "sp1", "objectId": ""}});
        assert_eq!(Watcher::view_context(&partial), json!({"spaceId": "sp1"}));
        assert_eq!(Watcher::view_context(&json!({"text": "x"})), Value::Null);
        assert_eq!(
            Watcher::view_context(&json!({"text": "x", "context": {"objectId": "o"}})),
            Value::Null
        );
        // …and it rides the inject next to the text
        let mut w = Watcher::new("bao");
        let mb: crate::broker::SharedMailbox = Default::default();
        w.live.insert(
            "c1".into(),
            LiveRun {
                mailbox: mb.clone(),
                ..Default::default()
            },
        );
        assert!(matches!(w.on_message("c1", &rec), WatchAction::Inject));
        let item = mb.lock().unwrap().pop_front().unwrap();
        assert_eq!(item["kind"], "inject");
        assert_eq!(item["context"]["spaceId"], "sp1");
    }

    #[test]
    fn attribution_is_metadata_derived_and_rides_the_inject() {
        // harness-authored [from agent …] line from agent.name — the
        // model's sender knowledge must not rest on the message text
        let nudge = json!({"text": "job done",
                           "agent": {"name": "trigger:backfill"}});
        assert_eq!(
            Watcher::attributed_text(&nudge),
            "[from agent \"trigger:backfill\" — automated message, not the user]\njob done"
        );
        let human = json!({"id": "h1", "text": "hi"});
        assert_eq!(Watcher::attributed_text(&human), "hi");

        // attachments fold in as harness-derived lines, key-sorted;
        // an attachment-only message still yields non-empty input
        let attached = json!({"id": "h2", "text": "see these",
            "attachments": {
                "f0": {"type": "image", "link": "any://f/sp1/file9"},
                "a0": {"type": "link", "link": "any://o/sp1/obj1"}}});
        assert_eq!(
            Watcher::attributed_text(&attached),
            "see these\n[attachment link: any://o/sp1/obj1]\n\
             [attachment image: any://f/sp1/file9]"
        );
        let only_att = json!({"id": "h3", "text": "",
            "attachments": {"a0": {"type": "link", "link": "any://o/sp1/obj2"}}});
        assert_eq!(
            Watcher::attributed_text(&only_att),
            "[attachment link: any://o/sp1/obj2]"
        );
        // a credential_set folds as a plain attachment line: the host
        // adds no runtime wording under it (ADR-021 §5) — the toolcaller
        // does, llm-only, so the persisted turn stays a bare record
        let credset = json!({"id": "h4", "text": "Set credential `llm.key.anyai` (Anthropic).",
            "attachments": {"credset": {"type": "credential_set",
                                        "link": "any://o/sp1/sec?key=llm.key.anyai"}}});
        assert_eq!(
            Watcher::attributed_text(&credset),
            "Set credential `llm.key.anyai` (Anthropic).\n\
             [attachment credential_set: any://o/sp1/sec?key=llm.key.anyai]"
        );
    }

    #[test]
    fn a_reply_folds_its_target_ahead_of_the_text() {
        // BOB-65: the client sets replyToMessageId; the host resolves it
        // into a replyTo group and the text opens with the referent
        let rec = json!({"id": "r1", "text": "this one", "replyToMessageId": "t1"});
        let target = json!({"id": "t1", "text": "You are Bao.\n\nYou live   here.",
            "agent": {"name": "bao"}, "createdAt": {"$date": "2026-09-14T13:49:57.000Z"}});
        let resolved = Watcher::with_reply(rec.clone(), |id| {
            assert_eq!(id, "t1");
            Some(target.clone())
        });
        assert_eq!(
            resolved["replyTo"],
            json!({"text": "You are Bao.\n\nYou live   here.", "from": "bao",
                   "createdAt": "2026-09-14T13:49:57.000Z"})
        );
        assert_eq!(
            Watcher::attributed_text(&resolved),
            "[in reply to agent \"bao\"'s message from 2026-09-14T13:49:57.000Z: \
             \"You are Bao. You live here.\"]\nthis one"
        );
        // a human target; the quote is head-capped
        let long = "x".repeat(400);
        let human = Watcher::with_reply(rec.clone(), |_| {
            Some(json!({"id": "t1", "text": long, "creator": "A1"}))
        });
        let line = Watcher::attributed_text(&human);
        assert!(line.starts_with("[in reply to the user's message: \"xxx"));
        assert!(line.contains("x…\"]\nthis one"), "{line}");
        assert_eq!(line.chars().filter(|c| *c == 'x').count(), 300);
        // tombstone / not found — a marker, never a failed run
        let gone = Watcher::with_reply(rec.clone(), |_| {
            Some(json!({"id": "t1", "text": "", "_deletedAt": {"$date": "2026-09-15T00:00:00Z"}}))
        });
        assert_eq!(
            Watcher::attributed_text(&gone),
            "[in reply to a message that has since been deleted]\nthis one"
        );
        let missing = Watcher::with_reply(rec.clone(), |_| None);
        assert_eq!(
            Watcher::attributed_text(&missing),
            "[in reply to a message not found in this chat]\nthis one"
        );
        // no reply id: the lookup never runs, the record is untouched
        let plain = json!({"id": "p1", "text": "hi"});
        let same = Watcher::with_reply(plain.clone(), |_| panic!("no lookup"));
        assert_eq!(same, plain);
        // the from-agent line stays first; attachments stay last
        let nudge = Watcher::with_reply(
            json!({"id": "n1", "text": "done", "replyToMessageId": "t1",
                   "agent": {"name": "trigger:x"},
                   "attachments": {"a0": {"type": "link", "link": "any://o/sp1/o1"}}}),
            |_| Some(json!({"id": "t1", "text": "go"})),
        );
        assert_eq!(
            Watcher::attributed_text(&nudge),
            "[from agent \"trigger:x\" — automated message, not the user]\n\
             [in reply to the user's message: \"go\"]\ndone\n\
             [attachment link: any://o/sp1/o1]"
        );

        let mut w = Watcher::new("bao");
        let mb: crate::broker::SharedMailbox = Default::default();
        w.live.insert(
            "c1".into(),
            LiveRun {
                mailbox: mb.clone(),
                ..Default::default()
            },
        );
        let m = json!({"id": "m9", "text": "done",
                       "agent": {"name": "trigger:x"}});
        assert!(matches!(w.on_message("c1", &m), WatchAction::Inject));
        let queued = mb.lock().unwrap().pop_front().unwrap();
        assert!(queued["text"]
            .as_str()
            .unwrap()
            .starts_with("[from agent \"trigger:x\""));
    }

    #[test]
    fn a_shared_chat_names_the_sender_from_the_roster() {
        // BOB-192: creator ids resolve through the members list, never
        // by scanning mention links
        let rows = vec![
            json!({"identity": "A1", "name": "tolya", "status": "active", "permission": "owner"}),
            json!({"identity": "A2", "name": " cheggaaa ", "status": "active", "permission": "writer"}),
            json!({"identity": "A3", "name": "gone", "status": "removed", "permission": "writer"}),
            json!({"identity": "A4", "status": "joining", "permission": "reader"}),
            json!({"name": "no id"}),
        ];
        let mut roster = Roster::from_members(&rows);
        assert_eq!(roster.active, 2);
        assert_eq!(roster.names.get("A2").map(String::as_str), Some("cheggaaa"));
        assert_eq!(roster.names.get("A3").map(String::as_str), Some("gone"));
        assert!(!roster.names.contains_key("A4"));

        let human = json!({"id": "h1", "text": "hi", "creator": "A1"});
        let named = Watcher::with_sender(human.clone(), &mut roster, |_| panic!("roster hit"));
        assert_eq!(named["sender"], json!({"name": "tolya"}));
        assert_eq!(Watcher::attributed_text(&named), "[from \"tolya\"]\nhi");
        // a removed member still names its past messages
        let past = Watcher::with_sender(
            json!({"id": "h2", "text": "old", "creator": "A3"}),
            &mut roster,
            |_| panic!("roster hit"),
        );
        assert_eq!(Watcher::attributed_text(&past), "[from \"gone\"]\nold");
        // an unlisted creator: the directory lookup, memoized into the roster
        let left = Watcher::with_sender(
            json!({"id": "h3", "text": "bye", "creator": "A9"}),
            &mut roster,
            |id| {
                assert_eq!(id, "A9");
                Some("left".into())
            },
        );
        assert_eq!(Watcher::attributed_text(&left), "[from \"left\"]\nbye");
        assert_eq!(roster.names.get("A9").map(String::as_str), Some("left"));
        let again = Watcher::with_sender(
            json!({"id": "h4", "text": "back", "creator": "A9"}),
            &mut roster,
            |_| panic!("memoized"),
        );
        assert_eq!(Watcher::attributed_text(&again), "[from \"left\"]\nback");
        // nobody knows the id: the identity itself, resolvable later
        let unknown = Watcher::with_sender(
            json!({"id": "h5", "text": "?", "creator": "A0"}),
            &mut roster,
            |_| None,
        );
        assert_eq!(unknown["sender"], json!({"identity": "A0"}));
        assert_eq!(Watcher::attributed_text(&unknown), "[from identity A0]\n?");
        assert!(!roster.names.contains_key("A0"));
        // an agent's message keeps its metadata attribution; no creator → nothing
        let nudge = json!({"id": "n1", "text": "done", "creator": "A1",
                           "agent": {"name": "trigger:x"}});
        let same = Watcher::with_sender(nudge.clone(), &mut roster, |_| panic!("agent"));
        assert_eq!(same, nudge);
        let bare = json!({"id": "b1", "text": "hi"});
        assert_eq!(
            Watcher::with_sender(bare.clone(), &mut roster, |_| panic!("no id")),
            bare
        );
        // order: sender, reply, text, attachments
        let full = Watcher::with_sender(
            Watcher::with_reply(
                json!({"id": "f1", "text": "this", "creator": "A2", "replyToMessageId": "t1",
                       "attachments": {"a0": {"type": "link", "link": "any://o/sp1/o1"}}}),
                |_| Some(json!({"id": "t1", "text": "go"})),
            ),
            &mut roster,
            |_| panic!("roster hit"),
        );
        assert_eq!(
            Watcher::attributed_text(&full),
            "[from \"cheggaaa\"]\n[in reply to the user's message: \"go\"]\nthis\n\
             [attachment link: any://o/sp1/o1]"
        );
    }

    #[test]
    fn alone_in_the_chat_the_user_gets_no_sender_line() {
        let mut solo = Roster::from_members(&[json!({"identity": "A1", "name": "tolya",
                                                     "status": "active"})]);
        let human = json!({"id": "h1", "text": "hi", "creator": "A1"});
        let same = Watcher::with_sender(human.clone(), &mut solo, |_| panic!("solo"));
        assert_eq!(same, human);
        assert_eq!(Watcher::attributed_text(&same), "hi");
        // an empty roster (the read failed at boot, nothing cached) is "alone" too
        let mut none = Roster::default();
        assert_eq!(
            Watcher::with_sender(human.clone(), &mut none, |_| None),
            human
        );
    }

    #[test]
    fn control_break_records_break_a_live_run_soft_then_hard() {
        let brk = |id: &str, hard: bool| json!({"id": id, "text": "", "control": {"kind": "break", "hard": hard}});
        assert_eq!(control_break(&brk("x", false)), Some(false));
        assert_eq!(control_break(&brk("x", true)), Some(true));
        assert_eq!(
            control_break(&json!({"id": "x", "text": "", "control": {"kind": "break"}})),
            Some(false)
        );
        assert_eq!(control_break(&json!({"id": "x", "text": "stop"})), None);
        assert_eq!(
            control_break(&json!({"id": "x", "control": {"kind": "ping"}})),
            None
        );

        let mut w = Watcher::new("bao");
        // not live: a break never runs or injects — it cancels the
        // chat's deferred backlog (BreakIdle, ADR-005 §3)
        assert!(matches!(
            w.on_message("c1", &brk("m0", false)),
            WatchAction::BreakIdle
        ));
        // …an unknown control kind with nothing live is a plain no-op
        assert!(matches!(
            w.on_message("c1", &json!({"id": "m0c", "control": {"kind": "ping"}})),
            WatchAction::Skip
        ));
        // …and the word "stop" is just a message that starts a run
        assert!(matches!(
            w.on_message("c1", &json!({"id": "m0b", "text": "stop"})),
            WatchAction::Start
        ));

        let live = LiveRun::default();
        w.live.insert("c1".into(), live.clone());
        // soft: break item queued, flag untouched, caller arms the grace
        match w.on_message("c1", &brk("m1", false)) {
            WatchAction::Break { live: l, hard } => {
                assert!(!hard);
                assert!(!l.interrupt.load(Ordering::Relaxed));
                assert!(Arc::ptr_eq(&l.interrupt, &live.interrupt));
            }
            _ => panic!("expected Break"),
        }
        let item = live.mailbox.lock().unwrap().pop_front().unwrap();
        assert_eq!(item, json!({"kind": "break", "hard": false}));
        // a normal message still injects — and so does the WORD "stop"
        assert!(matches!(
            w.on_message("c1", &json!({"id": "m2", "text": "stop"})),
            WatchAction::Inject
        ));
        assert_eq!(
            live.mailbox.lock().unwrap().pop_front().unwrap()["kind"],
            "inject"
        );
        // an unknown control kind on a live run: skipped, nothing queued
        assert!(matches!(
            w.on_message("c1", &json!({"id": "m2b", "control": {"kind": "ping"}})),
            WatchAction::Skip
        ));
        assert!(live.mailbox.lock().unwrap().is_empty());
        // hard: flag set now, and NO mailbox item — a trapped run can
        // never use it, it would only buy one billed wrap-up call
        match w.on_message("c1", &brk("m3", true)) {
            WatchAction::Break { hard, .. } => assert!(hard),
            _ => panic!("expected Break"),
        }
        assert!(live.interrupt.load(Ordering::Relaxed));
        assert!(live.mailbox.lock().unwrap().is_empty());
        // the control API path shares the mechanics as a free fn,
        // keyed by run id in the serve's live_runs registry
        let l2 = LiveRun::default();
        break_live_run(&l2, false);
        assert_eq!(
            l2.mailbox.lock().unwrap().pop_front().unwrap()["kind"],
            "break"
        );
        assert!(!l2.interrupt.load(Ordering::Relaxed));
        break_live_run(&l2, true);
        assert!(l2.interrupt.load(Ordering::Relaxed));
        assert!(l2.mailbox.lock().unwrap().is_empty());
    }
}
