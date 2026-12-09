//! The device state machine (ADR-037): one device's trigger registry
//! and every decision about a trigger record write. `step` takes an
//! event and returns the writes the runtime must perform — nothing
//! here reads a clock, a socket or a lock, so the Quint model
//! (`runtime/model/spec/triggers.qnt`) replays against it action for
//! action.
//!
//! The write rule (ADR-006 §4): a whole record is written only when it
//! is created; every other write names the fields it changes, and
//! `owner` is written alone, only by an explicit act — adopt of an
//! unowned record, takeover, stand-down.

use crate::{
    finished_run_fields, health_pass, reconcile_registry, record_run, record_to_trigger,
    trigger_fields, trigger_to_record, Trigger, OWNER_FIELD, RUN_FIELDS,
};
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};

/// Why the machine writes — the act behind a field-scoped write. The
/// runtime logs by it; the model checks that only the explicit acts
/// (`Adopt`, `Takeover`, `StandDown`) ever carry `owner`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Why {
    /// reconcile stamped an unowned record with this device's id
    Adopt,
    /// this device became the active one
    Takeover,
    /// this device stopped being the active one
    StandDown,
    /// a trigger run finished
    Run,
    /// the chat responder started a conversation
    ChatStart,
    /// the health pass set or cleared an inert-definition marker
    Health,
    /// a control-plane route changed the definition
    Control,
}

/// One record write the runtime performs for the machine.
#[derive(Clone, Debug, PartialEq)]
pub enum Write {
    /// The whole record — creation only: a standing record the store
    /// does not hold yet.
    Create { id: String, record: Value },
    /// Some fields of an existing record, one `$set` per field, no
    /// upsert (`Client::set_record_fields`).
    Set {
        id: String,
        fields: Map<String, Value>,
        why: Why,
    },
}

/// What happened to the device. Each variant is one action of the
/// model.
#[derive(Clone, Debug)]
pub enum Event<'a> {
    /// The election named this device the winner (ADR-015 §3). `recs`
    /// is the `agent_triggers` read taken for the takeover; None when
    /// that read failed.
    Takeover { recs: Option<&'a [Value]> },
    /// The election named another device the winner.
    StandDown,
    /// One ticker pass over the `agent_triggers` records at `now`.
    Reconcile { recs: &'a [Value], now: f64 },
    /// The chat responder started a conversation at `now`.
    ChatStart { now: f64 },
    /// The run of trigger `id` ended with `status` at `now`.
    RunFinished {
        id: &'a str,
        status: &'a str,
        now: f64,
    },
    /// Control plane `PATCH /triggers/{id}`.
    Patch {
        id: &'a str,
        spec: Option<&'a Value>,
        enabled: Option<bool>,
    },
    /// Control plane `POST /triggers/{id}/enable`.
    Enable { id: &'a str },
    /// Control plane `POST /triggers/{id}/disable`.
    Disable { id: &'a str },
}

/// One device's trigger state: who it is, whether the election made it
/// the active one, and the registry of triggers it runs.
#[derive(Clone, Debug)]
pub struct Device {
    /// this device's peer id — the value an `owner` pin compares to
    pub instance: String,
    /// the election gate as this device last saw it
    pub active: bool,
    /// the triggers this device holds, by record id
    pub registry: BTreeMap<String, Trigger>,
    /// ids of the standing built-ins: code-owned, never reconciled
    pub standing: BTreeSet<String>,
    /// the id of the chat-responder record (ADR-018 §3)
    pub chat_watch_id: String,
}

impl Device {
    /// A device at boot (ADR-006 §4): the standing built-ins enter the
    /// registry — owned and written whole when this device boots
    /// active, ownerless and unwritten when it boots standby (takeover
    /// stamps them). Record-owned triggers, the chat responder
    /// included, arrive with the first `Reconcile`.
    pub fn boot(
        instance: &str,
        active: bool,
        standing: Vec<Trigger>,
        chat_watch_id: &str,
    ) -> (Self, Vec<Write>) {
        let mut dev = Device {
            instance: instance.to_string(),
            active,
            registry: BTreeMap::new(),
            standing: standing.iter().map(|t| t.id.clone()).collect(),
            chat_watch_id: chat_watch_id.to_string(),
        };
        let mut writes = Vec::new();
        for mut t in standing {
            t.owner = if active {
                instance.to_string()
            } else {
                String::new()
            };
            if active {
                writes.push(Write::Create {
                    id: t.id.clone(),
                    record: trigger_to_record(&t),
                });
            }
            dev.registry.insert(t.id.clone(), t);
        }
        (dev, writes)
    }

    /// Does this device answer chat right now — hold the enabled
    /// chat-responder record under its own id (ADR-018 §3)?
    pub fn answers_chat(&self) -> bool {
        crate::owned_chat_watch(&self.registry, &self.instance).is_some()
    }

    /// Apply one event; return the record writes it asks for, in
    /// order. The registry and the gate change here and nowhere else.
    pub fn step(&mut self, ev: Event) -> Vec<Write> {
        match ev {
            Event::Takeover { recs } => self.takeover(recs),
            Event::StandDown => self.stand_down(),
            Event::Reconcile { recs, now } => self.reconcile(recs, now),
            Event::ChatStart { now } => self.chat_start(now),
            Event::RunFinished { id, status, now } => self.run_finished(id, status, now),
            Event::Patch { id, spec, enabled } => self.patch(id, spec, enabled),
            Event::Enable { id } => self.enable(id),
            Event::Disable { id } => self.disable(id),
        }
    }

    fn set(t: &Trigger, keys: &[&str], why: Why) -> Write {
        Write::Set {
            id: t.id.clone(),
            fields: trigger_fields(t, keys),
            why,
        }
    }

    /// Takeover (ADR-015 §3): only the election-following set moves.
    /// The standing built-ins re-arm strictly forward and take this
    /// device's id; the chat responder is read back from its record —
    /// a standby never held it — and re-stamped (ADR-018 §3). Every
    /// stamp of an existing record is `owner` alone; a standing record
    /// the store does not hold (or cannot be shown to hold: the read
    /// failed) is created whole.
    ///
    /// On a device that is already active this is the renewed claim:
    /// the same stamps, and the crons keep their schedule — nothing
    /// was missed, so nothing re-arms.
    fn takeover(&mut self, recs: Option<&[Value]>) -> Vec<Write> {
        let renewed = self.active;
        self.active = true;
        let stored: BTreeSet<&str> = recs
            .iter()
            .flat_map(|r| r.iter())
            .filter_map(|r| r.get("id").and_then(|v| v.as_str()))
            .collect();
        let mut writes = Vec::new();
        for t in self.registry.values_mut() {
            if !self.standing.contains(&t.id) {
                continue;
            }
            if t.kind == "cron" && !renewed {
                t.next_due = None; // next tick arms forward, no fire
            }
            t.owner = self.instance.clone();
            if stored.contains(t.id.as_str()) {
                writes.push(Self::set(t, OWNER_FIELD, Why::Takeover));
            } else {
                writes.push(Write::Create {
                    id: t.id.clone(),
                    record: trigger_to_record(t),
                });
            }
        }
        let responder = recs
            .iter()
            .flat_map(|r| r.iter())
            .find(|r| r.get("id").and_then(|v| v.as_str()) == Some(self.chat_watch_id.as_str()));
        if let Some(mut t) = responder.and_then(|r| record_to_trigger(&self.chat_watch_id, r)) {
            t.owner = self.instance.clone();
            writes.push(Self::set(&t, OWNER_FIELD, Why::Takeover));
            self.registry.insert(t.id.clone(), t);
        }
        writes
    }

    /// Stand-down (ADR-015 §3, ADR-018 §3): the standing built-ins
    /// lose their local owner — no write, the new winner's takeover
    /// stamps the records. The chat responder is released on the
    /// record (`owner` cleared): a local-only evict would be undone by
    /// the next reconcile, which still reads this device's id.
    /// Device-pinned records stay — that is the pin.
    fn stand_down(&mut self) -> Vec<Write> {
        self.active = false;
        for t in self.registry.values_mut() {
            if self.standing.contains(&t.id) {
                t.owner.clear();
            }
        }
        match self.registry.remove(&self.chat_watch_id) {
            Some(mut t) => {
                t.owner.clear();
                vec![Self::set(&t, OWNER_FIELD, Why::StandDown)]
            }
            None => Vec::new(),
        }
    }

    /// One ticker pass (ADR-006 §4): converge the registry on the
    /// records, stamp what this device adopted, then mark (or clear)
    /// inert definitions.
    fn reconcile(&mut self, recs: &[Value], now: f64) -> Vec<Write> {
        let mut writes: Vec<Write> = reconcile_registry(
            &mut self.registry,
            recs,
            &self.instance,
            self.active,
            &self.standing,
        )
        .iter()
        .map(|t| Self::set(t, OWNER_FIELD, Why::Adopt))
        .collect();
        writes.extend(
            health_pass(&self.instance, now, &mut self.registry, &self.standing)
                .iter()
                .map(|t| Self::set(t, &["lastStatus"], Why::Health)),
        );
        writes
    }

    /// A conversation start counts as one run on the responder's
    /// rollup. The run fields only — never `owner`.
    fn chat_start(&mut self, now: f64) -> Vec<Write> {
        let Some(t) = self.registry.get_mut(&self.chat_watch_id) else {
            return Vec::new();
        };
        t.last_run_at = Some(now);
        t.last_status = Some("ok".into());
        t.consecutive_failures = 0;
        vec![Self::set(t, RUN_FIELDS, Why::ChatStart)]
    }

    /// Run bookkeeping + the circuit breaker; a no-op when the trigger
    /// left the registry mid-run.
    fn run_finished(&mut self, id: &str, status: &str, now: f64) -> Vec<Write> {
        let Some(t) = self.registry.get_mut(id) else {
            return Vec::new();
        };
        record_run(t, status, now);
        vec![Self::set(t, &finished_run_fields(t), Why::Run)]
    }

    fn patch(&mut self, id: &str, spec: Option<&Value>, enabled: Option<bool>) -> Vec<Write> {
        let Some(t) = self.registry.get_mut(id) else {
            return Vec::new();
        };
        let mut fields: Vec<&str> = Vec::new();
        if let Some(spec) = spec {
            t.spec = spec.clone();
            t.next_due = None; // re-arm forward on the new schedule
            fields.push("spec");
        }
        if let Some(en) = enabled {
            t.enabled = en;
            fields.push("enabled");
        }
        if fields.is_empty() {
            return Vec::new();
        }
        vec![Self::set(t, &fields, Why::Control)]
    }

    fn enable(&mut self, id: &str) -> Vec<Write> {
        let Some(t) = self.registry.get_mut(id) else {
            return Vec::new();
        };
        t.enabled = true;
        t.consecutive_failures = 0; // manual re-enable resets the breaker
        t.next_due = None;
        vec![Self::set(
            t,
            &["enabled", "consecutiveFailures"],
            Why::Control,
        )]
    }

    fn disable(&mut self, id: &str) -> Vec<Write> {
        let Some(t) = self.registry.get_mut(id) else {
            return Vec::new();
        };
        t.enabled = false;
        vec![Self::set(t, &["enabled"], Why::Control)]
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{chat_watch_trigger, standing_triggers, CHAT_WATCH_ID};
    use serde_json::json;

    fn record(t: &Trigger) -> Value {
        let mut r = trigger_to_record(t);
        r["id"] = json!(t.id);
        r
    }

    fn responder(owner: &str) -> Value {
        record(&chat_watch_trigger(CHAT_WATCH_ID, "chat-1", owner))
    }

    fn boot(instance: &str, active: bool) -> (Device, Vec<Write>) {
        Device::boot(
            instance,
            active,
            standing_triggers("sp", "chat-1", ""),
            CHAT_WATCH_ID,
        )
    }

    fn owner_of(w: &Write) -> Option<&str> {
        match w {
            Write::Set { fields, .. } => fields.get("owner").and_then(|v| v.as_str()),
            Write::Create { record, .. } => record.get("owner").and_then(|v| v.as_str()),
        }
    }

    #[test]
    fn an_active_boot_owns_and_creates_the_standing_set_a_standby_boot_writes_nothing() {
        let (dev, writes) = boot("peer-A", true);
        assert_eq!(writes.len(), dev.standing.len());
        assert!(writes
            .iter()
            .all(|w| matches!(w, Write::Create { .. }) && owner_of(w) == Some("peer-A")));
        assert!(dev.registry.values().all(|t| t.owner == "peer-A"));
        // the responder is record-owned: it arrives with a reconcile
        assert!(!dev.registry.contains_key(CHAT_WATCH_ID));

        let (dev, writes) = boot("peer-B", false);
        assert!(writes.is_empty());
        assert!(dev.registry.values().all(|t| t.owner.is_empty()));
    }

    #[test]
    fn takeover_stamps_owner_alone_and_creates_only_what_the_store_lacks() {
        let (mut dev, _) = boot("peer-B", false);
        // the store holds `rollup` and the responder (owned by the old
        // winner); the other standing records never reached it
        let rollup = dev.registry["rollup"].clone();
        let recs = vec![record(&rollup), responder("peer-A")];
        let writes = dev.step(Event::Takeover { recs: Some(&recs) });
        assert!(dev.active);
        for w in &writes {
            match w {
                Write::Set { id, fields, why } => {
                    assert!(id == "rollup" || id == CHAT_WATCH_ID, "{id}");
                    assert_eq!(*why, Why::Takeover);
                    assert_eq!(Value::Object(fields.clone()), json!({"owner": "peer-B"}));
                }
                Write::Create { id, record } => {
                    assert!(dev.standing.contains(id) && id != "rollup", "{id}");
                    assert_eq!(record["owner"], json!("peer-B"));
                }
            }
        }
        assert_eq!(writes.len(), dev.standing.len() + 1);
        assert!(dev.answers_chat());
    }

    #[test]
    fn a_renewed_claim_takes_the_responder_back_and_keeps_the_cron_schedule() {
        let (mut dev, _) = boot("peer-A", true);
        dev.registry.get_mut("rollup").unwrap().next_due = Some(500.0);
        // another device's stamp took the responder: this device, still
        // active, holds no responder entry
        let rollup = dev.registry["rollup"].clone();
        let recs = vec![record(&rollup), responder("peer-B")];
        assert!(!dev.answers_chat());
        let writes = dev.step(Event::Takeover { recs: Some(&recs) });
        assert!(dev.active && dev.answers_chat());
        assert!(writes.contains(&Write::Set {
            id: CHAT_WATCH_ID.into(),
            fields: json!({"owner": "peer-A"}).as_object().unwrap().clone(),
            why: Why::Takeover,
        }));
        assert_eq!(dev.registry["rollup"].next_due, Some(500.0));
    }

    #[test]
    fn a_takeover_whose_read_failed_creates_the_standing_set_and_leaves_the_responder() {
        let (mut dev, _) = boot("peer-B", false);
        let writes = dev.step(Event::Takeover { recs: None });
        assert_eq!(writes.len(), dev.standing.len());
        assert!(writes.iter().all(|w| matches!(w, Write::Create { .. })));
        assert!(!dev.answers_chat());
    }

    #[test]
    fn stand_down_releases_the_responder_on_the_record_and_writes_nothing_else() {
        let (mut dev, _) = boot("peer-A", true);
        let recs = vec![responder("")];
        dev.step(Event::Reconcile {
            recs: &recs,
            now: 10.0,
        });
        assert!(dev.answers_chat());
        let writes = dev.step(Event::StandDown);
        assert!(!dev.active && !dev.answers_chat());
        assert_eq!(
            writes,
            vec![Write::Set {
                id: CHAT_WATCH_ID.into(),
                fields: json!({"owner": ""}).as_object().unwrap().clone(),
                why: Why::StandDown,
            }]
        );
        // the standing set stays in the registry, ownerless: not runnable
        assert!(dev
            .registry
            .values()
            .all(|t| dev.standing.contains(&t.id) && t.owner.is_empty()));
        // a second stand-down has nothing to release
        assert!(dev.step(Event::StandDown).is_empty());
    }

    #[test]
    fn reconcile_stamps_an_adopted_record_and_marks_an_inert_one() {
        let (mut dev, _) = boot("peer-A", true);
        let mut bad = Trigger::cron("bad", "bad", 60.0, "p@v1", json!({}), "peer-A", true);
        bad.spec = json!({"cron": "nope"});
        let recs = vec![responder(""), record(&bad)];
        let writes = dev.step(Event::Reconcile {
            recs: &recs,
            now: 10.0,
        });
        let brief: Vec<(&str, Why, Vec<&str>)> = writes
            .iter()
            .map(|w| match w {
                Write::Set { id, fields, why } => (
                    id.as_str(),
                    *why,
                    fields.keys().map(String::as_str).collect(),
                ),
                Write::Create { .. } => panic!("a reconcile never writes a whole record"),
            })
            .collect();
        assert_eq!(
            brief,
            vec![
                (CHAT_WATCH_ID, Why::Adopt, vec!["owner"]),
                ("bad", Why::Health, vec!["lastStatus"]),
            ]
        );
        // a standby device adopts nothing unowned
        let (mut standby, _) = boot("peer-B", false);
        let recs = vec![responder("")];
        assert!(standby
            .step(Event::Reconcile {
                recs: &recs,
                now: 10.0
            })
            .is_empty());
        assert!(!standby.answers_chat());
    }

    #[test]
    fn bookkeeping_never_writes_owner() {
        let (mut dev, _) = boot("peer-A", true);
        let recs = vec![responder("peer-A")];
        dev.step(Event::Reconcile {
            recs: &recs,
            now: 10.0,
        });
        let mut writes = dev.step(Event::ChatStart { now: 20.0 });
        writes.extend(dev.step(Event::RunFinished {
            id: "rollup",
            status: "ok",
            now: 21.0,
        }));
        for _ in 0..3 {
            // the third failure trips the breaker: `enabled` joins the write
            writes.extend(dev.step(Event::RunFinished {
                id: "rollup",
                status: "error",
                now: 22.0,
            }));
        }
        assert_eq!(writes.len(), 5);
        assert!(writes.iter().all(|w| owner_of(w).is_none()));
        let Write::Set { fields, .. } = writes.last().unwrap() else {
            panic!("a run writes fields")
        };
        assert_eq!(fields.get("enabled"), Some(&json!(false)));
        assert_eq!(fields.get("lastStatus"), Some(&json!("auto_disabled")));
        // a run of a trigger that left the registry writes nothing
        assert!(dev
            .step(Event::RunFinished {
                id: "gone",
                status: "ok",
                now: 23.0
            })
            .is_empty());
    }

    #[test]
    fn the_control_plane_writes_only_the_fields_its_route_changes() {
        let (mut dev, _) = boot("peer-A", true);
        let fields_of = |writes: Vec<Write>| -> Vec<Value> {
            writes
                .into_iter()
                .map(|w| match w {
                    Write::Set { fields, why, .. } => {
                        assert_eq!(why, Why::Control);
                        Value::Object(fields)
                    }
                    Write::Create { .. } => panic!("the control plane never creates"),
                })
                .collect()
        };
        let spec = json!({"every_s": 5.0});
        assert_eq!(
            fields_of(dev.step(Event::Patch {
                id: "rollup",
                spec: Some(&spec),
                enabled: None
            })),
            vec![json!({"spec": {"every_s": 5.0}})]
        );
        assert_eq!(
            fields_of(dev.step(Event::Disable { id: "rollup" })),
            vec![json!({"enabled": false})]
        );
        assert_eq!(
            fields_of(dev.step(Event::Enable { id: "rollup" })),
            vec![json!({"enabled": true, "consecutiveFailures": 0})]
        );
        // an empty patch and an unknown id write nothing
        assert!(dev
            .step(Event::Patch {
                id: "rollup",
                spec: None,
                enabled: None
            })
            .is_empty());
        assert!(dev.step(Event::Enable { id: "nope" }).is_empty());
    }
}
