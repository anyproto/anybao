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
//!
//! Four kinds of test live here (ADR-037 §4):
//!
//! - `machine_matches_the_model` — random traces, a new seed each run
//!   (`MODEL_BATCHES` batches of `MODEL_TRACES`; `QUINT_SEED` fixes the
//!   seed of the first batch);
//! - `pinned_seeds_pass` — every seed in `seeds.txt`: a seed that once
//!   failed stays a regression case;
//! - `the_replay_catches_*` — the replay's own check: a machine with a
//!   known fault must FAIL it;
//! - the scripted runs — each `run` of the spec, step for step.

use anyrt_triggers::machine::{Device, Event, Why, Write};
use anyrt_triggers::{chat_watch_trigger, trigger_to_record, Trigger};
use quint_connect::*;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

const SPEC: &str = "spec/triggers.qnt";
/// One batch of the random replay. A seed means these traces only with
/// these two numbers, so `seeds.txt` is replayed with them too.
const TRACES: usize = 500;
const STEPS: usize = 30;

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

/// A fault to put into the machine's output — the replay must catch it
/// (`the_replay_catches_*`).
#[derive(Clone, Copy, PartialEq)]
enum Fault {
    /// run bookkeeping carries `owner` again, as before ADR-006 §4's
    /// field-scoped writes: the 2026-12-09 incident
    BookkeepingCarriesOwner,
}

#[derive(Default)]
struct Replay {
    world: World,
    devices: BTreeMap<String, Device>,
    fault: Option<Fault>,
}

impl Replay {
    fn with_fault(fault: Fault) -> Self {
        Replay {
            fault: Some(fault),
            ..Replay::default()
        }
    }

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
    /// `event` gets the records as `d` reads them and the model's clock.
    fn on(&mut self, d: &str, slot: usize, event: impl FnOnce(&[Value], f64) -> Event) -> Result {
        let recs = self.world.records(d);
        let now = self.world.clock as f64;
        let mut writes = self.devices.get_mut(d).unwrap().step(event(&recs, now));
        if self.fault == Some(Fault::BookkeepingCarriesOwner) {
            for w in &mut writes {
                if let Write::Set {
                    fields,
                    why: Why::ChatStart | Why::Run,
                    ..
                } = w
                {
                    fields.insert("owner".into(), json!(d));
                }
            }
        }
        self.world.apply(d, slot, writes)
    }

    fn takeover(&mut self, d: &str, slot: usize) -> Result {
        self.on(d, slot, |recs, _| Event::Takeover { recs: Some(recs) })
    }

    fn stand_down(&mut self, d: &str, slot: usize) -> Result {
        self.on(d, slot, |_, _| Event::StandDown)
    }

    fn reconcile(&mut self, d: &str, slot: usize) -> Result {
        self.on(d, slot, |recs, now| Event::Reconcile { recs, now })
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

    fn deliver(&mut self, d: &str, change: usize) {
        self.world.seen.get_mut(d).unwrap().insert(change);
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
            StandDown(d: String, slot: usize) => self.stand_down(&d, slot)?,
            Reconcile(d: String, slot: usize) => self.reconcile(&d, slot)?,
            ChatStart(d: String, slot: usize) => self.bookkeep(&d, RESPONDER, slot)?,
            RunFinished(d: String, slot: usize) => self.bookkeep(&d, PINNED, slot)?,
            SetEnabled(d: String, rec: String, on: bool, slot: usize) => {
                self.set_enabled(&d, &rec, on, slot)?
            },
            Repin(at: String, rec: String, target: String, slot: usize) => {
                self.repin(&at, &rec, target, slot)
            },
            Deliver(d: String, c: usize) => self.deliver(&d, c)
        })
    }
}

// --- running the replay -------------------------------------------------------

fn env_usize(name: &str, default: usize) -> usize {
    match std::env::var(name) {
        Ok(v) => v
            .parse()
            .unwrap_or_else(|_| panic!("{name} must be a number, got {v:?}")),
        Err(_) => default,
    }
}

/// Generate `traces` traces of the spec from `seed` and replay them.
/// (`quint_connect::runner` is the entry point the `quint_run` macro
/// expands to; called directly because the seed and the batch count
/// are decided at run time here.)
fn replay(name: &str, driver: Replay, seed: &str, traces: usize) -> Result {
    quint_connect::runner::run_test(
        driver,
        quint_connect::runner::Config {
            test_name: name.to_string(),
            gen_config: quint_connect::runner::RunConfig {
                spec: SPEC.to_string(),
                main: None,
                init: None,
                step: None,
                max_samples: Some(traces),
                max_steps: Some(STEPS),
                seed: seed.to_string(),
            },
        },
    )
}

/// Random traces of the shipped design, each checked step by step.
/// `MODEL_BATCHES` batches (default 1) of `MODEL_TRACES` traces
/// (default 500), every batch on a fresh seed; `QUINT_SEED` fixes the
/// first. A failure names its seed on a line the nightly workflow
/// reads: `MODEL_REPLAY_FAILED seed=<seed> traces=<n>`.
#[test]
fn machine_matches_the_model() {
    let batches = env_usize("MODEL_BATCHES", 1);
    let traces = env_usize("MODEL_TRACES", TRACES);
    for batch in 0..batches {
        let seed = match std::env::var("QUINT_SEED") {
            Ok(seed) if batch == 0 => seed,
            _ => quint_connect::runner::gen_random_seed(),
        };
        if let Err(err) = replay(
            "machine_matches_the_model",
            Replay::default(),
            &seed,
            traces,
        ) {
            println!("MODEL_REPLAY_FAILED seed={seed} traces={traces}");
            panic!("batch {batch} of {batches}, seed {seed}, {traces} traces:\n{err}");
        }
    }
}

/// Every seed in `seeds.txt` — a seed that once made the replay fail.
/// One seed per line, `#` starts a comment; each is replayed as one
/// batch of the default size, the size the nightly run finds them with.
#[test]
fn pinned_seeds_pass() {
    let text = std::fs::read_to_string("seeds.txt").expect("runtime/model/seeds.txt");
    let seeds: Vec<&str> = text
        .lines()
        .filter_map(|l| l.split('#').next())
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect();
    let failed: Vec<&str> = seeds
        .iter()
        .copied()
        .filter(|seed| replay("pinned_seeds_pass", Replay::default(), seed, TRACES).is_err())
        .collect();
    assert!(
        failed.is_empty(),
        "pinned seeds fail the replay: {failed:?}"
    );
}

/// The replay's own check: a machine whose run bookkeeping carries
/// `owner` — the fault behind the 2026-12-09 incident — must fail it.
/// If this test fails, the replay has gone blind to `owner`: look at
/// what `ModelState` compares and what `World::apply` records.
#[test]
fn the_replay_catches_bookkeeping_that_carries_owner() {
    let faulty = Replay::with_fault(Fault::BookkeepingCarriesOwner);
    // a fixed seed: the same traces every run, and they hold the fault
    let outcome = replay("the_replay_catches_…", faulty, "0x2a", 100);
    let err =
        outcome.expect_err("the replay passed a machine that writes `owner` with a run stamp");
    // a state that differs — not a `quint` that failed to run, which
    // is an error too and would pass this test for nothing
    assert!(
        err.to_string().contains("State invariant failed"),
        "the replay failed, but not on a state: {err:#}"
    );
}

// --- the scripted runs ---------------------------------------------------------

/// One step of a scripted run of the spec, with the same arguments.
#[derive(Clone, Copy)]
enum Do {
    Switch(&'static str),
    Takeover(&'static str, usize),
    StandDown(&'static str, usize),
    Reconcile(&'static str, usize),
    ChatStart(&'static str, usize),
    Deliver(&'static str, usize),
}

/// The trace file of a scripted run: every state, the `s` variable.
#[derive(Deserialize)]
struct Vars {
    s: ModelState,
}

/// Replay the spec's `run <test>`: ask `quint test` for its trace, do
/// the same steps on the machine, and compare the state after each one.
/// (A scripted trace names no actions, so quint-connect cannot drive
/// it; the steps are repeated here, and a step that differs from the
/// spec's shows up as a state that differs.)
fn scripted(test: &str, steps: &[Do]) -> Replay {
    let dir = tempfile::tempdir().expect("a temp dir");
    let out = std::process::Command::new("quint")
        .args(["test", SPEC, "--match", &format!("^{test}$")])
        .args(["--max-samples", "1", "--seed", "0x1", "--verbosity", "0"])
        .arg("--out-itf")
        .arg(dir.path().join("run_{seq}.itf.json"))
        .output()
        .expect("the `quint` CLI on PATH");
    assert!(
        out.status.success(),
        "quint test {test}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let file = dir.path().join("run_0.itf.json");
    let text = std::fs::read_to_string(&file).unwrap_or_else(|e| panic!("{test}: no trace ({e})"));
    let trace: itf::Trace<Vars> = itf::trace_from_str(&text).expect("an ITF trace");
    assert_eq!(
        trace.states.len(),
        steps.len() + 1,
        "{test}: the spec's run and the steps here differ in length"
    );

    let mut r = Replay::default();
    r.init();
    let check = |r: &Replay, at: usize| {
        let ours = ModelState::from_driver(r).unwrap();
        assert_eq!(
            ours, trace.states[at].value.s,
            "{test}: the machine and the model differ after step {at}"
        );
    };
    check(&r, 0);
    for (i, step) in steps.iter().enumerate() {
        match *step {
            // the claim lives in the model only; the device is named
            // for the reader, and must be one of the model's
            Do::Switch(d) => assert!(DEVICES.contains(&d), "{test}: no device {d:?}"),
            Do::Takeover(d, slot) => r.takeover(d, slot).unwrap(),
            Do::StandDown(d, slot) => r.stand_down(d, slot).unwrap(),
            Do::Reconcile(d, slot) => r.reconcile(d, slot).unwrap(),
            Do::ChatStart(d, slot) => r.bookkeep(d, RESPONDER, slot).unwrap(),
            Do::Deliver(d, change) => r.deliver(d, change),
        }
        check(&r, i + 1);
    }
    r
}

/// The first adoption, then both devices know it.
const ADOPTED: [Do; 3] = [
    Do::Reconcile("A", 2),
    Do::Deliver("B", 2),
    Do::Deliver("B", 3),
];

fn after_adoption(rest: &[Do]) -> Vec<Do> {
    ADOPTED.iter().chain(rest).copied().collect()
}

#[test]
fn run_adoption() {
    let r = scripted("adoptionTest", &after_adoption(&[Do::Reconcile("B", 4)]));
    assert!(r.devices["A"].answers_chat() && !r.devices["B"].answers_chat());
}

#[test]
fn run_switch() {
    let r = scripted(
        "switchTest",
        &after_adoption(&[
            Do::Switch("B"),
            Do::Takeover("B", 4),
            Do::StandDown("A", 4),
            Do::Deliver("A", 4),
            Do::Deliver("B", 5),
            Do::Reconcile("A", 6),
            Do::Reconcile("B", 6),
        ]),
    );
    assert!(r.devices["B"].answers_chat() && !r.devices["A"].answers_chat());
    assert!(r.devices["A"].registry.contains_key(PINNED)); // the pin stays
}

/// The steps of the 2026-12-09 incident: the old winner's late run
/// stamp does not take the responder back.
#[test]
fn run_incident_field_scoped() {
    let r = scripted(
        "incidentFieldScopedTest",
        &after_adoption(&[
            Do::ChatStart("A", 4), // the old winner starts a conversation
            Do::Switch("B"),
            Do::Takeover("B", 4), // ranked BELOW that write
            Do::Deliver("B", 4),  // the late write arrives
            Do::Reconcile("B", 6),
        ]),
    );
    assert!(r.devices["B"].answers_chat());
    assert_eq!(r.world.view("B", RESPONDER).owner, "B");
    assert_eq!(r.world.view("B", RESPONDER).last_run, 1); // the stamp itself landed
}

/// A switch away and back (ADR-037 §5): the first click loses to the
/// other device's stamp, the second click repairs it.
#[test]
fn run_switch_back() {
    let lost = after_adoption(&[
        Do::Switch("B"),
        Do::Takeover("B", 4),
        Do::Switch("A"),
        Do::Takeover("A", 4), // the renewed claim, ranked below B's stamp
        Do::Deliver("A", 4),
        Do::Reconcile("A", 6),
    ]);
    let mut all = lost.clone();
    all.extend([Do::Switch("A"), Do::Takeover("A", 6), Do::Reconcile("A", 7)]);
    let r = scripted("switchBackTest", &all);
    assert!(r.devices["A"].answers_chat());
    assert_eq!(r.world.view("A", RESPONDER).owner, "A");
}

#[test]
fn run_renewed_claim() {
    let r = scripted(
        "renewedClaimTest",
        &[
            Do::Reconcile("A", 2),
            Do::Switch("A"),
            Do::Takeover("A", 4),
            Do::Reconcile("A", 5),
        ],
    );
    assert!(r.devices["A"].answers_chat());
}
