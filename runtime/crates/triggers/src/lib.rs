//! anyrt-triggers — the pure trigger core (ADR-006 §4, ADR-037): the
//! trigger definition and its record form, the scheduler over an
//! injected clock, the dataset reconcile, the health pass, and the
//! device state machine ([`machine::Device`]) that decides every
//! trigger record write. No I/O, no threads, no locks: the runtime
//! (`anyrt`) feeds events in and performs the writes that come back.
//! The Quint model in `runtime/model/` replays against this crate.

pub mod election;
pub mod machine;

use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::str::FromStr;

pub const DEFAULT_MAX_CONSECUTIVE_FAILURES: i64 = 3;

#[derive(Clone, Debug)]
pub struct Trigger {
    pub id: String,
    pub name: String,
    pub kind: String, // cron | event
    pub spec: Value,  // {"every_s": n} | {"cron": expr} | {dataset, filter?}
    pub program: String,
    pub args: Value,
    pub owner: String,
    pub enabled: bool,
    pub limits: Value,
    pub max_consecutive_failures: i64,
    // observability rollup
    pub last_run_at: Option<f64>,
    pub last_status: Option<String>,
    pub consecutive_failures: i64,
    pub next_due: Option<f64>,
}

impl Trigger {
    pub fn cron(
        id: &str,
        name: &str,
        every_s: f64,
        program: &str,
        args: Value,
        owner: &str,
        enabled: bool,
    ) -> Self {
        Trigger {
            id: id.into(),
            name: name.into(),
            kind: "cron".into(),
            spec: json!({"every_s": every_s}),
            program: program.into(),
            args,
            owner: owner.into(),
            enabled,
            limits: json!({}),
            max_consecutive_failures: DEFAULT_MAX_CONSECUTIVE_FAILURES,
            last_run_at: None,
            last_status: None,
            consecutive_failures: 0,
            next_due: None,
        }
    }
}

pub struct Scheduler {
    pub instance_id: String,
    pub armed: bool, // boot DISARMED; arm() after sync
    now: Box<dyn Fn() -> f64 + Send>,
}

impl Scheduler {
    pub fn new(instance_id: &str, now: Box<dyn Fn() -> f64 + Send>) -> Self {
        Scheduler {
            instance_id: instance_id.into(),
            armed: false,
            now,
        }
    }

    pub fn arm(&mut self) {
        self.armed = true;
    }

    pub fn instance_id(&self) -> &str {
        &self.instance_id
    }

    fn runnable(&self, t: &Trigger) -> bool {
        self.armed && t.owner == self.instance_id && t.enabled
    }

    /// Strictly forward from now — a missed occurrence while the owner
    /// was down simply does not exist (cold-sync guard).
    pub fn compute_next_due(&self, t: &Trigger) -> Option<f64> {
        next_due_after(t, (self.now)())
    }

    /// The injected clock's reading — the `now` the machine's events
    /// carry.
    pub fn now(&self) -> f64 {
        (self.now)()
    }

    pub fn cron_due(&self, t: &mut Trigger) -> bool {
        if t.kind != "cron" || !self.runnable(t) {
            return false;
        }
        match t.next_due {
            None => {
                t.next_due = self.compute_next_due(t); // arm forward, no fire
                false
            }
            Some(due) => (self.now)() >= due,
        }
    }

    pub fn advance_cron(&self, t: &mut Trigger) {
        t.next_due = self.compute_next_due(t);
    }

    /// `once` fires when now >= spec.at, provided it never ran. A past
    /// `at` fires late (a late reminder beats a lost one — deliberate
    /// inversion of cron's missed-occurrence rule, ADR-006 §4); a
    /// failed run consumes the shot (record_run sets last_run_at
    /// regardless of status, and the caller disables after the fire).
    pub fn once_due(&self, t: &Trigger) -> bool {
        if t.kind != "once" || !self.runnable(t) || t.last_run_at.is_some() {
            return false;
        }
        t.spec
            .get("at")
            .and_then(|v| v.as_f64())
            .is_some_and(|at| (self.now)() >= at)
    }

    /// Run bookkeeping + the circuit breaker. Only SCHEDULER state is
    /// stamped (ADR-023 §8): `lastRunAt` (the `once` fired-guard and
    /// the cron cadence anchor) and `lastStatus` (the runner's verdict
    /// channel — ok/error/auto_disabled/invalid_spec…). Run history —
    /// ref, duration, fuel, cost, count — is the run summary in
    /// `agent_runs`, never a record field.
    pub fn record_run(&self, t: &mut Trigger, status: &str) {
        record_run(t, status, (self.now)());
    }
}

/// A definition's next occurrence strictly after `now` (epoch
/// seconds): `every_s` from now, or the cron expression's next fire.
/// None when the spec yields none. Pure: the cron walk starts at
/// `now`, never at the wall clock.
pub fn next_due_after(t: &Trigger, now: f64) -> Option<f64> {
    if let Some(every) = t.spec.get("every_s").and_then(|v| v.as_f64()) {
        return Some(now + every);
    }
    if let Some(expr) = t.spec.get("cron").and_then(|v| v.as_str()) {
        // the `cron` crate wants 6/7 fields (seconds first)
        let full = if expr.split_whitespace().count() == 5 {
            format!("0 {expr}")
        } else {
            expr.to_string()
        };
        if let Ok(schedule) = cron::Schedule::from_str(&full) {
            let from = chrono::DateTime::from_timestamp(now.floor() as i64, 0)?;
            return schedule.after(&from).next().map(|dt| dt.timestamp() as f64);
        }
    }
    None
}

/// Run bookkeeping + the circuit breaker on one registry entry, at
/// `now` (see [`Scheduler::record_run`]).
pub fn record_run(t: &mut Trigger, status: &str, now: f64) {
    t.last_run_at = Some(now);
    t.last_status = Some(status.to_string());
    if status == "ok" {
        t.consecutive_failures = 0;
    } else {
        t.consecutive_failures += 1;
        if t.consecutive_failures >= t.max_consecutive_failures {
            t.enabled = false;
            t.last_status = Some("auto_disabled".into());
        }
    }
}

/// Pre-device-registry owner stamps (`anyrt-<pid>`, ADR-006 §4 before
/// the 2026-08-24 amendment): a pid never survives a restart, so these
/// values can never match a live instance again — read as UNOWNED.
/// Doubles as the degrade path: an election-disabled run (no peer id)
/// still stamps `anyrt-<pid>`, and stays adoptable across restarts.
pub fn is_legacy_owner(owner: &str) -> bool {
    owner
        .strip_prefix("anyrt-")
        .is_some_and(|rest| !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()))
}

/// The definition core differs — everything the user/agent authors.
/// `enabled` is deliberately excluded (honored in place, no re-arm) and
/// so are the runtime-owned rollup fields.
pub fn definition_differs(a: &Trigger, b: &Trigger) -> bool {
    a.kind != b.kind
        || a.spec != b.spec
        || a.program != b.program
        || a.args != b.args
        || a.name != b.name
        || a.limits != b.limits
        || a.max_consecutive_failures != b.max_consecutive_failures
}

/// One dataset reconcile pass (ADR-006 §4, device-pinning amendment):
/// the registry converges on the `agent_triggers` records.
///
/// - A record pinned to this device (`owner == instance`) is adopted —
///   election-independent, so a standby device fires its pins.
/// - An UNOWNED record (`owner` empty, or a legacy `anyrt-<pid>`
///   stamp) is adopted only by the election-active device, which
///   stamps its peer id.
/// - A foreign-owned record is left alone — and EVICTED from the
///   registry if it was ours before (a repin moves a live trigger off
///   this device within one tick).
/// - A definition-core edit rebuilds the registry entry from the
///   record: crons re-arm strictly forward; a `once` takes the
///   record's `lastRunAt` as its consumed state, so rewriting the
///   definition (which drops the rollup) re-arms the shot.
/// - A registry entry whose record vanished is evicted (delete works).
/// - Standing built-ins are code-owned: their record ids are skipped
///   and their registry entries never evicted.
///
/// Mutates the registry in place; returns the triggers whose records
/// must be (re)persisted with this device's ownership stamp. Malformed
/// records are skipped loudly and keep any live registry entry.
pub fn reconcile_registry(
    reg: &mut BTreeMap<String, Trigger>,
    recs: &[Value],
    instance: &str,
    active: bool,
    standing: &std::collections::BTreeSet<String>,
) -> Vec<Trigger> {
    let mut stamp: Vec<Trigger> = Vec::new();
    let mut seen: std::collections::BTreeSet<String> = Default::default();
    for rec in recs {
        let Some(id) = rec.get("id").and_then(|v| v.as_str()) else {
            continue;
        };
        if standing.contains(id) {
            continue; // built-ins are code-owned, not record-owned
        }
        seen.insert(id.to_string());
        let Some(parsed) = record_to_trigger(id, rec) else {
            tracing::warn!("agent_triggers {id:?}: malformed record — skipped");
            continue;
        };
        let unowned = parsed.owner.is_empty() || is_legacy_owner(&parsed.owner);
        let mine = parsed.owner == instance || (unowned && active);
        match reg.get_mut(id) {
            Some(live) => {
                if !mine {
                    reg.remove(id); // repinned away / unpinned while standby
                    continue;
                }
                if definition_differs(live, &parsed) {
                    let mut t = parsed;
                    let restamp = t.owner != instance;
                    t.owner = instance.to_string();
                    if restamp {
                        stamp.push(t.clone());
                    }
                    reg.insert(id.to_string(), t);
                } else {
                    if parsed.enabled && !live.enabled {
                        // manual re-enable via the dataset: reset the
                        // breaker and re-arm, matching the control
                        // plane's enable — otherwise one more failure
                        // instantly re-trips a spent breaker
                        live.consecutive_failures = 0;
                        live.next_due = None;
                    }
                    live.enabled = parsed.enabled;
                }
            }
            None => {
                if !mine {
                    continue; // pinned to another device
                }
                let mut t = parsed;
                let restamp = t.owner != instance;
                t.owner = instance.to_string();
                if restamp {
                    stamp.push(t.clone());
                }
                reg.insert(id.to_string(), t);
            }
        }
    }
    let gone: Vec<String> = reg
        .keys()
        .filter(|k| !standing.contains(*k) && !seen.contains(*k))
        .cloned()
        .collect();
    for k in gone {
        reg.remove(&k);
    }
    stamp
}

/// `lastStatus` marker: a definition the scheduler can never arm
/// (unparseable cron expression, a `once` without a numeric `at`).
pub const STATUS_INVALID_SPEC: &str = "invalid_spec";
/// Retired `lastStatus` marker (stamped 2026-08-24 while `event` had
/// no evaluator, ADR-018 supersedes it) — still recognized so the
/// health pass clears it off records once the definition is judged.
pub const STATUS_UNSUPPORTED_KIND: &str = "unsupported_kind";
/// `lastStatus` marker: an event source this runtime does not deliver
/// (ADR-018 §2 — v1 delivers `chat_messages` only).
pub const STATUS_UNSUPPORTED_SOURCE: &str = "unsupported_source";

/// The one event source v1 delivers (ADR-018 §2).
pub const CHAT_MESSAGES: &str = "chat_messages";

/// An event trigger's `(dataset, objectId)` source; None when either is
/// missing/empty — the definition can never fire. The space is a
/// separate axis: [`event_space`].
pub fn event_source(t: &Trigger) -> Option<(&str, &str)> {
    if t.kind != "event" {
        return None;
    }
    let dataset = t.spec.get("dataset")?.as_str()?;
    let object_id = t.spec.get("objectId")?.as_str()?;
    if dataset.is_empty() || object_id.is_empty() {
        return None;
    }
    Some((dataset, object_id))
}

/// The space an event trigger's source object lives in (ADR-018 §2):
/// `spec.spaceId` when set, else `home` — the agent space, which is
/// where a chat id without a space qualifier is looked up. A chat id
/// alone is ambiguous across spaces (the server answers a subscribe
/// on an object it does not hold with an empty feed, never an error),
/// so the space rides the record and every consumer keys on both.
pub fn event_space<'a>(t: &'a Trigger, home: &'a str) -> &'a str {
    t.spec
        .get("spaceId")
        .and_then(|v| v.as_str())
        .filter(|s| !s.is_empty())
        .unwrap_or(home)
}

/// The spec keys each kind reads. Anything else is refused, never
/// ignored: a `tz` beside a `cron` would otherwise fire at the UTC hour
/// while its author believes it local.
fn spec_keys(kind: &str) -> &'static [&'static str] {
    match kind {
        "cron" => &["cron", "every_s"],
        "once" => &["at"],
        "event" => &["dataset", "objectId", "spaceId", "filter"],
        _ => &[],
    }
}

/// The definition can never arm: a cron whose spec yields no next
/// occurrence, a `once` without a numeric `at`, an event without a
/// `(dataset, objectId)` source, or a spec key the kind doesn't read.
pub fn spec_invalid(t: &Trigger, now: f64) -> bool {
    let known = spec_keys(&t.kind);
    if let Some(obj) = t.spec.as_object() {
        if !known.is_empty() && obj.keys().any(|k| !known.contains(&k.as_str())) {
            return true;
        }
    }
    match t.kind.as_str() {
        "cron" => next_due_after(t, now).is_none(),
        "once" => t.spec.get("at").and_then(|v| v.as_f64()).is_none(),
        "event" => event_source(t).is_none(),
        _ => false,
    }
}

/// The reserved chat-responder record (ADR-018 §3): bao's own chat
/// watch as a trigger — visible, pausable, repinnable. Dispatch is
/// native (the ADR-009 §8 watcher), never a program run.
pub const CHAT_WATCH_ID: &str = "chat-watch";
pub const CHAT_WATCH_PROGRAM: &str = "internal:chat-watch";

/// `chat-watch`, or a generation-suffixed reseed (`chat-watch-g2`)
/// minted when the bare id was tombstoned by a delete.
pub fn is_chat_watch(id: &str) -> bool {
    id == CHAT_WATCH_ID
        || id
            .strip_prefix("chat-watch-g")
            .is_some_and(|g| !g.is_empty() && g.bytes().all(|b| b.is_ascii_digit()))
}

pub fn chat_watch_trigger(id: &str, chat_id: &str, owner: &str) -> Trigger {
    let mut t = Trigger::cron(
        id,
        "Chat responder",
        0.0,
        CHAT_WATCH_PROGRAM,
        json!({}),
        owner,
        true,
    );
    t.kind = "event".into();
    t.spec = json!({"dataset": CHAT_MESSAGES, "objectId": chat_id});
    t
}

/// The id of the chat-responder entry this device runs: owned by it
/// and enabled — the gate the chat watch connects on (ADR-018 §3).
pub fn owned_chat_watch(reg: &BTreeMap<String, Trigger>, instance: &str) -> Option<String> {
    reg.values()
        .find(|t| is_chat_watch(&t.id) && t.owner == instance && t.enabled)
        .map(|t| t.id.clone())
}

/// The chat objects this device must watch (ADR-018 §2): one source
/// per distinct `(space, objectId)` across its own enabled,
/// well-formed `chat_messages` event triggers → the trigger ids it
/// feeds. `home` is the agent space, the default for records without
/// a `spaceId`.
pub fn desired_event_sources(
    reg: &BTreeMap<String, Trigger>,
    instance: &str,
    home: &str,
) -> BTreeMap<(String, String), Vec<String>> {
    let mut out: BTreeMap<(String, String), Vec<String>> = BTreeMap::new();
    for t in reg.values() {
        if t.owner != instance || !t.enabled || is_chat_watch(&t.id) {
            continue; // the responder rides the native watcher, not a source thread
        }
        if let Some((CHAT_MESSAGES, object_id)) = event_source(t) {
            out.entry((event_space(t, home).to_string(), object_id.to_string()))
                .or_default()
                .push(t.id.clone());
        }
    }
    out
}

/// The program args for one fire: the definition's `args` plus an
/// `event` object naming the message (ADR-018 §2).
pub fn event_args(t: &Trigger, space: &str, object_id: &str, record: &Value) -> Value {
    let mut args = t.args.as_object().cloned().unwrap_or_default();
    let mut event = serde_json::Map::new();
    event.insert("space".into(), json!(space));
    event.insert("objectId".into(), json!(object_id));
    event.insert(
        "messageId".into(),
        record.get("id").cloned().unwrap_or(Value::Null),
    );
    event.insert(
        "text".into(),
        json!(record.get("text").and_then(|v| v.as_str()).unwrap_or("")),
    );
    if let Some(agent) = record.get("agent").filter(|a| !a.is_null()) {
        event.insert("agent".into(), agent.clone());
    }
    if let Some(atts) = record.get("attachments").filter(|a| !a.is_null()) {
        event.insert("attachments".into(), atts.clone());
    }
    args.insert("event".into(), Value::Object(event));
    Value::Object(args)
}

/// Health pass (ADR-006 §4 observability): a trigger that LOOKS armed
/// but can never fire — unarmable spec, undeliverable event source — gets a
/// `lastStatus` marker stamped so the record itself says why nothing
/// happens (a silent never-due trigger was undiagnosable from inside —
/// BOB-39). Markers self-clear once the definition is fixed. Only this
/// device's live, enabled entries are judged; standing built-ins are
/// code-owned and always valid. Returns the triggers whose records
/// need persisting.
pub fn health_pass(
    instance: &str,
    now: f64,
    reg: &mut BTreeMap<String, Trigger>,
    standing: &std::collections::BTreeSet<String>,
) -> Vec<Trigger> {
    let mut changed = Vec::new();
    for t in reg.values_mut() {
        if standing.contains(&t.id) || t.owner != instance || !t.enabled {
            continue;
        }
        let marker = if spec_invalid(t, now) {
            Some(STATUS_INVALID_SPEC)
        } else if t.kind == "event" && !matches!(event_source(t), Some((CHAT_MESSAGES, _))) {
            Some(STATUS_UNSUPPORTED_SOURCE)
        } else {
            None
        };
        match marker {
            Some(m) if t.last_status.as_deref() != Some(m) => {
                tracing::warn!(
                    "trigger {:?}: {m} — enabled but can never fire as defined",
                    t.id
                );
                t.last_status = Some(m.into());
                changed.push(t.clone());
            }
            None if matches!(
                t.last_status.as_deref(),
                Some(STATUS_INVALID_SPEC | STATUS_UNSUPPORTED_KIND | STATUS_UNSUPPORTED_SOURCE)
            ) =>
            {
                t.last_status = None; // fixed — clear the marker
                changed.push(t.clone());
            }
            _ => {}
        }
    }
    changed
}

/// Parse an `agent_triggers` dataset record into a Trigger (ADR-006 §4
/// dataset-is-source-of-truth). Returns None for records missing the
/// definition core — the caller logs and skips, never crashes.
pub fn record_to_trigger(id: &str, rec: &Value) -> Option<Trigger> {
    let kind = rec.get("kind")?.as_str()?.to_string();
    if !matches!(kind.as_str(), "cron" | "event" | "once") {
        return None;
    }
    let program = rec.get("program")?.as_str()?.to_string();
    Some(Trigger {
        id: id.into(),
        name: rec
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or(id)
            .to_string(),
        kind,
        spec: rec.get("spec").cloned().unwrap_or_else(|| json!({})),
        program,
        args: rec.get("args").cloned().unwrap_or_else(|| json!({})),
        owner: rec
            .get("owner")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        enabled: rec.get("enabled").and_then(|v| v.as_bool()).unwrap_or(true),
        limits: rec.get("limits").cloned().unwrap_or_else(|| json!({})),
        max_consecutive_failures: rec
            .get("maxConsecutiveFailures")
            .and_then(|v| v.as_i64())
            .unwrap_or(DEFAULT_MAX_CONSECUTIVE_FAILURES),
        last_run_at: rec.get("lastRunAt").and_then(|v| v.as_f64()),
        last_status: rec
            .get("lastStatus")
            .and_then(|v| v.as_str())
            .map(String::from),
        consecutive_failures: rec
            .get("consecutiveFailures")
            .and_then(|v| v.as_i64())
            .unwrap_or(0),
        next_due: None,
    })
}

pub fn trigger_to_record(t: &Trigger) -> Value {
    json!({
        "name": t.name, "kind": t.kind, "spec": t.spec, "program": t.program,
        "args": t.args, "owner": t.owner, "enabled": t.enabled,
        "limits": t.limits, "maxConsecutiveFailures": t.max_consecutive_failures,
        "lastRunAt": t.last_run_at, "lastStatus": t.last_status,
        "consecutiveFailures": t.consecutive_failures,
    })
}

/// The run bookkeeping fields (ADR-006 §4 rollup): the only fields a
/// run, a conversation start or a health mark writes.
pub const RUN_FIELDS: &[&str] = &["lastRunAt", "lastStatus", "consecutiveFailures"];

/// The fields a finished run writes: the run fields, plus `enabled`
/// when the run left it false (a tripped breaker, a consumed `once`).
/// A run never enables, so it never overwrites a concurrent disable.
pub fn finished_run_fields(t: &Trigger) -> Vec<&'static str> {
    let mut f = RUN_FIELDS.to_vec();
    if !t.enabled {
        f.push("enabled");
    }
    f
}

/// The device pin (ADR-006 §4): written alone, and only by an explicit
/// act — adopt of an unowned record, takeover, stand-down, repin.
pub const OWNER_FIELD: &[&str] = &["owner"];

/// Some fields of the record form, for a field-scoped write. A write
/// that names only the fields it changes cannot carry a stale `owner`
/// (or any other stale field) over a concurrent write: the CRDT keeps
/// one version per field. Only the record's creation writes it whole.
pub fn trigger_fields(t: &Trigger, keys: &[&str]) -> serde_json::Map<String, Value> {
    let rec = trigger_to_record(t);
    keys.iter()
        .filter_map(|k| rec.get(*k).map(|v| (k.to_string(), v.clone())))
        .collect()
}

pub fn rollup(t: &Trigger) -> Value {
    json!({
        "id": t.id, "name": t.name, "kind": t.kind, "owner": t.owner,
        "enabled": t.enabled, "lastRunAt": t.last_run_at,
        "lastStatus": t.last_status,
        "consecutiveFailures": t.consecutive_failures,
        "limits": t.limits,
    })
}

/// The standing background jobs (ADR-006 §2, ADR-007 §1b/§4).
pub fn standing_triggers(space: &str, chat_id: &str, owner: &str) -> Vec<Trigger> {
    vec![
        Trigger::cron(
            "rollup",
            "history rollup",
            3600.0,
            "agent:rollup@v1",
            json!({"space": space, "chatId": chat_id}),
            owner,
            true,
        ),
        Trigger::cron(
            "extraction",
            "memory extraction",
            900.0,
            "agent:extraction@v1",
            json!({"space": space, "chatId": chat_id}),
            owner,
            true,
        ),
        Trigger::cron(
            "linkgen",
            "memory link generation",
            3600.0,
            "agent:linkgen@v1",
            json!({"space": space}),
            owner,
            true,
        ),
        // §4.2 mechanisms ship DISABLED — each behind its eval (ADR-007)
        Trigger::cron(
            "decay",
            "salience decay",
            86400.0,
            "agent:decay@v1",
            json!({"space": space}),
            owner,
            false,
        ),
        Trigger::cron(
            "reflection",
            "reflection",
            86400.0,
            "agent:reflection@v1",
            json!({"space": space}),
            owner,
            false,
        ),
        Trigger::cron(
            "evolution",
            "memory evolution",
            21600.0,
            "agent:evolution@v1",
            json!({"space": space}),
            owner,
            false,
        ),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Arc, Mutex};

    fn clock(t: Arc<Mutex<f64>>) -> Box<dyn Fn() -> f64 + Send> {
        Box::new(move || *t.lock().unwrap())
    }

    #[test]
    fn cron_arms_then_fires_then_advances() {
        let t = Arc::new(Mutex::new(1000.0));
        let mut sched = Scheduler::new("i1", clock(t.clone()));
        sched.arm();
        let mut tr = Trigger::cron("x", "x", 60.0, "p@v1", json!({}), "i1", true);
        assert!(!sched.cron_due(&mut tr)); // first check arms
        assert_eq!(tr.next_due, Some(1060.0));
        *t.lock().unwrap() = 1061.0;
        assert!(sched.cron_due(&mut tr));
        sched.advance_cron(&mut tr);
        assert_eq!(tr.next_due, Some(1121.0));
    }

    #[test]
    fn disarmed_or_foreign_never_fires() {
        let t = Arc::new(Mutex::new(1000.0));
        let mut sched = Scheduler::new("i1", clock(t));
        let mut own = Trigger::cron("a", "a", 1.0, "p@v1", json!({}), "i1", true);
        assert!(!sched.cron_due(&mut own)); // disarmed
        sched.arm();
        let mut foreign = Trigger::cron("b", "b", 1.0, "p@v1", json!({}), "other", true);
        assert!(!sched.cron_due(&mut foreign));
    }

    #[test]
    fn once_fires_at_time_late_and_only_once() {
        let t = Arc::new(Mutex::new(1000.0));
        let mut sched = Scheduler::new("i1", clock(t.clone()));
        sched.arm();
        let mut tr = Trigger::cron("r", "remind", 0.0, "agent:remind@v1", json!({}), "i1", true);
        tr.kind = "once".into();
        tr.spec = json!({"at": 1500.0});
        assert!(!sched.once_due(&tr)); // not yet due
        *t.lock().unwrap() = 1500.0;
        assert!(sched.once_due(&tr)); // due at the boundary
        *t.lock().unwrap() = 9999.0;
        assert!(sched.once_due(&tr)); // a PAST at fires late (ADR-006 §4)
                                      // any recorded run (even a failure) consumes the shot
        tr.last_run_at = Some(9999.0);
        assert!(!sched.once_due(&tr));
        // cron never answers once_due, and vice versa
        let mut cr = Trigger::cron("c", "c", 60.0, "p@v1", json!({}), "i1", true);
        assert!(!sched.once_due(&cr));
        assert!(!sched.cron_due(&mut Trigger {
            kind: "once".into(),
            ..cr.clone()
        }));
        let _ = &mut cr;
    }

    #[test]
    fn trigger_fields_names_only_the_asked_fields() {
        let mut t = Trigger::cron("r1", "n", 60.0, "p@v1", json!({}), "peer-A", true);
        t.last_run_at = Some(5.0);
        t.last_status = None;
        let run = trigger_fields(&t, RUN_FIELDS);
        assert_eq!(
            Value::Object(run),
            json!({"lastRunAt": 5.0, "lastStatus": null, "consecutiveFailures": 0})
        );
        let own = trigger_fields(&t, OWNER_FIELD);
        assert_eq!(Value::Object(own), json!({"owner": "peer-A"}));
    }

    #[test]
    fn a_finished_run_writes_enabled_only_when_it_disabled() {
        let t0 = Arc::new(Mutex::new(1000.0));
        let sched = Scheduler::new("peer-A", clock(t0));
        let mut t = Trigger::cron("r1", "n", 60.0, "p@v1", json!({}), "peer-A", true);
        t.max_consecutive_failures = 2;
        sched.record_run(&mut t, "error");
        assert_eq!(finished_run_fields(&t), RUN_FIELDS); // never `owner`
        sched.record_run(&mut t, "error"); // the breaker trips
        assert!(!t.enabled);
        assert_eq!(
            finished_run_fields(&t),
            ["lastRunAt", "lastStatus", "consecutiveFailures", "enabled"]
        );
    }

    #[test]
    fn record_round_trips_and_malformed_is_none() {
        let rec = json!({"name": "oven", "kind": "once",
                         "spec": {"at": 1234.5}, "program": "agent:remind@v1",
                         "args": {"text": "check the oven"}, "enabled": true});
        let t = record_to_trigger("r1", &rec).expect("parses");
        assert_eq!(
            (t.kind.as_str(), t.program.as_str()),
            ("once", "agent:remind@v1")
        );
        assert_eq!(t.spec["at"], json!(1234.5));
        assert_eq!(t.owner, ""); // ownerless — adoptable
                                 // round-trip: to_record → back preserves the definition core
        let back = record_to_trigger("r1", &trigger_to_record(&t)).expect("round-trips");
        assert_eq!((back.kind, back.args), (t.kind, t.args));
        // malformed: unknown kind / missing program
        assert!(record_to_trigger(
            "x",
            &json!({"kind": "sometimes",
                                               "program": "p@v1"})
        )
        .is_none());
        assert!(record_to_trigger("x", &json!({"kind": "once"})).is_none());
    }

    #[test]
    fn legacy_owner_stamps_are_recognized() {
        assert!(is_legacy_owner("anyrt-573756"));
        assert!(is_legacy_owner("anyrt-1"));
        assert!(!is_legacy_owner("")); // empty is unowned, not legacy
        assert!(!is_legacy_owner("anyrt-")); // no pid
        assert!(!is_legacy_owner("anyrt-12x")); // not a pid
        assert!(!is_legacy_owner("12D3KooWQRTgVWHF")); // a peer id
    }

    fn rec(id: &str, owner: &str, extra: Value) -> Value {
        let mut r = json!({"id": id, "kind": "cron", "spec": {"every_s": 60.0},
                           "program": "p@v1", "args": {}, "owner": owner,
                           "enabled": true});
        if let Some(obj) = extra.as_object() {
            for (k, v) in obj {
                r[k] = v.clone();
            }
        }
        r
    }

    #[test]
    fn reconcile_adopts_own_pins_even_on_standby() {
        let mut reg = BTreeMap::new();
        let standing = Default::default();
        let recs = vec![
            rec("mine", "peer-A", json!({})),
            rec("other", "peer-B", json!({})),
        ];
        let stamp = reconcile_registry(&mut reg, &recs, "peer-A", false, &standing);
        assert!(reg.contains_key("mine")); // pin fires regardless of election
        assert!(!reg.contains_key("other")); // foreign pin left alone
        assert!(stamp.is_empty()); // owner already correct — no write
    }

    #[test]
    fn reconcile_unowned_and_legacy_need_the_active_device() {
        let mut reg = BTreeMap::new();
        let standing = Default::default();
        let recs = vec![
            rec("free", "", json!({})),
            rec("stale", "anyrt-4242", json!({})), // dead pid — unowned
        ];
        // standby adopts neither…
        assert!(reconcile_registry(&mut reg, &recs, "peer-A", false, &standing).is_empty());
        assert!(reg.is_empty());
        // …the active device adopts both and stamps its peer id
        let stamp = reconcile_registry(&mut reg, &recs, "peer-A", true, &standing);
        assert_eq!(stamp.len(), 2);
        assert!(stamp.iter().all(|t| t.owner == "peer-A"));
        assert_eq!(reg["free"].owner, "peer-A");
        assert_eq!(reg["stale"].owner, "peer-A");
    }

    #[test]
    fn reconcile_repin_away_and_delete_evict() {
        let mut reg = BTreeMap::new();
        let standing = Default::default();
        let recs = vec![rec("a", "", json!({})), rec("b", "", json!({}))];
        reconcile_registry(&mut reg, &recs, "peer-A", true, &standing);
        assert_eq!(reg.len(), 2);
        // "a" repinned to another device, "b" deleted from the dataset
        let recs = vec![rec("a", "peer-B", json!({}))];
        reconcile_registry(&mut reg, &recs, "peer-A", true, &standing);
        assert!(reg.is_empty());
    }

    #[test]
    fn reconcile_refreshes_edited_definitions_and_rearms() {
        let mut reg = BTreeMap::new();
        let standing = Default::default();
        let recs = vec![rec("j", "peer-A", json!({}))];
        reconcile_registry(&mut reg, &recs, "peer-A", true, &standing);
        reg.get_mut("j").unwrap().next_due = Some(1060.0); // armed
                                                           // enabled-only edit: honored in place, no re-arm
        let mut toggled = rec("j", "peer-A", json!({}));
        toggled["enabled"] = json!(false);
        reconcile_registry(&mut reg, &[toggled], "peer-A", true, &standing);
        assert!(!reg["j"].enabled);
        assert_eq!(reg["j"].next_due, Some(1060.0));
        // spec edit: entry rebuilt from the record, re-armed forward
        let edited = rec("j", "peer-A", json!({"spec": {"every_s": 900.0}}));
        reconcile_registry(&mut reg, &[edited], "peer-A", true, &standing);
        assert_eq!(reg["j"].spec["every_s"], json!(900.0));
        assert_eq!(reg["j"].next_due, None);
        assert!(reg["j"].enabled); // the record is the source of truth
    }

    #[test]
    fn reconcile_reenable_resets_the_breaker() {
        let mut reg = BTreeMap::new();
        let standing = Default::default();
        let recs = vec![rec("j", "peer-A", json!({}))];
        reconcile_registry(&mut reg, &recs, "peer-A", true, &standing);
        {
            let t = reg.get_mut("j").unwrap();
            t.enabled = false;
            t.consecutive_failures = 3;
            t.last_status = Some("auto_disabled".into());
            t.next_due = Some(1060.0);
        }
        let mut resumed = rec("j", "peer-A", json!({}));
        resumed["enabled"] = json!(true);
        reconcile_registry(&mut reg, &[resumed], "peer-A", true, &standing);
        assert!(reg["j"].enabled);
        assert_eq!(reg["j"].consecutive_failures, 0); // breaker reset
        assert_eq!(reg["j"].next_due, None); // re-armed forward
    }

    #[test]
    fn reconcile_rearms_a_rewritten_once_and_skips_standing_and_malformed() {
        let mut reg = BTreeMap::new();
        let standing: std::collections::BTreeSet<String> =
            ["rollup".to_string()].into_iter().collect();
        // a consumed once, re-armed by rewriting the definition
        // (the rewrite drops lastRunAt — the recipe/UI write only the core)
        let consumed = json!({"id": "r", "kind": "once", "spec": {"at": 100.0},
            "program": "p@v1", "args": {}, "owner": "peer-A",
            "enabled": false, "lastRunAt": 100.5});
        reconcile_registry(&mut reg, &[consumed], "peer-A", true, &Default::default());
        assert_eq!(reg["r"].last_run_at, Some(100.5)); // stays consumed
        let rearmed = json!({"id": "r", "kind": "once", "spec": {"at": 500.0},
            "program": "p@v1", "args": {}, "owner": "peer-A", "enabled": true});
        reconcile_registry(&mut reg, &[rearmed], "peer-A", true, &Default::default());
        assert_eq!(reg["r"].last_run_at, None); // fresh shot
        assert!(reg["r"].enabled);
        // standing record ids are ignored; malformed keeps a live entry
        let mut reg2: BTreeMap<String, Trigger> = BTreeMap::new();
        reg2.insert(
            "rollup".into(),
            Trigger::cron(
                "rollup",
                "rollup",
                3600.0,
                "agent:rollup@v1",
                json!({}),
                "",
                true,
            ),
        );
        reg2.insert(
            "ok".into(),
            Trigger::cron("ok", "ok", 60.0, "p@v1", json!({}), "peer-A", true),
        );
        let recs = vec![
            rec("rollup", "peer-B", json!({})), // code-owned — never adopted or evicted
            json!({"id": "ok", "kind": "sometimes", "program": "p@v1"}), // malformed
        ];
        reconcile_registry(&mut reg2, &recs, "peer-A", true, &standing);
        assert!(reg2.contains_key("rollup"));
        assert!(reg2.contains_key("ok")); // malformed record keeps the live entry
    }

    #[test]
    fn spec_invalid_flags_unarmable_definitions() {
        let ok = Trigger::cron("a", "a", 60.0, "p@v1", json!({}), "i1", true);
        assert!(!spec_invalid(&ok, 1000.0));
        let mut bad_cron = ok.clone();
        bad_cron.spec = json!({"cron": "not a cron"});
        assert!(spec_invalid(&bad_cron, 1000.0));
        let mut empty_spec = ok.clone();
        empty_spec.spec = json!({});
        assert!(spec_invalid(&empty_spec, 1000.0));
        let mut once = ok.clone();
        once.kind = "once".into();
        once.spec = json!({"at": 1500.0});
        assert!(!spec_invalid(&once, 1000.0));
        once.spec = json!({"at": "tomorrow"});
        assert!(spec_invalid(&once, 1000.0));
        let mut event = ok.clone();
        event.kind = "event".into();
        assert!(spec_invalid(&event, 1000.0)); // a cron-shaped spec is no source
        event.spec = json!({"dataset": "chat_messages", "objectId": "chat-1"});
        assert!(!spec_invalid(&event, 1000.0));
        event.spec = json!({"dataset": "objects", "objectId": "o1"});
        assert!(!spec_invalid(&event, 1000.0)); // well-formed, merely undeliverable
        assert_eq!(event_source(&event), Some(("objects", "o1")));
        // a key the kind doesn't read is refused, never ignored: a tz
        // beside a cron would fire at the UTC hour its author thinks local
        let mut tz = ok.clone();
        tz.spec = json!({"cron": "0 8 * * *", "tz": 7200});
        assert!(spec_invalid(&tz, 1000.0));
        once.spec = json!({"at": 1500.0, "every_s": 60.0});
        assert!(spec_invalid(&once, 1000.0));
        event.spec = json!({"dataset": "chat_messages", "objectId": "c", "spaceId": "s"});
        assert!(!spec_invalid(&event, 1000.0));
    }

    #[test]
    fn health_pass_marks_inert_definitions_and_clears_on_fix() {
        let standing: std::collections::BTreeSet<String> =
            ["rollup".to_string()].into_iter().collect();
        let mut reg = BTreeMap::new();
        let mut ev = Trigger::cron("ev", "ev", 60.0, "p@v1", json!({}), "peer-A", true);
        ev.kind = "event".into();
        ev.spec = json!({"dataset": "objects", "objectId": "o1"}); // undeliverable source
        reg.insert("ev".into(), ev);
        let mut chat_ev = Trigger::cron("chat", "chat", 60.0, "p@v1", json!({}), "peer-A", true);
        chat_ev.kind = "event".into();
        chat_ev.spec = json!({"dataset": "chat_messages", "objectId": "chat-1"});
        chat_ev.last_status = Some(STATUS_UNSUPPORTED_KIND.into()); // retired marker
        reg.insert("chat".into(), chat_ev);
        let mut bad = Trigger::cron("bad", "bad", 60.0, "p@v1", json!({}), "peer-A", true);
        bad.spec = json!({"cron": "nope"});
        reg.insert("bad".into(), bad);
        // not judged: foreign pin, disabled, standing, healthy
        reg.insert(
            "foreign".into(),
            Trigger::cron("foreign", "f", 60.0, "p@v1", json!({}), "peer-B", true),
        );
        let mut off = Trigger::cron("off", "off", 60.0, "p@v1", json!({}), "peer-A", false);
        off.spec = json!({});
        reg.insert("off".into(), off);
        let mut standing_bad = Trigger::cron(
            "rollup",
            "rollup",
            3600.0,
            "agent:rollup@v1",
            json!({}),
            "peer-A",
            true,
        );
        standing_bad.spec = json!({});
        reg.insert("rollup".into(), standing_bad);
        reg.insert(
            "fine".into(),
            Trigger::cron("fine", "fine", 60.0, "p@v1", json!({}), "peer-A", true),
        );

        let changed = health_pass("peer-A", 1000.0, &mut reg, &standing);
        let ids: Vec<&str> = changed.iter().map(|t| t.id.as_str()).collect();
        assert_eq!(ids, ["bad", "chat", "ev"]);
        assert_eq!(
            reg["ev"].last_status.as_deref(),
            Some(STATUS_UNSUPPORTED_SOURCE)
        );
        assert_eq!(reg["chat"].last_status, None); // deliverable — retired marker cleared
        assert_eq!(reg["bad"].last_status.as_deref(), Some(STATUS_INVALID_SPEC));
        assert!(reg["fine"].last_status.is_none());
        // steady state: no repeat writes, no repeat warns
        assert!(health_pass("peer-A", 1000.0, &mut reg, &standing).is_empty());
        // fixing the spec clears the marker; a real run status is untouched
        reg.get_mut("bad").unwrap().spec = json!({"every_s": 60.0});
        let cleared = health_pass("peer-A", 1000.0, &mut reg, &standing);
        assert_eq!(cleared.len(), 1);
        assert!(reg["bad"].last_status.is_none());
        reg.get_mut("fine").unwrap().last_status = Some("ok".into());
        assert!(health_pass("peer-A", 1000.0, &mut reg, &standing).is_empty());
    }

    fn event_trigger(id: &str, owner: &str, object_id: &str, enabled: bool) -> Trigger {
        let mut t = Trigger::cron(id, id, 0.0, "p@v1", json!({"note": "n"}), owner, enabled);
        t.kind = "event".into();
        t.spec = json!({"dataset": "chat_messages", "objectId": object_id});
        t
    }

    #[test]
    fn desired_sources_are_own_enabled_chat_events_grouped_by_object() {
        let mut reg = BTreeMap::new();
        reg.insert("a".into(), event_trigger("a", "peer-A", "chat-1", true));
        reg.insert("b".into(), event_trigger("b", "peer-A", "chat-1", true));
        reg.insert("c".into(), event_trigger("c", "peer-A", "chat-2", true));
        reg.insert(
            "off".into(),
            event_trigger("off", "peer-A", "chat-3", false),
        );
        reg.insert(
            "theirs".into(),
            event_trigger("theirs", "peer-B", "chat-4", true),
        );
        let mut other = event_trigger("other", "peer-A", "o1", true);
        other.spec = json!({"dataset": "objects", "objectId": "o1"});
        reg.insert("other".into(), other);
        reg.insert(
            "cron".into(),
            Trigger::cron("cron", "cron", 60.0, "p@v1", json!({}), "peer-A", true),
        );
        // a cross-space source (ADR-018 §2): the same chat id under
        // another space is a DIFFERENT source, keyed on both
        let mut far = event_trigger("far", "peer-A", "chat-1", true);
        far.spec = json!({"dataset": "chat_messages", "objectId": "chat-1",
                          "spaceId": "space-far"});
        reg.insert("far".into(), far);
        let mut blank = event_trigger("blank", "peer-A", "chat-2", true);
        blank.spec = json!({"dataset": "chat_messages", "objectId": "chat-2",
                            "spaceId": ""}); // empty = home
        reg.insert("blank".into(), blank);
        let desired = desired_event_sources(&reg, "peer-A", "home");
        assert_eq!(
            desired,
            BTreeMap::from([
                (
                    ("home".to_string(), "chat-1".to_string()),
                    vec!["a".to_string(), "b".to_string()]
                ),
                (
                    ("home".to_string(), "chat-2".to_string()),
                    vec!["blank".to_string(), "c".to_string()]
                ),
                (
                    ("space-far".to_string(), "chat-1".to_string()),
                    vec!["far".to_string()]
                ),
            ])
        );
        assert_eq!(event_space(&reg["far"], "home"), "space-far");
        assert_eq!(event_space(&reg["a"], "home"), "home");
    }

    #[test]
    fn chat_watch_ids_and_ownership_gate() {
        assert!(is_chat_watch("chat-watch"));
        assert!(is_chat_watch("chat-watch-g2"));
        assert!(!is_chat_watch("chat-watch-g"));
        assert!(!is_chat_watch("chat-watcher"));
        let t = chat_watch_trigger("chat-watch", "chat-1", "peer-A");
        assert_eq!(event_source(&t), Some(("chat_messages", "chat-1")));
        assert_eq!(t.program, CHAT_WATCH_PROGRAM);
        let mut reg = BTreeMap::new();
        reg.insert("chat-watch".into(), t);
        reg.insert("a".into(), event_trigger("a", "peer-A", "chat-1", true));
        assert_eq!(
            owned_chat_watch(&reg, "peer-A").as_deref(),
            Some("chat-watch")
        );
        assert_eq!(owned_chat_watch(&reg, "peer-B"), None);
        // the responder never gets a generic source thread of its own
        let desired = desired_event_sources(&reg, "peer-A", "home");
        assert_eq!(
            desired[&("home".to_string(), "chat-1".to_string())],
            vec!["a".to_string()]
        );
        reg.get_mut("chat-watch").unwrap().enabled = false;
        assert_eq!(owned_chat_watch(&reg, "peer-A"), None); // paused = nobody answers here
    }

    #[test]
    fn event_args_merge_the_definition_args_with_the_message() {
        let t = event_trigger("a", "peer-A", "chat-1", true);
        let record = json!({"id": "m9", "text": "hello", "agent": {"name": "trigger:x"},
                            "attachments": {"f0": {"type": "image", "link": "any://f/s/1"}}});
        let args = event_args(&t, "space-1", "chat-1", &record);
        assert_eq!(args["note"], json!("n"));
        assert_eq!(
            args["event"],
            json!({"space": "space-1", "objectId": "chat-1", "messageId": "m9",
                   "text": "hello", "agent": {"name": "trigger:x"},
                   "attachments": {"f0": {"type": "image", "link": "any://f/s/1"}}})
        );
        let plain = event_args(&t, "space-1", "chat-1", &json!({"id": "m1"}));
        assert_eq!(plain["event"]["text"], json!(""));
        assert!(plain["event"].get("agent").is_none());
    }

    #[test]
    fn circuit_breaker_auto_disables() {
        let t = Arc::new(Mutex::new(0.0));
        let sched = Scheduler::new("i1", clock(t));
        let mut tr = Trigger::cron("x", "x", 1.0, "p@v1", json!({}), "i1", true);
        for _ in 0..3 {
            sched.record_run(&mut tr, "error");
        }
        assert!(!tr.enabled);
        assert_eq!(tr.last_status.as_deref(), Some("auto_disabled"));
    }
}
