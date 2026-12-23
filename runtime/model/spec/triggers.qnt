// -*- mode: Bluespec; -*-

/**
 * Trigger ownership across the devices of one account (ADR-037).
 *
 * The devices share `agent_triggers` records through a CRDT store. Each
 * device runs the same state machine (`anyrt-triggers`, `machine::Device`):
 * it holds some triggers in its registry and writes to the records. This
 * model is that machine plus the parts of the world that decide whether a
 * design is safe:
 *
 *   - the store: one version per field, last writer wins, and concurrent
 *     changes ordered by a rule that does not look at time;
 *   - delivery: a change reaches another device late, or never;
 *   - the election: the devices registry, where a user claims the role
 *     for a device (the setup, a switch) or deletes a device's row, and
 *     the server names the winner;
 *   - the user: a repin of a record to a device, by hand.
 *
 * `tests/replay.rs` replays the traces of this model against the Rust
 * machine, action for action (quint-connect).
 *
 * A device that cannot read the registry does not boot (ADR-015 §4): here
 * it is a device for which `Boot` has not happened yet.
 *
 * What is not modelled: registry changes that reach the devices in
 * different orders (two claims made apart), the standing built-ins (code-owned, their records
 * are display only), record deletion, definition edits, the circuit
 * breaker, cron timing.
 */
module triggers {
  // ------------------------------------------------------------------ setup

  /// the devices of the account
  pure val DEVICES = Set("A", "B")
  /// the device that is active when the model starts (`init`)
  pure val INITIAL = "A"
  /// the chat-responder record (ADR-018 §3): it follows the election
  pure val RESPONDER = "chat-watch"
  /// a user trigger: pinned to the device that adopted it
  pure val PINNED = "reminder"
  pure val RECORDS = Set(RESPONDER, PINNED)
  /// an empty `owner`: unassigned
  pure val NOBODY = ""
  /// how many times the user may choose a device (keeps the claim
  /// numbers, and so the state space, finite): the first claim, a switch
  /// away, a switch back, and one more click
  pure val MAX_CLAIMS = 4

  /// the acts that may write `owner` (ADR-006 §4)
  pure val EXPLICIT = Set("genesis", "adopt", "takeover", "standdown", "repin")

  /// the modelled fields of a record
  type Fields = { owner: str, enabled: bool, lastRun: int }

  /// One change in the store. `deps` is everything its writer had seen:
  /// a change is causally after its deps and concurrent with the rest.
  type Change = {
    id: int,
    rec: str,
    kind: str,
    deps: Set[int],
    setsOwner: bool,
    owner: str,
    setsEnabled: bool,
    enabled: bool,
    setsRun: bool,
    lastRun: int,
  }

  /// A registry slot of one device for one record.
  type Entry = { held: bool, owner: str, enabled: bool, lastRun: int }

  /// What a device writes: the fields it means to change, and the whole
  /// record as it holds it (what a whole-record write would carry).
  type Patch = {
    rec: str,
    kind: str,
    setsOwner: bool,
    setsEnabled: bool,
    setsRun: bool,
    whole: Fields,
  }

  /// The claim on one device's registry row: the claimer may name
  /// another device. `seq: 0` is no claim.
  type Claim = { seq: int, target: str }

  type State = {
    // true: a write names only its fields (the shipped design).
    // false: a write carries the whole record (the design before
    // 2026-12-09), kept so the invariants can be shown to catch it.
    fieldScoped: bool,
    // bao is set up: the space and its responder record exist. No
    // device boots before that (ADR-006 §0)
    ready: bool,
    // the devices whose `anyrt` has read the registry and serves
    booted: Set[str],
    // the devices with a row in the registry
    rows: Set[str],
    // the claim on each device's row
    claims: str -> Claim,
    // how many claims the user made
    clicks: int,
    // every device the user ever chose
    chosen: Set[str],
    // the device the user chose last
    lastChoice: str,
    // the winner the server computes, `NOBODY` for none (derived)
    claim: str,
    // the highest claim number in the registry (derived)
    claimSeq: int,
    // what a poll would make each device do now (derived): "takeover",
    // "standdown" or "none"
    due: str -> str,
    // the claim number each device last acted on (took over under)
    acted: str -> int,
    // each device's gate: the election as it last saw it
    active: str -> bool,
    // each device's registry
    reg: str -> (str -> Entry),
    // the device has not reconciled since its view or its gate changed
    dirty: str -> bool,
    // what the device had seen when it last became active
    tookAt: str -> Set[int],
    // every change ever written, by id
    changes: int -> Change,
    // the store's total order: a higher rank wins a field
    rank: int -> int,
    // the changes each device has received
    seen: str -> Set[int],
    // logical time, for run stamps
    clock: int,
    // each device's view of each record (derived from the above)
    views: str -> (str -> Fields),
  }

  var s: State

  // ------------------------------------------------------------------ store

  pure val EMPTY: Entry = { held: false, owner: NOBODY, enabled: false, lastRun: 0 }

  pure def genesis(id: int, rec: str): Change = {
    id: id, rec: rec, kind: "genesis", deps: Set(),
    setsOwner: true, owner: NOBODY,
    setsEnabled: true, enabled: true,
    setsRun: true, lastRun: 0,
  }

  pure def baseOf(st: State, rec: str): Change =
    st.changes.get(if (rec == RESPONDER) 0 else 1)

  pure def later(st: State, a: Change, b: Change): Change =
    if (st.rank.get(b.id) > st.rank.get(a.id)) b else a

  /// the changes of `rec` that device `d` has received
  pure def seenOf(st: State, d: str, rec: str): Set[Change] =
    st.seen.get(d).map(i => st.changes.get(i)).filter(c => c.rec == rec)

  /// the change that decides `owner` of `rec` in the view of `d`
  pure def ownerChange(st: State, d: str, rec: str): Change =
    seenOf(st, d, rec).filter(c => c.setsOwner)
      .fold(baseOf(st, rec), (a, c) => later(st, a, c))

  pure def enabledChange(st: State, d: str, rec: str): Change =
    seenOf(st, d, rec).filter(c => c.setsEnabled)
      .fold(baseOf(st, rec), (a, c) => later(st, a, c))

  pure def runChange(st: State, d: str, rec: str): Change =
    seenOf(st, d, rec).filter(c => c.setsRun)
      .fold(baseOf(st, rec), (a, c) => later(st, a, c))

  /// the record `rec` as device `d` reads it: per field, the seen change
  /// with the highest rank
  pure def view(st: State, d: str, rec: str): Fields = {
    owner: ownerChange(st, d, rec).owner,
    enabled: enabledChange(st, d, rec).enabled,
    lastRun: runChange(st, d, rec).lastRun,
  }

  /// The ranks a new change by `d` may take: after everything `d` has
  /// seen, anywhere among the changes it has not. The real order (any-sync:
  /// topological, concurrent siblings by change id) is one such choice;
  /// the model allows all of them.
  pure def slots(st: State, d: str): Set[int] = {
    val top = st.seen.get(d).fold(0, (m, i) => if (st.rank.get(i) > m) st.rank.get(i) else m)
    // the ranks are 0..n-1, so "one above some rank" is 1..n (written
    // this way because the model checker wants no computed integer range)
    st.rank.keys().map(i => st.rank.get(i) + 1).filter(r => r > top)
  }

  /// Device `d` writes `p` at rank `slot`. `scoped` says whether the write
  /// names only the fields it changes.
  pure def commit(st: State, d: str, slot: int, p: Patch, scoped: bool): State = {
    val id = st.changes.keys().size()
    val c: Change = {
      id: id, rec: p.rec, kind: p.kind, deps: st.seen.get(d),
      setsOwner: not(scoped) or p.setsOwner, owner: p.whole.owner,
      setsEnabled: not(scoped) or p.setsEnabled, enabled: p.whole.enabled,
      setsRun: not(scoped) or p.setsRun, lastRun: p.whole.lastRun,
    }
    { ...st,
      changes: st.changes.put(id, c),
      rank: st.rank.keys()
        .mapBy(i => if (st.rank.get(i) >= slot) st.rank.get(i) + 1 else st.rank.get(i))
        .put(id, slot),
      seen: st.seen.setBy(d, x => x.union(Set(id))),
    }
  }

  pure def setEntry(st: State, d: str, rec: str, e: Entry): State =
    { ...st, reg: st.reg.setBy(d, m => m.set(rec, e)) }

  /// The server's rule (`space.ActiveDevice`): the highest claim whose
  /// target still has a row. A claim is gone with the row it stands on,
  /// so after a deletion an OLDER claim can win.
  pure def winner(st: State): str =
    st.rows.fold({ seq: 0, target: NOBODY }, (best, d) => {
      val c = st.claims.get(d)
      if (c.seq > best.seq and st.rows.contains(c.target)) c else best
    }).target

  pure def topSeq(st: State): int =
    st.rows.fold(0, (m, d) => if (st.claims.get(d).seq > m) st.claims.get(d).seq else m)

  /// The device's rule (`election::Verdict`, ADR-015 §2/§3): active when
  /// the server names it, standby in every other case; never a claim.
  pure def dueOf(st: State, d: str): str =
    if (not(st.booted.contains(d))) "none"
    else if (st.claim == d)
      (if (not(st.active.get(d)) or st.claimSeq > st.acted.get(d)) "takeover" else "none")
    else (if (st.active.get(d)) "standdown" else "none")

  /// fill in the derived fields
  pure def settle(st: State): State = {
    val st1 = { ...st, claim: winner(st), claimSeq: topSeq(st) }
    { ...st1,
      due: DEVICES.mapBy(d => dueOf(st1, d)),
      views: DEVICES.mapBy(d => RECORDS.mapBy(r => view(st, d, r))),
    }
  }

  // ---------------------------------------------------------------- machine
  // One pure function per event of `machine::Device`.

  /// The election named `d` the winner — or named it again, under a newer
  /// claim, while it was active ("use this device" on the active device):
  /// it re-stamps the responder from the record it reads back, and holds
  /// it.
  pure def takeover(st: State, d: str, slot: int): State = {
    val v = view(st, d, RESPONDER)
    val st1 = commit(st, d, slot, {
      rec: RESPONDER, kind: "takeover",
      setsOwner: true, setsEnabled: false, setsRun: false,
      whole: { owner: d, enabled: v.enabled, lastRun: v.lastRun },
    }, st.fieldScoped)
    val st2 = setEntry(st1, d, RESPONDER, { held: true, owner: d, enabled: v.enabled, lastRun: v.lastRun })
    { ...st2,
      active: st2.active.set(d, true),
      dirty: st2.dirty.set(d, true),
      tookAt: st2.tookAt.set(d, st.seen.get(d)),
      acted: st2.acted.set(d, st.claimSeq),
    }
  }

  /// The election named another device: `d` releases the responder on the
  /// record, if it holds it. Pinned records stay.
  pure def standDown(st: State, d: str, slot: int): State = {
    val e = st.reg.get(d).get(RESPONDER)
    val st1 = if (e.held) commit(st, d, slot, {
      rec: RESPONDER, kind: "standdown",
      setsOwner: true, setsEnabled: false, setsRun: false,
      whole: { owner: NOBODY, enabled: e.enabled, lastRun: e.lastRun },
    }, st.fieldScoped) else st
    val st2 = setEntry(st1, d, RESPONDER, EMPTY)
    { ...st2, active: st2.active.set(d, false), dirty: st2.dirty.set(d, true) }
  }

  /// One record of a reconcile pass: adopt, refresh or evict.
  pure def reconcileOne(st: State, d: str, rec: str, slot: int): State = {
    val v = view(st, d, rec)
    val e = st.reg.get(d).get(rec)
    val mine = v.owner == d or (v.owner == NOBODY and st.active.get(d))
    if (e.held)
      if (mine) setEntry(st, d, rec, { ...e, enabled: v.enabled })
      else setEntry(st, d, rec, EMPTY)
    else if (not(mine)) st
    else {
      val st1 = setEntry(st, d, rec, { held: true, owner: d, enabled: v.enabled, lastRun: v.lastRun })
      if (v.owner == d) st1
      else commit(st1, d, slot, {
        rec: rec, kind: "adopt",
        setsOwner: true, setsEnabled: false, setsRun: false,
        whole: { owner: d, enabled: v.enabled, lastRun: v.lastRun },
      }, st.fieldScoped)
    }
  }

  /// One ticker pass of `d` over the records.
  pure def reconcile(st: State, d: str, slot: int): State = {
    val st1 = reconcileOne(st, d, RESPONDER, slot)
    val wrote = st1.changes.keys().size() > st.changes.keys().size()
    val st2 = reconcileOne(st1, d, PINNED, if (wrote) slot + 1 else slot)
    { ...st2, dirty: st2.dirty.set(d, false) }
  }

  /// `d` runs `rec` now: it holds it under its own id, enabled.
  pure def runs(st: State, d: str, rec: str): bool = {
    val e = st.reg.get(d).get(rec)
    e.held and e.owner == d and e.enabled
  }

  /// Run bookkeeping of `rec` on `d`: the run stamp.
  pure def bookkeep(st: State, d: str, rec: str, kind: str, slot: int): State = {
    val now = st.clock + 1
    val e = { ...st.reg.get(d).get(rec), lastRun: now }
    val st1 = commit({ ...st, clock: now }, d, slot, {
      rec: rec, kind: kind,
      setsOwner: false, setsEnabled: false, setsRun: true,
      whole: { owner: e.owner, enabled: e.enabled, lastRun: now },
    }, st.fieldScoped)
    setEntry(st1, d, rec, e)
  }

  /// The control plane of `d` enables or disables a trigger it holds.
  pure def setEnabled(st: State, d: str, rec: str, on: bool, slot: int): State = {
    val e = { ...st.reg.get(d).get(rec), enabled: on }
    val st1 = commit(st, d, slot, {
      rec: rec, kind: "control",
      setsOwner: false, setsEnabled: true, setsRun: false,
      whole: { owner: e.owner, enabled: on, lastRun: e.lastRun },
    }, st.fieldScoped)
    setEntry(st1, d, rec, e)
  }

  // ------------------------------------------------------------ environment

  /// A claim for `d`, made on device `at` by a user act: it stands on the
  /// row of `at` and replaces the claim that was there.
  pure def click(st: State, at: str, d: str): State =
    { ...st,
      claims: st.claims.set(at, { seq: topSeq(st) + 1, target: d }),
      clicks: st.clicks + 1,
      chosen: st.chosen.union(Set(d)),
      lastChoice: d,
    }

  /// The user repins `rec` to `target` (or clears it) from a client of
  /// device `at`: an `owner` write, always field-scoped.
  pure def repin(st: State, at: str, rec: str, target: str, slot: int): State = {
    val v = view(st, at, rec)
    val st1 = commit(st, at, slot, {
      rec: rec, kind: "repin",
      setsOwner: true, setsEnabled: false, setsRun: false,
      whole: { owner: target, enabled: v.enabled, lastRun: v.lastRun },
    }, true)
    { ...st1, dirty: st1.dirty.set(at, true) }
  }

  /// the changes device `d` can receive now: unseen, with all deps seen
  pure def deliverable(st: State, d: str): Set[int] =
    st.changes.keys().filter(i =>
      not(st.seen.get(d).contains(i)) and st.changes.get(i).deps.subseteq(st.seen.get(d)))

  pure def deliver(st: State, d: str, c: int): State =
    { ...st,
      seen: st.seen.setBy(d, x => x.union(Set(c))),
      dirty: st.dirty.set(d, true),
    }

  // ---------------------------------------------------------------- actions

  pure def start(scoped: bool): State = settle({
    fieldScoped: scoped,
    ready: true,
    booted: DEVICES,
    rows: DEVICES,
    claims: DEVICES.mapBy(d =>
      if (d == INITIAL) { seq: 1, target: INITIAL } else { seq: 0, target: NOBODY }),
    clicks: 1,
    chosen: Set(INITIAL),
    lastChoice: INITIAL,
    claim: INITIAL,
    claimSeq: 1,
    due: Map(),
    acted: DEVICES.mapBy(d => if (d == INITIAL) 1 else 0),
    active: DEVICES.mapBy(d => d == INITIAL),
    reg: DEVICES.mapBy(d => RECORDS.mapBy(r => EMPTY)),
    dirty: DEVICES.mapBy(d => true),
    tookAt: DEVICES.mapBy(d => Set(0, 1)),
    changes: Map(0 -> genesis(0, RESPONDER), 1 -> genesis(1, PINNED)),
    rank: Map(0 -> 0, 1 -> 1),
    seen: DEVICES.mapBy(d => Set(0, 1)),
    clock: 0,
    views: Map(),
  })

  /// the shipped design
  action init = s' = start(true)
  /// the design before 2026-12-09: whole-record writes
  action initWholeRecord = s' = start(false)

  /// No device serves and nobody was ever chosen. `ready` says whether bao
  /// is set up.
  pure def unclaimed(ready: bool): State = settle({ ...start(true),
    ready: ready,
    booted: Set(),
    claims: DEVICES.mapBy(d => { seq: 0, target: NOBODY }),
    clicks: 0,
    chosen: Set(),
    lastChoice: NOBODY,
    acted: DEVICES.mapBy(d => 0),
    active: DEVICES.mapBy(d => false),
  })

  /// a new account, before "Set up Bao"
  action initNew = s' = unclaimed(false)
  /// an account with a Bao space and no claim in the registry
  action initNoHolder = s' = unclaimed(true)

  /// The user sets bao up on `d` (`serve::bootstrap`): the claim, then the
  /// responder record that lets a device boot.
  action setupOn(d: str): bool = all {
    not(s.ready), s.rows.contains(d),
    s' = settle({ ...click(s, d, d), ready: true }),
  }

  /// `anyrt` starts on `d` and reads the registry. An active boot stamps
  /// no responder: it cannot tell a stale stamp from a repin.
  action bootOf(d: str): bool = all {
    s.ready, not(s.booted.contains(d)), s.rows.contains(d),
    s' = settle({ ...s,
      booted: s.booted.union(Set(d)),
      active: s.active.set(d, s.claim == d),
      acted: s.acted.set(d, s.claimSeq),
      tookAt: s.tookAt.set(d, Set()),
      dirty: s.dirty.set(d, true),
    }),
  }

  /// The design before 2026-12-23: a device that sees no holder claims
  /// for itself. Nobody chose it, so `chosen` stays.
  action selfClaimBy(d: str): bool = all {
    s.booted.contains(d), s.rows.contains(d), s.claim == NOBODY,
    s' = settle({ ...click(s, d, d), chosen: s.chosen, lastChoice: s.lastChoice }),
  }

  /// The user deletes the row of `d` from another device.
  action deleteRow(d: str): bool = all {
    s.rows.contains(d), s.rows.size() > 1,
    s' = settle({ ...s, rows: s.rows.exclude(Set(d)) }),
  }

  /// A poll that changes nothing on an active device but the claim number
  /// it knows: a deleted row can lower the highest one.
  action pollBy(d: str): bool = all {
    s.booted.contains(d), s.active.get(d), s.due.get(d) == "none",
    s.acted.get(d) != s.claimSeq,
    s' = settle({ ...s, acted: s.acted.set(d, s.claimSeq) }),
  }

  /// The user, at device `at`, chooses device `d` — also when `d` is the
  /// winner already: the registry takes the claim either way.
  action switchFrom(at: str, d: str): bool = all {
    s.ready, s.clicks < MAX_CLAIMS,
    s.rows.contains(at), s.rows.contains(d),
    s' = settle(click(s, at, d)),
  }

  /// "Use this device"
  action switchTo(d: str): bool = switchFrom(d, d)

  /// `d` learns that it is the winner: a flip from standby, or a newer
  /// claim than the one it acted on (the renewed claim, ADR-015 §3).
  action takeoverBy(d: str, slot: int): bool = all {
    s.due.get(d) == "takeover",
    slots(s, d).contains(slot),
    s' = settle(takeover(s, d, slot)),
  }

  action standDownBy(d: str, slot: int): bool = all {
    s.due.get(d) == "standdown", slots(s, d).contains(slot),
    s' = settle(standDown(s, d, slot)),
  }

  action reconcileBy(d: str, slot: int): bool = all {
    s.booted.contains(d), s.dirty.get(d), slots(s, d).contains(slot),
    s' = settle(reconcile(s, d, slot)),
  }

  action chatStartBy(d: str, slot: int): bool = all {
    runs(s, d, RESPONDER), slots(s, d).contains(slot),
    s' = settle(bookkeep(s, d, RESPONDER, "chatstart", slot)),
  }

  action runFinishedBy(d: str, slot: int): bool = all {
    runs(s, d, PINNED), slots(s, d).contains(slot),
    s' = settle(bookkeep(s, d, PINNED, "run", slot)),
  }

  action setEnabledBy(d: str, rec: str, on: bool, slot: int): bool = all {
    s.reg.get(d).get(rec).held, s.reg.get(d).get(rec).enabled != on,
    slots(s, d).contains(slot),
    s' = settle(setEnabled(s, d, rec, on, slot)),
  }

  action repinAt(at: str, rec: str, target: str, slot: int): bool = all {
    view(s, at, rec).owner != target, slots(s, at).contains(slot),
    s' = settle(repin(s, at, rec, target, slot)),
  }

  action deliverTo(d: str, c: int): bool = all {
    deliverable(s, d).contains(c),
    s' = settle(deliver(s, d, c)),
  }

  // The step actions: one name per event, so a trace says what happened.

  action Setup = {
    nondet d = DEVICES.oneOf()
    setupOn(d)
  }

  action Boot = {
    nondet d = DEVICES.oneOf()
    bootOf(d)
  }

  action Switch = {
    nondet at = DEVICES.oneOf()
    nondet d = DEVICES.oneOf()
    switchFrom(at, d)
  }

  action DeleteRow = {
    nondet d = DEVICES.oneOf()
    deleteRow(d)
  }

  action Poll = {
    nondet d = DEVICES.oneOf()
    pollBy(d)
  }

  action Takeover = {
    nondet d = DEVICES.oneOf()
    nondet slot = slots(s, d).oneOf()
    takeoverBy(d, slot)
  }

  action StandDown = {
    nondet d = DEVICES.oneOf()
    nondet slot = slots(s, d).oneOf()
    standDownBy(d, slot)
  }

  action Reconcile = {
    nondet d = DEVICES.oneOf()
    nondet slot = slots(s, d).oneOf()
    reconcileBy(d, slot)
  }

  action ChatStart = {
    nondet d = DEVICES.oneOf()
    nondet slot = slots(s, d).oneOf()
    chatStartBy(d, slot)
  }

  action RunFinished = {
    nondet d = DEVICES.oneOf()
    nondet slot = slots(s, d).oneOf()
    runFinishedBy(d, slot)
  }

  action SetEnabled = {
    nondet d = DEVICES.oneOf()
    nondet rec = RECORDS.oneOf()
    nondet on = Set(true, false).oneOf()
    nondet slot = slots(s, d).oneOf()
    setEnabledBy(d, rec, on, slot)
  }

  action Repin = {
    nondet at = DEVICES.oneOf()
    nondet rec = RECORDS.oneOf()
    nondet target = DEVICES.union(Set(NOBODY)).oneOf()
    nondet slot = slots(s, at).oneOf()
    repinAt(at, rec, target, slot)
  }

  action Deliver = {
    nondet d = DEVICES.oneOf()
    nondet c = s.changes.keys().oneOf()
    deliverTo(d, c)
  }

  action step = any {
    Setup, Boot, Switch, DeleteRow, Poll,
    Takeover, StandDown, Reconcile, ChatStart, RunFinished, SetEnabled, Repin, Deliver,
  }

  // The exhaustive check (`make model-check`) needs a finite state space
  // of a size CI can walk, so it bounds two things. The writes: once the
  // store holds more than `limit` changes no device writes again, but
  // delivery and a reconcile that writes nothing go on — every trace
  // still runs to its settled end. The clicks: the user stops choosing
  // at `clicks` claims.

  action ReconcileQuiet = {
    nondet d = DEVICES.oneOf()
    all {
      s.booted.contains(d), s.dirty.get(d),
      reconcile(s, d, 0).changes.keys().size() == s.changes.keys().size(),
      s' = settle(reconcile(s, d, 0)),
    }
  }

  action stepWithin(limit: int, clicks: int): bool = any {
    all { s.clicks < clicks, nondet d = DEVICES.oneOf() switchTo(d) },
    all {
      s.changes.keys().size() <= limit,
      any { Takeover, StandDown, Reconcile, ChatStart, RunFinished, SetEnabled, Repin, Deliver },
    },
    all { s.changes.keys().size() > limit, any { Deliver, ReconcileQuiet } },
  }

  /// From the very start, 3 writes and 2 clicks: every interleaving of
  /// the first adoption with a switch, a switch back or a renewed claim,
  /// a repin, a late delivery.
  action stepFromStart = stepWithin(4, 3)

  /// The account after `adoptionTest`: the initial winner holds both
  /// records and the other device knows it.
  pure val ADOPTED: State = settle(reconcile(deliver(deliver(reconcile(start(true), "A", 2), "B", 2), "B", 3), "B", 4))
  action initAdopted = s' = ADOPTED
  action initAdoptedWholeRecord = s' = { ...ADOPTED, fieldScoped: false }

  /// From the adopted account, 2 writes and 2 clicks. The 2026-12-09
  /// incident needs a run stamp, a takeover and one click; a switch away
  /// and back needs two takeovers and two clicks.
  action stepFromAdopted = stepWithin(5, 3)

  /// The election itself, from `initNew` and `initNoHolder`: 3 writes and
  /// 3 clicks with every way to claim, a row deleted, and each device
  /// booting at any moment. The trigger acts that do not touch `owner` are
  /// left out.
  action stepElection = any {
    all { s.clicks < 3, any { Setup, Switch } },
    Boot, DeleteRow, Poll,
    all { s.changes.keys().size() <= 4, any { Takeover, StandDown, Reconcile, Deliver } },
    all { s.changes.keys().size() > 4, any { Deliver, ReconcileQuiet } },
  }

  /// The same with the self-claiming design: it MUST violate `safety`.
  action stepElectionSelfClaim = any {
    stepElection,
    all { s.clicks < 3, nondet d = DEVICES.oneOf() selfClaimBy(d) },
  }

  // ------------------------------------------------------------- properties

  /// `d` is the winner, knows it, has acted on the newest claim, has
  /// received every change and has reconciled since: nothing is left for
  /// it to do on its own.
  def settled(d: str): bool = and {
    s.booted.contains(d),
    s.active.get(d),
    s.due.get(d) == "none",
    not(s.dirty.get(d)),
    s.seen.get(d) == s.changes.keys(),
  }

  /// `d` holds the responder under its own id (it answers chat when the
  /// record is enabled).
  def holdsResponder(d: str): bool = {
    val e = s.reg.get(d).get(RESPONDER)
    e.held and e.owner == d
  }

  /// SAFETY 1 — `owner` changes only by an explicit act (ADR-006 §4).
  /// In the view of every device, the change that decides `owner` is an
  /// adopt, a takeover, a stand-down or a repin: run bookkeeping and the
  /// control plane never move a trigger between devices.
  val ownerByExplicitAct = DEVICES.forall(d => RECORDS.forall(r =>
    EXPLICIT.contains(ownerChange(s, d, r).kind)))

  /// SAFETY 2 — a settled winner answers chat, unless an explicit act that
  /// it had not acted on when it became active (an active boot acts on
  /// none) gave the responder to another
  /// device. A write that is older than the takeover in every sense that
  /// matters to the user — the previous device's run bookkeeping — cannot
  /// take the responder back.
  val settledWinnerAnswers = DEVICES.forall(d => settled(d) implies {
    val w = ownerChange(s, d, RESPONDER)
    or {
      holdsResponder(d),
      and {
        w.owner != d, w.owner != NOBODY,
        EXPLICIT.contains(w.kind),
        not(s.tookAt.get(d).contains(w.id)),
      },
    }
  })

  /// every device knows the election result, has every change, and has
  /// reconciled
  val quiet = s.booted.forall(d => and {
    s.due.get(d) == "none",
    not(s.dirty.get(d)),
    s.seen.get(d) == s.changes.keys(),
  })

  /// SAFETY 3 — once the account is quiet, at most one device holds the
  /// responder: no double answer outside the switch window (ADR-015).
  val oneResponderWhenQuiet = quiet implies
    DEVICES.filter(d => holdsResponder(d)).size() <= 1

  /// SAFETY 4 — a device is active only if a user once chose it (the
  /// setup, a switch): no device takes the role on its own (ADR-015 §2).
  val activeWasChosen = DEVICES.forall(d => s.active.get(d) implies s.chosen.contains(d))

  /// SAFETY 5 — with no holder in the registry, a device that has polled
  /// is in standby and does not hold the responder by the election.
  val noHolderNoActive = s.claim == NOBODY implies
    DEVICES.forall(d => s.due.get(d) == "none" implies not(s.active.get(d)))

  val safety = and {
    ownerByExplicitAct, settledWinnerAnswers, oneResponderWhenQuiet,
    activeWasChosen, noHolderNoActive,
  }

  /// NOT an invariant — the stricter rule one may want: the role is with
  /// the device the user chose last, or with nobody. A deleted row breaks
  /// it: the server falls back to an older claim (`deletedHolderTest`).
  val holderIsLastChoice = s.claim == NOBODY or s.claim == s.lastChoice

  /// NOT an invariant of the shipped design — the stricter rule one may
  /// want: only a REPIN can keep the responder away from a settled
  /// winner. `switchBackTest` shows the trace that breaks it.
  val settledWinnerAnswersUnlessRepinned = DEVICES.forall(d => settled(d) implies {
    val w = ownerChange(s, d, RESPONDER)
    or {
      holdsResponder(d),
      and { w.kind == "repin", w.owner != d, w.owner != NOBODY, not(s.tookAt.get(d).contains(w.id)) },
    }
  })

  // ------------------------------------------------------------------ tests

  /// The first minutes of an account: the initial winner adopts both
  /// records, the other device learns of it and holds nothing.
  run adoptionTest =
    init
      .then(reconcileBy("A", 2))
      .then(deliverTo("B", 2))
      .then(deliverTo("B", 3))
      .then(reconcileBy("B", 4))
      .expect(and {
        safety, quiet,
        holdsResponder("A"), not(holdsResponder("B")),
        s.views.get("B").get(RESPONDER).owner == "A",
        s.views.get("B").get(PINNED).owner == "A",
      })

  /// A switch with both devices awake: the old winner stands down, the
  /// new one answers, the pinned trigger stays where it was.
  run switchTest =
    init
      .then(reconcileBy("A", 2))
      .then(deliverTo("B", 2))
      .then(deliverTo("B", 3))
      .then(switchTo("B"))
      .then(takeoverBy("B", 4))
      .then(standDownBy("A", 4))
      .then(deliverTo("A", 4))
      .then(deliverTo("B", 5))
      .then(reconcileBy("A", 6))
      .then(reconcileBy("B", 6))
      .expect(and {
        safety, quiet,
        holdsResponder("B"), not(holdsResponder("A")),
        s.reg.get("A").get(PINNED).held,
      })

  /// The steps of the 2026-12-09 incident: the old winner starts a
  /// conversation, sleeps; the user switches to the other device before
  /// that write reaches it; the store orders the old write last.
  action incident = reconcileBy("A", 2)
    .then(deliverTo("B", 2))
    .then(deliverTo("B", 3))
    .then(chatStartBy("A", 4))   // the bookkeeping write of the old winner
    .then(switchTo("B"))         // "Use this device", by hand
    .then(takeoverBy("B", 4))    // ranked below the bookkeeping write
    .then(deliverTo("B", 4))     // the late write arrives
    .then(reconcileBy("B", 6))

  /// Whole-record writes: the late bookkeeping write carries `owner`, the
  /// new winner loses the responder and nothing gives it back.
  run incidentWholeRecordTest =
    initWholeRecord
      .then(incident)
      .expect(and {
        settled("B"), not(holdsResponder("B")),
        not(ownerByExplicitAct), not(settledWinnerAnswers),
      })

  /// Field-scoped writes: the same steps, and the new winner answers.
  run incidentFieldScopedTest =
    init
      .then(incident)
      .expect(and { settled("B"), holdsResponder("B"), safety })

  /// KNOWN GAP (ADR-037 §5) — a switch away and back, while the first
  /// device never learned of the switch away. The click on it is a renewed
  /// claim, so it re-stamps the responder; but that stamp and the other
  /// device's takeover stamp are concurrent, and the store may rank the
  /// other one higher. Then the winner gives the responder up. The shipped
  /// invariant allows this (the other stamp is an explicit act); the
  /// stricter rule does not.
  ///
  /// THE REPAIR — a second click, once the other stamp has arrived: the
  /// renewed claim stamps again, now after everything, and the winner
  /// answers.
  run switchBackTest =
    init
      .then(reconcileBy("A", 2))
      .then(deliverTo("B", 2))
      .then(deliverTo("B", 3))
      .then(switchTo("B"))
      .then(takeoverBy("B", 4))    // A is asleep: it never sees this claim
      .then(switchTo("A"))         // back, before A learned of it
      .then(takeoverBy("A", 4))    // the renewed claim, ranked BELOW B's stamp
      .then(deliverTo("A", 4))     // B's takeover stamp arrives at A
      .then(reconcileBy("A", 6))
      .expect(and {
        settled("A"), not(holdsResponder("A")),
        safety,
        not(settledWinnerAnswersUnlessRepinned),
      })
      .then(switchTo("A"))         // the user sees it and clicks again
      .then(takeoverBy("A", 6))
      .then(reconcileBy("A", 7))
      .expect(and {
        settled("A"), holdsResponder("A"),
        safety, settledWinnerAnswersUnlessRepinned,
      })

  /// A click on the device that is already active, with nothing wrong, is
  /// harmless: one more stamp of its own id.
  run renewedClaimTest =
    init
      .then(reconcileBy("A", 2))
      .then(switchTo("A"))
      .then(takeoverBy("A", 4))
      .then(reconcileBy("A", 5))
      .expect(and { settled("A"), holdsResponder("A"), safety })

  /// A new account: the setup claims for the device it runs on, and that
  /// device boots active. A second device boots into standby.
  run setupTest =
    initNew
      .then(setupOn("B"))
      .then(bootOf("B"))
      .then(reconcileBy("B", 2))
      .then(bootOf("A"))
      .then(deliverTo("A", 2))
      .then(deliverTo("A", 3))
      .then(reconcileBy("A", 4))
      .expect(and { safety, quiet, holdsResponder("B"), not(holdsResponder("A")) })

  /// Nobody holds the role: both devices serve, neither is active, and
  /// nothing answers until the user chooses one.
  run noHolderTest =
    initNoHolder
      .then(bootOf("A"))
      .then(bootOf("B"))
      .then(reconcileBy("A", 2))
      .then(reconcileBy("B", 2))
      .expect(and {
        safety, quiet, s.claim == NOBODY,
        not(holdsResponder("A")), not(holdsResponder("B")),
      })
      .then(switchFrom("B", "A"))  // "Use A", from B
      .then(takeoverBy("A", 2))
      .then(reconcileBy("A", 3))
      .expect(and { settled("A"), holdsResponder("A"), safety })

  /// The only claim is on the deleted row: the role goes to nobody.
  run deletedOnlyClaimTest =
    init
      .then(deleteRow("A"))
      .then(standDownBy("A", 2))
      .expect(and { safety, s.claim == NOBODY, not(s.active.get("B")) })

  /// KNOWN GAP (ADR-037 §5) — the user chose A, later B, and deletes the
  /// row of B. The server falls back to the older claim: A takes over,
  /// with no new choice.
  run deletedHolderTest =
    init
      .then(switchTo("B"))
      .then(standDownBy("A", 2))
      .then(takeoverBy("B", 2))    // the store holds one more write now
      .then(deleteRow("B"))
      .expect(and { s.claim == "A", s.due.get("A") == "takeover", not(holderIsLastChoice) })
      .then(takeoverBy("A", 3))
      .then(standDownBy("B", 4))
      .expect(safety)

  /// KNOWN GAP (ADR-037 §5) — the user chooses B while its `anyrt` is
  /// down. B boots active, and the responder still names A: B does not
  /// answer. One more click on B repairs it.
  run chosenWhileDownTest =
    initNew
      .then(setupOn("A"))
      .then(bootOf("A"))
      .then(reconcileBy("A", 2))
      .then(switchFrom("A", "B"))
      .then(deliverTo("B", 2))
      .then(deliverTo("B", 3))
      .then(bootOf("B"))           // A sleeps: it never stands down
      .then(reconcileBy("B", 4))
      .expect(and { settled("B"), not(holdsResponder("B")), safety })
      .then(switchTo("B"))
      .then(takeoverBy("B", 4))
      .then(reconcileBy("B", 5))
      .expect(and { settled("B"), holdsResponder("B"), safety })
}
