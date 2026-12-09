//! Replay the Quint model against the Rust machine (ADR-037 §3).
//!
//! quint-connect asks `quint run --mbt` for traces of
//! `spec/triggers.qnt` and hands each step here as an action name plus
//! its nondeterministic picks. The driver holds one real
//! `machine::Device` per model device and a mirror of the model's
//! WORLD — the store with its per-field last-writer-wins merge, the
//! delivery of changes, the election claim. A device action reads the
//! records out of the mirror, calls `Device::step`, and puts the
//! writes that come back into the mirror. After every step the
//! driver's state must equal the model's: each device's gate, its
//! registry, and its view of every record.
//!
//! So the machine cannot write a field the model does not write (the
//! views would differ), nor hold a trigger the model does not hold.

use anyrt_triggers::machine::{Device, Event, Write};
use anyrt_triggers::{chat_watch_trigger, trigger_to_record, Trigger};
use quint_connect::*;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

const DEVICES: [&str; 2] = ["A", "B"];
const INITIAL: &str = "A";
const RESPONDER: &str = "chat-watch";
const PINNED: &str = "reminder";
const RECORDS: [&str; 2] = [RESPONDER, PINNED];

// --- the model's state, as the trace carries it ---------------------------

#[derive(Debug, PartialEq, Eq, Deserialize, Clone)]
struct Fields {
    owner: String,
    enabled: bool,
    #[serde(rename = "lastRun")]
    last_run: i64,
}

#[derive(Debug, PartialEq, Eq, Deserialize)]
struct Entry {
    held: bool,
    owner: String,
    enabled: bool,
    #[serde(rename = "lastRun")]
    last_run: i64,
}

/// The part of the model's state the machine answers for. The store
/// internals (`changes`, `rank`, `seen`) are the mirror's own business
/// and show up here through `views`.
#[derive(Debug, PartialEq, Eq, Deserialize)]
struct ModelState {
    active: BTreeMap<String, bool>,
    reg: BTreeMap<String, BTreeMap<String, Entry>>,
    views: BTreeMap<String, BTreeMap<String, Fields>>,
}

impl State<Replay> for ModelState {
    fn from_driver(driver: &Replay) -> Result<Self> {
        let mut active = BTreeMap::new();
        let mut reg = BTreeMap::new();
        let mut views = BTreeMap::new();
        for d in DEVICES {
            let dev = &driver.devices[d];
            active.insert(d.to_string(), dev.active);
            let entries = RECORDS
                .iter()
                .map(|rec| {
                    let e = match dev.registry.get(*rec) {
                        Some(t) => Entry {
                            held: true,
                            owner: t.owner.clone(),
                            enabled: t.enabled,
                            last_run: t.last_run_at.unwrap_or(0.0) as i64,
                        },
                        None => Entry {
                            held: false,
                            owner: String::new(),
                            enabled: false,
                            last_run: 0,
                        },
                    };
                    (rec.to_string(), e)
                })
                .collect();
            reg.insert(d.to_string(), entries);
            let seen = RECORDS
                .iter()
                .map(|rec| (rec.to_string(), driver.world.view(d, rec)))
                .collect();
            views.insert(d.to_string(), seen);
        }
        Ok(ModelState { active, reg, views })
    }
}

// --- the world: the store, delivery, the clock -----------------------------

/// One change in the store: the fields it sets.
struct Change {
    rec: String,
    owner: Option<String>,
    enabled: Option<bool>,
    last_run: Option<i64>,
}

/// The mirror of the model's world (`triggers.qnt` § store): every
/// change by id, the total order as a rank per change, and what each
/// device has received.
#[derive(Default)]
struct World {
    changes: Vec<Change>,
    rank: Vec<usize>,
    seen: BTreeMap<String, BTreeSet<usize>>,
    clock: i64,
}

impl World {
    fn start() -> Self {
        let genesis = |rec: &str| Change {
            rec: rec.to_string(),
            owner: Some(String::new()),
            enabled: Some(true),
            last_run: Some(0),
        };
        World {
            changes: vec![genesis(RESPONDER), genesis(PINNED)],
            rank: vec![0, 1],
            seen: DEVICES
                .iter()
                .map(|d| (d.to_string(), BTreeSet::from([0, 1])))
                .collect(),
            clock: 0,
        }
    }

    /// Per field: the seen change of `rec` with the highest rank.
    fn view(&self, d: &str, rec: &str) -> Fields {
        let mut seen: Vec<usize> = self.seen[d]
            .iter()
            .copied()
            .filter(|i| self.changes[*i].rec == rec)
            .collect();
        seen.sort_by_key(|i| self.rank[*i]);
        let last = |pick: &dyn Fn(&Change) -> bool| -> &Change {
            seen.iter()
                .rev()
                .map(|i| &self.changes[*i])
                .find(|c| pick(c))
                .expect("the genesis change sets every field")
        };
        Fields {
            owner: last(&|c| c.owner.is_some()).owner.clone().unwrap(),
            enabled: last(&|c| c.enabled.is_some()).enabled.unwrap(),
            last_run: last(&|c| c.last_run.is_some()).last_run.unwrap(),
        }
    }

    /// `d` writes `change` at rank `slot`: everything at or above the
    /// slot moves up one.
    fn commit(&mut self, d: &str, slot: usize, change: Change) {
        for r in self.rank.iter_mut() {
            if *r >= slot {
                *r += 1;
            }
        }
        let id = self.changes.len();
        self.changes.push(change);
        self.rank.push(slot);
        self.seen.get_mut(d).unwrap().insert(id);
    }

    /// The `agent_triggers` records as `d` reads them.
    fn records(&self, d: &str) -> Vec<Value> {
        RECORDS
            .iter()
            .map(|rec| {
                let v = self.view(d, rec);
                let mut t = definition(rec);
                t.owner = v.owner;
                t.enabled = v.enabled;
                t.last_run_at = Some(v.last_run as f64);
                let mut record = trigger_to_record(&t);
                record["id"] = json!(rec);
                record
            })
            .collect()
    }

    /// The machine's writes of one step, from rank `slot` up.
    fn apply(&mut self, d: &str, slot: usize, writes: Vec<Write>) -> Result {
        for (i, w) in writes.into_iter().enumerate() {
            let (id, fields) = match w {
                Write::Set { id, fields, .. } => (id, fields),
                whole @ Write::Create { .. } => anyhow::bail!(
                    "the model has no whole-record write, the machine made one: {whole:?}"
                ),
            };
            let change = Change {
                rec: id,
                owner: fields.get("owner").map(|v| v.as_str().unwrap().to_string()),
                enabled: fields.get("enabled").map(|v| v.as_bool().unwrap()),
                last_run: fields.get("lastRunAt").map(|v| v.as_f64().unwrap() as i64),
            };
            self.commit(d, slot + i, change);
        }
        Ok(())
    }
}

/// The definition of a model record — what never changes about it.
fn definition(rec: &str) -> Trigger {
    match rec {
        RESPONDER => chat_watch_trigger(RESPONDER, "chat-1", ""),
        _ => Trigger::cron(rec, "a reminder", 60.0, "reminder@v1", json!({}), "", true),
    }
}

// --- the driver -------------------------------------------------------------

#[derive(Default)]
struct Replay {
    world: World,
    devices: BTreeMap<String, Device>,
}

impl Replay {
    fn init(&mut self) {
        self.world = World::start();
        self.devices = DEVICES
            .iter()
            .map(|d| {
                let (dev, writes) = Device::boot(d, *d == INITIAL, Vec::new(), RESPONDER);
                assert!(writes.is_empty(), "no standing built-ins, no boot writes");
                (d.to_string(), dev)
            })
            .collect();
    }

    /// One event on device `d`: the machine decides, the world records.
    fn on(&mut self, d: &str, slot: usize, event: impl FnOnce(&[Value], f64) -> Event) -> Result {
        let recs = self.world.records(d);
        let now = self.world.clock as f64;
        let writes = self.devices.get_mut(d).unwrap().step(event(&recs, now));
        self.world.apply(d, slot, writes)
    }

    fn takeover(&mut self, d: &str, slot: usize) -> Result {
        let recs = self.world.records(d);
        let ev = Event::Takeover { recs: Some(&recs) };
        let writes = self.devices.get_mut(d).unwrap().step(ev);
        self.world.apply(d, slot, writes)
    }

    fn reconcile(&mut self, d: &str, slot: usize) -> Result {
        let recs = self.world.records(d);
        let now = self.world.clock as f64;
        let ev = Event::Reconcile { recs: &recs, now };
        let writes = self.devices.get_mut(d).unwrap().step(ev);
        self.world.apply(d, slot, writes)
    }

    fn bookkeep(&mut self, d: &str, rec: &str, slot: usize) -> Result {
        self.world.clock += 1;
        if rec == RESPONDER {
            self.on(d, slot, |_, now| Event::ChatStart { now })
        } else {
            self.on(d, slot, |_, now| Event::RunFinished {
                id: PINNED,
                status: "ok",
                now,
            })
        }
    }

    fn set_enabled(&mut self, d: &str, rec: &str, on: bool, slot: usize) -> Result {
        let id: &'static str = RECORDS.iter().find(|r| **r == rec).unwrap();
        self.on(d, slot, |_, _| {
            if on {
                Event::Enable { id }
            } else {
                Event::Disable { id }
            }
        })
    }

    /// The user's repin: an `owner` write from a client of device `at`.
    fn repin(&mut self, at: &str, rec: &str, target: String, slot: usize) {
        let change = Change {
            rec: rec.to_string(),
            owner: Some(target),
            enabled: None,
            last_run: None,
        };
        self.world.commit(at, slot, change);
    }
}

impl Driver for Replay {
    type State = ModelState;

    fn config() -> Config {
        Config {
            state: &["s"],
            ..Config::default()
        }
    }

    fn step(&mut self, step: &Step) -> Result {
        switch!(step {
            init => self.init(),
            // the election claim lives in the model only: a device
            // learns of it through Takeover / StandDown
            Switch(d: String) => drop(d),
            Takeover(d: String, slot: usize) => self.takeover(&d, slot)?,
            StandDown(d: String, slot: usize) => self.on(&d, slot, |_, _| Event::StandDown)?,
            Reconcile(d: String, slot: usize) => self.reconcile(&d, slot)?,
            ChatStart(d: String, slot: usize) => self.bookkeep(&d, RESPONDER, slot)?,
            RunFinished(d: String, slot: usize) => self.bookkeep(&d, PINNED, slot)?,
            SetEnabled(d: String, rec: String, on: bool, slot: usize) => {
                self.set_enabled(&d, &rec, on, slot)?
            },
            Repin(at: String, rec: String, target: String, slot: usize) => {
                self.repin(&at, &rec, target, slot)
            },
            Deliver(d: String, c: usize) => {
                self.world.seen.get_mut(&d).unwrap().insert(c);
            }
        })
    }
}

/// Random traces of the shipped design, each checked step by step.
#[quint_run(spec = "spec/triggers.qnt", max_samples = 500, max_steps = 30)]
fn machine_matches_the_model() -> impl Driver {
    Replay::default()
}

// --- the incident, by hand ---------------------------------------------------

/// The steps of the 2026-12-09 incident (`incidentFieldScopedTest` in
/// the model), driven straight through the machine: the old winner's
/// late run stamp does not take the responder back.
#[test]
fn a_late_run_stamp_does_not_take_the_responder_back() {
    let mut r = Replay::default();
    r.init();
    r.reconcile("A", 2).unwrap(); // A adopts both records
    r.world.seen.get_mut("B").unwrap().extend([2, 3]);
    r.bookkeep("A", RESPONDER, 4).unwrap(); // the old winner starts a conversation
    r.takeover("B", 4).unwrap(); // the switch; B's stamp ranks BELOW that write
    r.world.seen.get_mut("B").unwrap().insert(4); // the late write arrives
    r.reconcile("B", 6).unwrap();
    assert!(r.devices["B"].answers_chat());
    assert_eq!(r.world.view("B", RESPONDER).owner, "B");
    assert_eq!(r.world.view("B", RESPONDER).last_run, 1); // the stamp itself landed
}
