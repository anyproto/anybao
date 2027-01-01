# ADR-037: The trigger state machine — a pure crate, a Quint model, and a replay that binds them

Status: **Proposed** (2026-12-09, not accepted), amended 2026-12-23
(§2/§3/§4/§5: the election rule is in the pure crate, and the model has
the devices registry — the setup, a boot, a claim for another device, a
deleted row, no holder)
Date: 2026-12-09
Builds on: ADR-006 §4 (triggers, field-scoped writes), ADR-015
(active-instance election), ADR-018 §3 (the chat responder is a
trigger record)
Amends: ADR-006 §4 (where the write rule is decided)

## Context

On 2026-12-09 bao was silent for 1.5 hours on the device the user
worked on. The device had won the election by a manual switch, and it
did not own the chat responder. The cause was not in one function. It
was in how three things meet:

1. **What a device writes.** The previous active device wrote the
   whole `chat-watch` record when it started a conversation, `owner`
   included.
2. **How the store merges.** The CRDT keeps one version per field, and
   it orders concurrent changes by change id, not by time. The old
   write and the new winner's takeover write were concurrent; the old
   one won.
3. **What a device does next.** The reconcile never adopts a record
   that another device owns. Nothing gave the responder back.

The fix (field-scoped writes, ADR-006 §4) is a rule about every write
of every device. Two things made that rule hard to keep:

- The decisions lived in `serve.rs`, between HTTP calls, mutexes and
  threads. No test could call "takeover" without a server.
- No test could put a late write next to a switch. The failure needs
  two devices, a delay and an unlucky order. A unit test of one device
  does not have them.

## Decision

Take the decisions out of the runtime, into a crate that can do no
I/O. Describe the same decisions, and the world around them, in a
Quint model. Check the model. Replay the model against the crate.

### 1. `anyrt-triggers`: the pure trigger core

`runtime/crates/triggers`, a workspace member, re-exported as
`anyrt::triggers`. It holds the trigger definition and its record
form, the scheduler, the dataset reconcile, the health pass, the
standing built-ins and the device state machine (§2).

- **No I/O crate may enter its dependencies.** Today: `serde_json`,
  `cron`, `chrono`, `tracing`. `tracing` is the one side channel (two
  warn lines); without a subscriber it does nothing.
- **Time is an argument.** Every function takes `now`. The cron walk
  starts at `now` (`next_due_after`), never at the wall clock.
  `Scheduler` still carries the runtime's injected clock, for the
  ticker's due computation.
- What needs the runtime stays in `anyrt::triggers`: `RunResult`, the
  event delivery state, the chat watcher.

### 2. The machine: `machine::Device`

One device's trigger state — its peer id, its election gate, its
registry — and one entry point:

```rust
fn step(&mut self, ev: Event) -> Vec<Write>
```

| `Event` | from |
|---|---|
| `Takeover { recs }` | the election thread, on a flip to active and on a renewed claim (ADR-015 §3); `recs` is the records read for it |
| `StandDown` | the election thread, on a flip to standby |
| `Reconcile { recs, now }` | the ticker, every pass |
| `ChatStart { now }` | the chat watch, on a new conversation |
| `RunFinished { id, status, now }` | the ticker and the event sources, after a run |
| `Patch` / `Enable` / `Disable` | the control plane |

A `Write` is `Create` (a whole record — creation only) or `Set` (some
fields of an existing record, with the act behind it: `Why`). The
write rule of ADR-006 §4 is decided here and nowhere else: `owner` is
written alone, by `Adopt`, `Takeover` and `StandDown` only.

`serve.rs` is the shell. It reads records, feeds events, performs the
writes (`drive`). It holds the device lock across the writes of a
step: the next reconcile must read a record the step already stamped,
or it would evict an entry the step just adopted. A step that takes
records (`Reconcile`, `Takeover`) reads them under the same lock, for
the same reason from the other side: a read taken before another
thread's step is older than the registry, and a reconcile on it gives
up the responder that a takeover just stamped. So for the machine a
read, its step and its writes are one atomic act, as in the model.

**The election rule** (amended 2026-12-23) is pure too:
`election::Verdict::of` reads a `GET /v1/devices` reply, and
`Verdict::flip_from` says what a change of the verdict asks for
(`Takeover`, `Renewed`, `StandDown`, `None`; ADR-015 §2/§3). The
election thread polls, asks `flip_from`, and feeds the machine; the
device's gate follows through `Takeover` and `StandDown`.

### 3. The model: `runtime/model/spec/triggers.qnt`

Two devices, two records (the chat responder and one pinned user
trigger), and the world:

- **The store.** Each change names the fields it sets. A device's view
  of a field is the change with the highest rank among those it has
  received. A new change takes any rank above everything its writer
  had seen. So concurrent changes can land in either order. The real
  order (any-sync: topological, concurrent siblings by change id) is
  one such choice; the model allows all of them.
- **Delivery.** A change reaches another device at any later step, or
  never.
- **The election.** The devices registry: a row per device, and on a
  row the claim that was made on that device. The user claims by the
  setup of a new account (`Setup`) or by a switch, for the device at
  hand or for another one (`Switch`); every claim takes the next
  number. The user can delete a row (`DeleteRow`), and the claim on it
  goes too. The winner is the server's rule: the best claim whose
  target still has a row. A device learns of it when it boots (`Boot`)
  or polls, at any later step; a winner that sees a newer claim number
  takes over again. A device that cannot read the registry is one that
  has not booted (ADR-015 §4).
- **The user.** A repin: an `owner` write from a client of any device.

Each `Event` of §2 is one action of the model. A state flag keeps the
whole-record design (writes that carry every field) in the model, so
the checks can show that the properties catch it.

Not modelled: two registry claims made apart, the standing built-ins (code-owned; their records are
display only), record deletion, definition edits, the circuit breaker,
cron timing. Unit tests cover those paths of the machine.

### 4. The properties and the checks

| property | says |
|---|---|
| `ownerByExplicitAct` | in every device's view, the change that decides `owner` is an adopt, a takeover, a stand-down or a repin |
| `settledWinnerAnswers` | a winner that knows it won, has received every change and has reconciled, holds the responder — unless an explicit act that it had not seen when it became active gave the responder to another device |
| `oneResponderWhenQuiet` | when every device knows the election result and has received and reconciled everything, at most one holds the responder |
| `activeWasChosen` | a device is active only if a user once chose it, by the setup or a switch |
| `noHolderNoActive` | with no holder in the registry, a device that has polled is in standby |

`make model-check` (needs `quint` and a JDK):

1. `quint typecheck`, then `quint test`: the scripted runs. Among them
   the incident, step for step, under both designs — the whole-record
   design loses the responder, the field-scoped design keeps it.
2. `quint run`: random simulation, 20,000 traces of 30 steps.
3. `quint verify --backend tlc`: **every** reachable state of two
   bounded models. From the start, with at most 3 writes and 2 clicks
   (924 thousand states). From the adopted account, with at most 2
   more writes and 2 clicks (30 thousand states) — enough for the
   incident and for a switch away and back. The bound on writes stops
   writes only; delivery and reconciles go on, so each trace runs to
   its settled end. Then the election: from a new account and from an
   account with no holder, 3 writes and 3 claims with every way to
   claim, a deleted row, and each device booting at any moment (179 and
   452 thousand states).
4. The same check on two designs that must report a violation: the
   whole-record writes, and a device that claims for itself when nobody
   holds the role. Those lines are the model's own regression test.

This is exhaustive within the bounds and random beyond them. It is not
a proof for traces of any length: that needs an inductive invariant,
which this ADR does not provide.

`make test-model`: quint-connect asks `quint run --mbt` for random
traces (500 of 30 steps) and replays each through real `Device`
values. The test holds a mirror of the model's world. After every step
it compares, per device, the gate, the registry, the view of every
record, and `due`: what a poll would make the device do now, which the
test asks the real `Verdict` over the reply the server would give. A
batch also has 100 traces from each of the two other starts. A machine that writes a field the model does not write fails
here; so does one that holds a trigger the model does not hold. A
failure prints its seed (`QUINT_SEED=<seed> make test-model`).

Random traces alone leave three gaps, and one test closes each:

- **The named traces.** A random batch does not have to hit the
  incident: it needs one order of two writes. So each scripted `run`
  of the spec is replayed too. A scripted trace carries states but no
  action names, which quint-connect needs; the test repeats the steps
  and compares its state with the trace's after each one. A step that
  differs from the spec's shows as a state that differs.
- **The seeds that failed.** `runtime/model/seeds.txt` holds every
  seed that once made the replay fail; each is replayed on every run.
- **The replay itself.** A later change to the driver or to the
  compared state could make the replay pass without looking at
  `owner`. So one test runs a machine whose run bookkeeping carries
  `owner` — the fault of the incident — and that replay must fail, on
  a state. A second one runs a device that is active when nobody holds
  the role.

Both targets are part of `make test`. CI runs them in the `model` job,
with `quint` from npm at the version the flake pins.

**The nightly run.** The workflow `model-nightly` replays 40 batches,
each on a new seed. Its failure must be seen without anybody watching
the workflow: `tools/model-replay-pr.sh` opens a pull request that
adds the seed to `seeds.txt`. That branch fails the `model` check
until the machine or the model is fixed, and the seed stays as the
regression case. While such a pull request is open, a further failing
seed becomes a comment on it.

### 5. Known gaps

**A switch away and back.**

The model finds one trace that the shipped rule allows and a user
would call a failure (`switchBackTest`; reproduced on a rig with two
devices):

1. A is active and holds the responder. A sleeps.
2. The user switches to B. B takes over and stamps `owner = B`.
3. The user goes back to A and switches to A before A learned of the
   claim of B. For A this is a renewed claim (ADR-015 §3): it stamps
   `owner = A`.
4. The stamp of B reaches A. The two stamps are concurrent, and the
   store may rank the one of B higher. Then A reads a record owned by
   another device and gives the responder up.
5. A answers again after B polls and stands down — or after the user
   switches to A once more: that stamp comes after the one of B, and
   it wins.

`settledWinnerAnswers` holds here: the stamp of B is an explicit act
that A had not seen. The stricter property
`settledWinnerAnswersUnlessRepinned` does not hold after step 4; the
spec keeps it, unchecked, with the trace that breaks it and the second
switch that repairs it.

So the repair is manual, and a client must make it possible: it must
show "this device is active but does not answer" and offer the switch
on the device that is active already. A repair with no click needs a
way to tell a stale takeover stamp from a repin — for example the
claim number written beside `owner`, so that a winner may take back a
stamp made under an older claim. That is a contract change and gets
its own ADR.

**A device chosen while its `anyrt` is down** (`chosenWhileDownTest`).
The user hands the role from A to B; B is down, and A sleeps, so A does
not stand down. B boots active, and the responder record still names A.
An active boot does not stamp the responder, because it cannot tell a
stale stamp from a repin. So B is active and does not answer, until the
user chooses B once more or A wakes and stands down. any-ui offers the
switch only for a device whose bao beats, so this needs the CLI, or a
restart of B between the click and its next poll. The claim number
beside `owner` would close this gap too.

**A deleted row falls back to an older choice** (`deletedHolderTest`).
The user chose A, later B, and deletes the row of B: the server's rule
makes A active, with no new choice (ADR-015 §2). The stricter property
`holderIsLastChoice` — the role is with the last choice or with nobody
— does not hold; the spec keeps it, unchecked. To close it,
`space.ActiveDevice` in the SDK must name no winner when the best claim
no longer qualifies.

## Consequences

- A new trigger decision is a change in three places, kept in step by
  the replay: the machine, the model action, the driver arm in
  `runtime/model/tests/replay.rs`.
- `runtime/` is a Cargo workspace. `anyrt` gains one path dependency,
  so an embedder that builds `anyrt` with a locked lock file (any-ui)
  needs the `anyrt-triggers` entry in its lock.
- `runtime/model` is outside the workspace and has its own lock:
  quint-connect and its dependencies never enter `runtime/Cargo.lock`
  (a reviewed license input, and what embedders resolve).
- The flake's dev shell carries `quint`. `make test` needs it.
- Outside the flake's shell, the first exhaustive check downloads the
  Apalache distribution (which ships TLC) into `~/.quint`; CI caches
  it.
