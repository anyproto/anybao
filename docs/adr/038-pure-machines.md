# ADR-038: Pure machines — where the order of steps is decided, and how it is tested

Status: **Proposed** (2026-12-15, not accepted; amended 2026-12-17:
§5.1 and open question 1, after the review of PR #212)
Date: 2026-12-15
Builds on: ADR-037 (the trigger state machine, its Quint model and the
replay), ADR-023 §6 (the blob sweep)
Amends when accepted: ADR-011 (its §14, the provider machine, which
corrects §6, §8 and §11 to §13; §5 below)

## Context

Three faults, one shape. In each, every function was correct for what it
had read. The fault was an order of steps that nobody had written down.

| Fault | The order that breaks it | State |
|---|---|---|
| A device does not answer the chat (ADR-037) | A's whole-record write lands beside B's takeover | fixed, modelled |
| The blob sweep deletes the blob of a live run | the run stores the blob, the sweep reads the records and deletes, the run stores the record | fixed in PR #210 |
| OAuth: a late refresh undoes the user's act | see below | **open** |

The OAuth fault was found while this ADR was written. `refresh` reads the
refresh token, waits for the provider, then writes. The single-flight
gate covers two refreshes; `disconnect` and the consent flow do not take
it. Two orders were reproduced with a throwaway test against a held token
endpoint:

1. A refresh is waiting. The user connects the account again; the new
   token is stored. The refresh of the **old** token answers
   `invalid_grant`, and `drop_grant` deletes the **new** token. The user
   is asked to connect again.
2. A refresh is waiting. The user disconnects. The refresh answers with
   an access token and a rotated refresh token, and both are stored. The
   account the user disconnected has its tokens back.

(In order 1 the test did the store step of the consent flow directly,
without the consent page. `refresh` and `disconnect` were the real
functions.)

**Amended 2026-12-17.** The small fix of open question 1 was written
(PR #212: one lock of the process around the test and the write). Its
review forced 24 orders of steps with tests and confirmed thirteen
faults, five of them in the fix. Two changed copies of the fix, one
with the lock broken, pass every test. ADR-011 §14.1 has the causes.
The fix closed the two orders above. It did not make the code safe to
change, and that is the case for the machine.

Unit tests did not find these, and more of the same would not. A unit
test calls one function, or calls several in the order its author had in
mind. The order that breaks is the one nobody had in mind.

## Decision

Logic that takes several I/O steps over state that someone else can
change between them is a **pure machine**. A property test searches the
orders. A Quint model joins when the state is shared between devices.

### 1. When the rule applies

All three must hold:

1. The logic **reads, then acts** on what it read, in separate steps: a
   request, a query, a file, a lock taken twice.
2. **Someone else writes the same state**: a thread, a process, another
   device, the user.
3. A wrong order **loses data, or undoes an act of the user**.

| Case | Needs |
|---|---|
| A decision over one input (`decide`, `size_victims`) | a pure function, unit tests |
| Steps that interleave on one device | a machine, a property test over the orders (§3) |
| Writes that meet through the CRDT store, or several devices | the same, and a Quint model with a replay (§4) |

A lock held over all the steps also removes the orders, and it is the
better answer when no step waits for a network. It does not help between
processes or devices, and a lock held over a request makes every other
caller wait for a stranger's server.

### 2. The shape

```rust
fn step(&mut self, event: Event) -> Effects
```

- **The machine owns the order, not only the choice.** It says which step
  comes next. A pure `what_to_delete(list)` under a hand-written sequence
  of reads leaves the sequence untested, and the sequence was the fault.
  `retention::Sweep` (asks: names, blobs, delete) and
  `triggers::machine::Device` are the two examples.
- **No I/O, no clock, no lock, no thread.** Time is an argument. So is an
  id or a random value.
- **An answer is an event.** A reply that arrives late is an input like
  any other, and the machine decides what it is still worth.
- **An effect states its condition.** When the world can change between
  the decision and the effect, the effect carries the test, and the shell
  performs both in one step: `Delete { hashes, now }` deletes only what is
  still old at `now`. The machine's document says what the shell must
  make atomic.
- **The shell is thin.** It performs effects and reports answers. An `if`
  in the shell that looks at state is a decision in the wrong place.

**Where it lives.** A module of `anyrt`. It moves to a crate under
`runtime/crates/` when a Quint replay needs it: `runtime/model` has to
depend on it without the rest of the runtime. A unit test reads the
source of each listed machine module and fails on `std::fs`, `std::net`,
`std::thread`, `std::sync`, `SystemTime::now`, `Instant::now` and the
`any` client. A crate has its dependency list for that (ADR-037 §1).

### 3. The property test

`proptest`, a dev-dependency. The test is a small **world**: the store,
the clock, the other actors, and the real machine. A test case is a list
of steps of all of them, in any order. After each step the world checks
the property. Four rules:

1. **The test drives the production machine.** A copy of the logic in the
   test proves the copy.
2. **A safety property and a progress property.** "Never deletes a named
   blob" is true for a sweep that does nothing. So: "and an unnamed blob
   goes in the end".
3. **A faulty design must fail.** For each rule in the machine, the same
   search runs without the rule and must find a fault. Without this, a
   weak generator looks the same as a correct machine.
4. **A failure becomes a named test.** The shortest list that `proptest`
   finds is written out as a unit test with the fault's name. It stays
   after the fix, like a seed in `seeds.txt`.

The tests run in `cargo test`, for a few seconds. The nightly workflow of
ADR-037 §4 runs them with more cases.

**What it does not prove.** The search is random, not complete. The
world's side is an assumption: that a run stores the blob before the
record, that a filter delete is one transaction. Each assumption is
written in the machine's document, and one test against the real thing
covers it where that is possible (the live trace store test for the
delete filter).

### 4. When Quint joins

Quint costs a second description of the logic, the replay that binds the
two, and a tool that each author must know. It pays when:

- the state is shared **between devices**, so the world is the CRDT's
  order of writes and late delivery, not a list of steps; or
- the question is "can this happen **at all**": the checker visits every
  state within its bounds, the random search does not.

The rules are those of ADR-037 §3–§4: one action for each event, a
replay against the Rust machine, a faulty design that must fail, seeds
kept. A model without a replay is a drawing; it does not land.

### 5. What gets a machine, in this order

1. **The OAuth provider** (`oauth.rs`). One machine for each
   **provider**, not for each stored grant (amended 2026-12-17). A
   revoke at Google ends every grant that the user gave the project,
   one consent is pending for a provider, and the default account is a
   row of the provider. A machine for one grant cannot decide any of
   the three. ADR-011 §14 is the contract: the events and effects, the
   seven rules, the revoke plan, the phases of the consent, the
   properties, and the steps in which it lands. The rule both orders
   above need is its rule 1: an answer counts only for the grant it
   was asked for.

   The tokens are **not** device-local: the token rows reach every
   device of the account (ADR-011 §3, amended 2026-09-27; an earlier
   text of this section said the opposite). By §1 that calls for a
   Quint model. Decided 2026-12-17: not now. The machine gets a
   property test on one device, and the case of two devices is a
   written limit (ADR-011 §14.8) that a later design must remove. The
   machine is a crate from the start, so a model can join it later.
2. **The chat intake** (`serve.rs`: `watch_chat`, `start_or_inject`, the
   ticker's drain; `triggers::Watcher`). Messages, the stop button,
   messages deferred while the overlays sync, and the messages left in a
   run's mailbox pass through three locks and two threads. Properties:
   every message is answered by one run or injected into one; a stop
   cancels what was deferred before it. From reading, not reproduced: the
   ticker takes the deferred list and then starts the runs; a stop that
   arrives between the two finds an empty list and no live run, and the
   run starts after the stop.
3. **The claim** (`election.rs`). `decide` is pure already, and the claim
   is in the trigger model as a number that only a user's switch moves.
   The automatic claim at boot (claim, then read again) is not. It joins
   the model of ADR-037 as an action; it gets no model of its own.

Each is its own change with its own review. Nothing is rewritten for the
rule's sake: code that §1 does not name stays as it is, and code that it
names moves when it is next changed or when a fault is found.

### 6. In review

A change that §1 names answers three questions in its pull request:

1. Who else writes this state between the read and the act?
2. Which property would a wrong order break?
3. Which test searches the orders?

`CLAUDE.md` gets the rule in two lines and a pointer here.

## Alternatives

- **Quint for all of them.** The blob sweep's faults are found by the
  property test in under a second, on the real code. A model would add a
  second description and the replay.
- **`loom` / `shuttle`** (run the real threads under a controlled
  scheduler). They find orders of locks and atomics inside one process.
  The faults here are between requests, stores and devices, which they do
  not see. They stay an option for a data structure with its own locks.
- **More locks.** See §1.
- **Integration tests with delays.** Slow, and they test the one order
  that the author thought of.

## Consequences

- The order of steps becomes something a reviewer can read in one place.
- The runtime gets a little more code: an event and an effect type for
  each machine, and a shell that translates.
- `proptest` enters `runtime/Cargo.lock` (PR #210) as a dev-dependency.
  It is not in the shipped binary or its notices; embedders that resolve
  the lock see it.
- The guarantee is bounded, and §3 says where.

## Open questions

1. **Do the OAuth faults wait for the machine?** Answered 2026-12-17:
   the small fix was tried, and its review is in the Context. Proposed
   now: PR #212 lands reduced, as a bridge (ADR-011 §14.10), and every
   other fault waits for the machine. A patch for each fault adds lock
   sections that no test holds in place.
2. **ADR-037 is still Proposed**, and this ADR builds on it. Accept it
   first, or both together?
