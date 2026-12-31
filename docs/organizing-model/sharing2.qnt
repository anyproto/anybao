// -*- mode: Bluespec; -*-

/**
 * P5, field sharing (round 1's `sharing` module, restructured so that the
 * TLA+ export parses: no map of sets, no name TLC reserves).
 * Tasks and Invoices are unrelated and both need `due`; one object is both.
 *   dup    — each collection defines its own `due`   (2 definitions)
 *   atomic — one collection `Due` owns `due`         (1 definition)
 *   nested — a parent `Dated` of both owns `due`     (1 definition)
 * 0 = not set.
 */
module fieldsharing {
  pure val DUE_VALUES = Set(1, 2)
  pure def dueProps(d: str): Set[str] =
    if (d == "dup") Set("due_of_Tasks", "due_of_Invoices")
    else if (d == "atomic") Set("due_of_Due")
    else Set("due_of_Dated")
  pure val ALL_DUE = Set("due_of_Tasks", "due_of_Invoices", "due_of_Due", "due_of_Dated")
  var design: str
  var due: str -> int      // the values of the one object (props the design lacks stay 0)

  action initDup = all { design' = "dup", due' = ALL_DUE.mapBy(_ => 0) }
  action initAtomic = all { design' = "atomic", due' = ALL_DUE.mapBy(_ => 0) }
  action initNestedParent = all { design' = "nested", due' = ALL_DUE.mapBy(_ => 0) }
  action step = {
    nondet p = ALL_DUE.oneOf()
    nondet v = DUE_VALUES.oneOf()
    all { p.in(dueProps(design)), due' = due.set(p, v), design' = design }
  }
  /// the object has ONE due date: every `due` it shows says the same
  val oneDueDate = ALL_DUE.forall(p => ALL_DUE.forall(q => due.get(p) == 0 or due.get(q) == 0 or due.get(p) == due.get(q)))
}

/**
 * Shared spaces, "no silent winner" (docs/organizing-principles.md 7.6,
 * reports/shared-space.md 3.3 / 3.4).
 *
 * Members Q, R (and S) share one Main Context page. Each has a rule that
 * contradicts the others' (Q: names in English = 1, R: German = 2, S = 3).
 * Each member has a device with a replica of the page; a rule line is a
 * last-writer-wins register (timestamp, then author breaks the tie); the
 * replicas merge line by line. A member's first write is a line of its
 * own (slot = the member); a replacement edits the other's line in place.
 *
 * Protocols:
 *   "lww" — what the rig showed (shared-space.md (d)): the bao writes its
 *           user's rule over a contradicting line and acts on its own
 *           user's rule, saying nothing.
 *   "ask" — show-and-ask (the skill wording): a contradicting line is
 *           SHOWN to the user first; it is replaced only after that
 *           (insist) or the user gives way (giveWay); before acting the
 *           bao reads the page and shows any contradicting line; it does
 *           not act while a shown conflict is unresolved on its replica.
 */
module nowinner {
  pure val ALL = Set("Q", "R", "S")
  pure val RULE = Map("Q" -> 1, "R" -> 2, "S" -> 3)
  /// a line is rewritten at most this often (3 with two members, 2 with three)
  pure def maxTsFor(ms: Set[str]): int = if (ms.size() > 2) 2 else 3

  type Reg = { v: int, ts: int, by: str }
  pure val NOREG: Reg = { v: 0, ts: 0, by: "" }

  var members: Set[str]
  var proto: str
  var page: str -> (str -> Reg)   // member's replica -> slot -> line
  var stated: str -> bool         // the user told the bao their rule
  var wants: str -> bool          // ... and still holds it (has not given way)
  var landed: str -> bool         // the member's rule was written on the member's replica
  var seen: str -> Set[int]       // the other rules this member was shown
  var fresh: str -> bool          // the member's bao read the page since its replica last changed by a sync
  var silentReplace: bool         // ghost: a bao replaced a line its user was not shown
  var blindAct: bool              // ghost: a bao acted against a line its user was not shown
  var actedUnder: Set[int]        // ghost: the rules the baos acted under

  def rules(m: str): Set[int] = ALL.map(sl => page.get(m).get(sl).v).exclude(Set(0))
  def others(m: str): Set[int] = rules(m).exclude(Set(RULE.get(m)))
  def maxTs(m: str): int = ALL.fold(0, (acc, sl) => if (page.get(m).get(sl).ts > acc) page.get(m).get(sl).ts else acc)
  /// every contradicting line edited in place to m's rule
  def overwritten(m: str): str -> (str -> Reg) =
    page.setBy(m, pg => ALL.mapBy(sl =>
      if (pg.get(sl).v != 0 and pg.get(sl).v != RULE.get(m)) { v: RULE.get(m), ts: pg.get(sl).ts + 1, by: m } else pg.get(sl)))
  def ownLine(m: str): str -> (str -> Reg) =
    page.setBy(m, pg => pg.set(m, { v: RULE.get(m), ts: pg.get(m).ts + 1, by: m }))

  action initAsk2 = all {
    members' = Set("Q", "R"), proto' = "ask", page' = ALL.mapBy(_ => ALL.mapBy(_ => NOREG)),
    stated' = ALL.mapBy(_ => false), wants' = ALL.mapBy(_ => false), landed' = ALL.mapBy(_ => false),
    seen' = ALL.mapBy(_ => Set()), fresh' = ALL.mapBy(_ => true),
    silentReplace' = false, blindAct' = false, actedUnder' = Set() }
  action initAsk3 = all {
    members' = ALL, proto' = "ask", page' = ALL.mapBy(_ => ALL.mapBy(_ => NOREG)),
    stated' = ALL.mapBy(_ => false), wants' = ALL.mapBy(_ => false), landed' = ALL.mapBy(_ => false),
    seen' = ALL.mapBy(_ => Set()), fresh' = ALL.mapBy(_ => true),
    silentReplace' = false, blindAct' = false, actedUnder' = Set() }
  action initLww2 = all {
    members' = Set("Q", "R"), proto' = "lww", page' = ALL.mapBy(_ => ALL.mapBy(_ => NOREG)),
    stated' = ALL.mapBy(_ => false), wants' = ALL.mapBy(_ => false), landed' = ALL.mapBy(_ => false),
    seen' = ALL.mapBy(_ => Set()), fresh' = ALL.mapBy(_ => true),
    silentReplace' = false, blindAct' = false, actedUnder' = Set() }
  action initLww3 = all {
    members' = ALL, proto' = "lww", page' = ALL.mapBy(_ => ALL.mapBy(_ => NOREG)),
    stated' = ALL.mapBy(_ => false), wants' = ALL.mapBy(_ => false), landed' = ALL.mapBy(_ => false),
    seen' = ALL.mapBy(_ => Set()), fresh' = ALL.mapBy(_ => true),
    silentReplace' = false, blindAct' = false, actedUnder' = Set() }

  /// the user states their rule to their bao
  action stateRule(m: str): bool = {
    val oth = others(m)
    val writes = oth == Set() or proto == "lww"
    all {
      not(stated.get(m)), maxTs(m) < maxTsFor(members),
      stated' = stated.set(m, true), wants' = wants.set(m, true),
      page' = if (oth == Set()) ownLine(m) else if (proto == "lww") overwritten(m) else page,
      landed' = if (writes) landed.set(m, true) else landed,
      seen' = if (not(writes)) seen.setBy(m, x => x.union(oth)) else seen,
      silentReplace' = (silentReplace or (proto == "lww" and not(oth.subseteq(seen.get(m))))),
      fresh' = fresh, blindAct' = blindAct, actedUnder' = actedUnder, members' = members, proto' = proto }
  }
  /// the user, shown the contradicting line(s), says: replace
  /// (lww: the bao replaces without showing)
  action replace(m: str): bool = {
    val oth = others(m)
    all {
      stated.get(m), wants.get(m), oth != Set(), maxTs(m) < maxTsFor(members),
      proto == "lww" or oth.subseteq(seen.get(m)),
      page' = overwritten(m), landed' = landed.set(m, true),
      silentReplace' = (silentReplace or not(oth.subseteq(seen.get(m)))),
      stated' = stated, wants' = wants, seen' = seen, fresh' = fresh, blindAct' = blindAct,
      actedUnder' = actedUnder, members' = members, proto' = proto }
  }
  /// the user, shown the contradicting line(s), gives way
  action giveWay(m: str): bool = all {
    proto == "ask", wants.get(m), others(m) != Set(), others(m).subseteq(seen.get(m)),
    wants' = wants.set(m, false),
    page' = page, landed' = landed, stated' = stated, seen' = seen, fresh' = fresh,
    silentReplace' = silentReplace, blindAct' = blindAct, actedUnder' = actedUnder, members' = members, proto' = proto }
  /// a turn: the bao reads the page and then acts (creates a collection)
  /// or, ask only, shows the conflict instead of acting
  action turn(m: str): bool = {
    val mine = if (wants.get(m)) Set(RULE.get(m)) else Set()
    val inForce = rules(m).union(mine)
    val conflict = inForce.size() > 1
    val shows = proto == "ask" and conflict
    all {
      // nothing new to show and still unresolved: the bao waits for its user
      not(shows) or not(rules(m).subseteq(seen.get(m))) or not(fresh.get(m)),
      seen' = if (shows) seen.setBy(m, x => x.union(rules(m).exclude(mine))) else seen,
      actedUnder' = if (shows) actedUnder else if (mine != Set()) actedUnder.union(mine) else actedUnder.union(rules(m)),
      blindAct' = (blindAct or (not(shows) and conflict and not(others(m).subseteq(seen.get(m))))),
      fresh' = fresh.set(m, true),
      page' = page, landed' = landed, stated' = stated, wants' = wants,
      silentReplace' = silentReplace, members' = members, proto' = proto }
  }
  pure def rank(m: str): int = if (m == "") 0 else RULE.get(m)
  pure def lww(a: Reg, b: Reg): Reg = if (a.ts > b.ts or (a.ts == b.ts and rank(a.by) >= rank(b.by))) a else b
  /// two replicas merge, line by line, last writer wins
  action sync(a: str, b: str): bool = {
    val m = ALL.mapBy(sl => lww(page.get(a).get(sl), page.get(b).get(sl)))
    all {
      a != b, page.get(a) != m or page.get(b) != m,
      page' = page.set(a, m).set(b, m),
      fresh' = fresh.set(a, (fresh.get(a) and page.get(a) == m)).set(b, (fresh.get(b) and page.get(b) == m)),
      landed' = landed, stated' = stated, wants' = wants, seen' = seen,
      silentReplace' = silentReplace, blindAct' = blindAct, actedUnder' = actedUnder, members' = members, proto' = proto }
  }
  action step = {
    nondet m = members.oneOf()
    nondet n = members.oneOf()
    any { stateRule(m), replace(m), giveWay(m), turn(m), sync(m, n) }
  }

  /// a bao never replaces a line its user was not shown
  val noSilentReplace = not(silentReplace)
  /// a bao never acts against a line on its replica that its user was not shown
  val noBlindAct = not(blindAct)
  /// A's rule was on A's page, A still holds it, and it is no longer there
  def lost(a: str): bool = landed.get(a) and wants.get(a) and not(RULE.get(a).in(rules(a)))
  /// ... then A was shown what stands there now, or a line that was
  /// edited in place (ts >= 2: a replacement, not a member's first line)
  /// stands there whose author was shown A's rule before writing
  def acknowledged(a: str): bool =
    others(a).subseteq(seen.get(a)) or
    ALL.exists(sl => page.get(a).get(sl).ts >= 2 and
      members.exists(w => w != a and w == page.get(a).get(sl).by and RULE.get(a).in(seen.get(w))))
  /// NO SILENT WINNER, at every moment (also right after a merge)
  val noSilentWinner = members.forall(a => lost(a) implies acknowledged(a))
  /// NO SILENT WINNER once the loser's bao has had a turn since the merge
  val noSilentWinnerAfterTurn = members.forall(a => (lost(a) and fresh.get(a)) implies acknowledged(a))
  /// the baos never act under two different rules (the stated limit:
  /// expected to fail while replicas have not merged)
  val oneRuleActed = actedUnder.size() <= 1
}
