//! The blob sweep of trace retention (ADR-023 §6) as a pure state
//! machine: which step comes next and which blobs it may delete. No
//! I/O, and time is an argument. `tracestore.rs` drives one [`Sweep`]
//! over the text blobs and one over the raw blob directory; the property
//! tests below drive the same machine against a world of runs.
//!
//! A run stores a blob first and the record that names it later (records
//! land in batches), and a sweep takes several steps. Every order of
//! those steps must be safe. Two rules make it so:
//!
//! 1. A blob stored less than `GRACE_S` ago is never deleted: no run is
//!    that long, so the record that names an older blob has landed.
//! 2. The delete itself tests the age again, in one step with the
//!    delete. A run can store an old blob again after the sweep read it.

use serde_json::{json, Value};
use std::collections::BTreeSet;

/// Far past the longest run.
pub const GRACE_S: f64 = 24.0 * 3600.0;

/// Stores stamp a blob with the time of its LAST store. `None` is a
/// document from before the stamp: old. A stamp from the future (the
/// clock moved back) is new.
pub fn past_grace(stored_at: Option<f64>, now: f64, grace: f64) -> bool {
    stored_at.is_none_or(|at| now - at >= grace)
}

/// Blobs in one delete.
const DELETE_BLOBS: usize = 500;

/// What the sweep asks of the store.
#[derive(Debug, PartialEq)]
pub enum Ask {
    /// the hashes that the stored records name → [`Got::Named`]
    Named,
    /// every stored blob and the time of its last store → [`Got::Stored`]
    Stored,
    /// delete those of these that are still `past_grace` at `now`, the
    /// test and the delete in one step → [`Got::Deleted`]
    Delete {
        hashes: Vec<String>,
        now: f64,
    },
    Done,
}

/// What the store answers.
pub enum Got {
    Start,
    Named(BTreeSet<String>),
    Stored(Vec<(String, Option<f64>)>),
    Deleted,
}

/// One sweep over one store, from `Got::Start` to `Ask::Done`.
pub struct Sweep {
    now: f64,
    grace: f64,
    named: BTreeSet<String>,
    dead: Vec<String>,
}

impl Sweep {
    /// `now`: the start of the sweep. Every age in it counts to here.
    pub fn new(now: f64, grace: f64) -> Self {
        Sweep {
            now,
            grace,
            named: BTreeSet::new(),
            dead: Vec::new(),
        }
    }

    pub fn step(&mut self, got: Got) -> Ask {
        match got {
            Got::Start => return Ask::Named,
            Got::Named(named) => {
                self.named = named;
                return Ask::Stored;
            }
            Got::Stored(stored) => {
                self.dead = stored
                    .into_iter()
                    .filter(|(hash, at)| {
                        !self.named.contains(hash) && past_grace(*at, self.now, self.grace)
                    })
                    .map(|(hash, _)| hash)
                    .collect();
            }
            Got::Deleted => {}
        }
        if self.dead.is_empty() {
            return Ask::Done;
        }
        let rest = self.dead.split_off(self.dead.len().min(DELETE_BLOBS));
        Ask::Delete {
            hashes: std::mem::replace(&mut self.dead, rest),
            now: self.now,
        }
    }
}

/// Rule 2 for the text blobs: `past_grace` as the filter of the delete.
/// One filter delete is one write transaction of the server.
pub fn delete_filter(hashes: &[String], now: f64, grace: f64) -> Value {
    json!({"$and": [
        {"id": {"$in": hashes}},
        {"$or": [{"at": {"$exists": false}}, {"at": {"$lte": now - grace}}]},
    ]})
}

/// The property: no order of the steps of runs and sweeps deletes a blob
/// that a kept run names. The world below is the store and the runs; the
/// sweep in it is the machine above, one step at a time.
#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use proptest::test_runner::{Config, TestError, TestRunner};
    use std::collections::BTreeMap;

    const GRACE: f64 = 10.0;
    /// The assumption of rule 1: a run ends before this.
    const LONGEST_RUN: f64 = 8.0;

    #[derive(Clone, Copy, Debug)]
    enum Step {
        Tick(u8),
        /// a run stores a blob; the record that names it is still buffered
        Store {
            run: u8,
            hash: u8,
        },
        /// the buffered records of a run land
        Flush(u8),
        End(u8),
        /// retention drops the records of an ended run
        Expire(u8),
        /// the store does what the sweep asked, and the sweep steps
        Sweep,
    }

    fn steps() -> impl Strategy<Value = Vec<Step>> {
        let (run, hash) = (0..3u8, 0..2u8);
        let step = prop_oneof![
            2 => (1..6u8).prop_map(Step::Tick),
            3 => (run.clone(), hash).prop_map(|(run, hash)| Step::Store { run, hash }),
            2 => run.clone().prop_map(Step::Flush),
            2 => run.clone().prop_map(Step::End),
            2 => run.prop_map(Step::Expire),
            5 => Just(Step::Sweep),
        ];
        proptest::collection::vec(step, 0..60)
    }

    /// The designs the search must tell apart.
    #[derive(Clone, Copy, PartialEq)]
    enum Design {
        /// an unnamed blob is deleted at any age
        NoGrace,
        /// rule 1 without rule 2
        PlanOnly,
        Both,
    }

    #[derive(Default)]
    struct Run {
        started: f64,
        ended: bool,
        buffered: BTreeSet<String>,
        landed: BTreeSet<String>,
    }

    struct World {
        design: Design,
        now: f64,
        blobs: BTreeMap<String, f64>,
        runs: BTreeMap<u8, Run>,
        /// the sweep under way and what it waits for
        sweep: Option<(Sweep, Ask)>,
    }

    impl World {
        fn new(design: Design) -> Self {
            World {
                design,
                now: 100.0,
                blobs: BTreeMap::new(),
                runs: BTreeMap::new(),
                sweep: None,
            }
        }

        fn end(run: &mut Run) {
            run.landed.append(&mut run.buffered);
            run.ended = true;
        }

        fn step(&mut self, step: Step) {
            match step {
                Step::Tick(dt) => {
                    self.now += f64::from(dt);
                    for run in self.runs.values_mut() {
                        if !run.ended && self.now - run.started >= LONGEST_RUN {
                            Self::end(run);
                        }
                    }
                }
                Step::Store { run, hash } => {
                    let now = self.now;
                    let run = self.runs.entry(run).or_insert_with(|| Run {
                        started: now,
                        ..Run::default()
                    });
                    if !run.ended {
                        self.blobs.insert(format!("h{hash}"), now);
                        run.buffered.insert(format!("h{hash}"));
                    }
                }
                Step::Flush(run) => {
                    if let Some(run) = self.runs.get_mut(&run) {
                        run.landed.append(&mut run.buffered);
                    }
                }
                Step::End(run) => {
                    if let Some(run) = self.runs.get_mut(&run) {
                        Self::end(run);
                    }
                }
                Step::Expire(run) => {
                    if self.runs.get(&run).is_some_and(|r| r.ended) {
                        self.runs.remove(&run);
                    }
                }
                Step::Sweep => self.sweep_step(),
            }
        }

        fn sweep_step(&mut self) {
            let grace = match self.design {
                Design::NoGrace => 0.0,
                _ => GRACE,
            };
            let (mut sweep, ask) = self.sweep.take().unwrap_or_else(|| {
                let mut sweep = Sweep::new(self.now, grace);
                let ask = sweep.step(Got::Start);
                (sweep, ask)
            });
            let got = match ask {
                Ask::Named => {
                    let landed = self.runs.values().flat_map(|r| r.landed.iter().cloned());
                    Got::Named(landed.collect())
                }
                Ask::Stored => Got::Stored(
                    self.blobs
                        .iter()
                        .map(|(h, at)| (h.clone(), Some(*at)))
                        .collect(),
                ),
                Ask::Delete { hashes, now } => {
                    for hash in hashes {
                        let at = self.blobs.get(&hash).copied();
                        if self.design == Design::PlanOnly || past_grace(at, now, grace) {
                            self.blobs.remove(&hash);
                        }
                    }
                    Got::Deleted
                }
                Ask::Done => return,
            };
            let ask = sweep.step(got);
            self.sweep = (ask != Ask::Done).then_some((sweep, ask));
        }

        /// A blob that a kept run names and the store does not have.
        fn lost(&self) -> Option<&String> {
            self.runs
                .values()
                .flat_map(|r| r.landed.iter().chain(&r.buffered))
                .find(|h| !self.blobs.contains_key(*h))
        }
    }

    fn search(design: Design, cases: u32) -> Result<(), TestError<Vec<Step>>> {
        let mut runner = TestRunner::new(Config {
            cases,
            failure_persistence: None,
            ..Config::default()
        });
        runner.run(&steps(), |steps| {
            let mut world = World::new(design);
            for step in steps {
                world.step(step);
                prop_assert!(world.lost().is_none(), "lost {:?}", world.lost());
            }
            Ok(())
        })
    }

    #[test]
    fn no_order_of_steps_loses_a_named_blob() {
        if let Err(e) = search(Design::Both, 5_000) {
            panic!("{e}");
        }
    }

    /// The search is worth something only when it finds the faults that
    /// each rule is there for.
    #[test]
    fn the_search_finds_the_faulty_designs() {
        for (design, name) in [
            (Design::NoGrace, "no grace period"),
            (Design::PlanOnly, "no age test in the delete"),
        ] {
            match search(design, 20_000) {
                Err(TestError::Fail(_, steps)) => println!("{name}: {steps:?}"),
                other => panic!("{name}: no fault found: {other:?}"),
            }
        }
    }

    proptest! {
        /// The other side: a sweep past the grace period leaves nothing
        /// that no run names.
        #[test]
        fn an_unnamed_blob_is_deleted_in_the_end(steps in steps()) {
            let mut world = World::new(Design::Both);
            for step in steps {
                world.step(step);
            }
            world.runs.clear();
            world.step(Step::Tick(GRACE as u8));
            // the rest of a sweep under way, then a whole one
            for _ in 0..12 {
                world.step(Step::Sweep);
            }
            prop_assert!(world.blobs.is_empty(), "left {:?}", world.blobs);
        }
    }

    #[test]
    fn a_long_list_goes_in_bounded_deletes() {
        let mut sweep = Sweep::new(100.0, GRACE);
        sweep.step(Got::Named(BTreeSet::new()));
        let all: Vec<_> = (0..DELETE_BLOBS * 2 + 1)
            .map(|i| (format!("h{i}"), None))
            .collect();
        let mut sizes = Vec::new();
        let mut ask = sweep.step(Got::Stored(all));
        while let Ask::Delete { hashes, .. } = ask {
            sizes.push(hashes.len());
            ask = sweep.step(Got::Deleted);
        }
        assert_eq!(sizes, [DELETE_BLOBS, DELETE_BLOBS, 1]);
        assert_eq!(ask, Ask::Done);
    }

    #[test]
    fn stamps() {
        assert!(past_grace(None, 100.0, GRACE)); // before the stamp
        assert!(past_grace(Some(90.0), 100.0, GRACE));
        assert!(!past_grace(Some(90.5), 100.0, GRACE));
        assert!(!past_grace(Some(500.0), 100.0, GRACE)); // the clock moved back
    }
}
