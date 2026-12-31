// -*- mode: Bluespec; -*-

/**
 * Organizing a space: NESTED collections versus FLAT + ATOMIC collections.
 *
 * The model is the any server's real behaviour, confirmed on rig c
 * (shared/reports/nesting-semantics.md):
 *
 *   - a value is stored on the object under its OWNER collection and is never
 *     removed by any action here;
 *   - an object's effective collections = the ones it was filed into, plus
 *     every collection above them through `parent`; the walk stops at a
 *     deleted collection (the dead id itself stays in the list);
 *   - a value is VISIBLE (shown and writable) iff its owner is in the
 *     object's effective collections, the owner is alive and the property
 *     still exists.
 *
 * The flat + atomic model is the same server with `parent` never used: an
 * object is filed into several collections, a shared field lives in a small
 * "atomic" collection (here `Due`). So one vocabulary serves both; the two
 * models differ only in the start state and in the actions that may happen
 * (modules `nested` and `flat` at the end of the file).
 *
 * Not modelled: the value itself (only "a value is stored"), views, the Bin
 * (observed: binning and restoring change nothing here), sync between
 * devices, depth limits.
 */
module organizing {
  // ------------------------------------------------------------------ setup

  pure val OBJS = Set("acme", "bolt", "proj")
  /// `Leads` does not exist at the start: it is there to be created
  pure val COLLS = Set("Clients", "Enterprise", "Key", "Projects", "Due", "Leads")
  /// each property and the one collection that owns it; `tier` does not
  /// exist at the start
  pure val OWNER = Map(
    "industry" -> "Clients", "tier" -> "Clients", "sla" -> "Enterprise",
    "rep" -> "Key", "due" -> "Due")
  pure val PROPS = OWNER.keys()
  pure val NONE = ""

  /// "every member of the first is a member of the second": what the
  /// nesting Clients > Enterprise > Key says by structure, and what the flat
  /// model can only keep by convention. (Projects, Due) is the atomic
  /// coverage rule: every project carries the shared Due field.
  pure val IMPLIES = Set(("Enterprise", "Clients"), ("Key", "Enterprise"), ("Projects", "Due"))

  type State = {
    alive: Set[str],           // collections that exist
    dead: Set[str],            // deleted collections (cannot come back)
    parent: str -> str,        // NONE = top level; kept when the parent dies
    props: Set[str],           // properties that exist
    deadProps: Set[str],       // deleted properties (a re-add is a new id)
    direct: str -> Set[str],   // object -> collections it was filed into
    stored: Set[(str, str)],   // (object, property): a value is stored
  }

  type Act = { kind: str, obj: str, coll: str, prop: str, to: str }

  // --------------------------------------------------------------- derived

  /// c and the collections above it; stops after a deleted one
  pure def chain(s: State, c: str): Set[str] = {
    val r = 0.to(4).fold({ cur: c, acc: Set() }, (st, _) =>
      if (st.cur == NONE) st
      else if (st.cur.in(s.alive)) { cur: s.parent.get(st.cur), acc: st.acc.union(Set(st.cur)) }
      else { cur: NONE, acc: st.acc.union(Set(st.cur)) })
    r.acc
  }

  /// the collections above c by raw parent links (for the cycle check)
  pure def above(s: State, c: str): Set[str] = {
    val r = 0.to(5).fold({ cur: s.parent.get(c), acc: Set() }, (st, _) =>
      if (st.cur == NONE) st else { cur: s.parent.get(st.cur), acc: st.acc.union(Set(st.cur)) })
    r.acc
  }

  /// `any.collections` of an object
  pure def effective(s: State, o: str): Set[str] =
    s.direct.get(o).map(c => chain(s, c)).flatten()

  pure def members(s: State, c: str): Set[str] = OBJS.filter(o => c.in(effective(s, o)))

  /// the properties whose stored value the object shows
  pure def visible(s: State, o: str): Set[str] =
    PROPS.filter(p => and {
      (o, p).in(s.stored), p.in(s.props),
      OWNER.get(p).in(s.alive), OWNER.get(p).in(effective(s, o)),
    })

  // --------------------------------------------------------------- actions

  pure def act(k: str, o: str, c: str, p: str, t: str): Act = { kind: k, obj: o, coll: c, prop: p, to: t }

  /// what a user or bao may do to an object or to one definition
  pure val OBJECT_ACTS: Set[Act] =
    tuples(OBJS, COLLS).map(((o, c)) => Set(act("assign", o, c, NONE, NONE), act("unassign", o, c, NONE, NONE))).flatten()
      .union(tuples(OBJS, PROPS).map(((o, p)) => act("setValue", o, OWNER.get(p), p, NONE)))
  pure val DEFINITION_ACTS: Set[Act] =
    COLLS.map(c => Set(act("createCollection", NONE, c, NONE, NONE), act("deleteCollection", NONE, c, NONE, NONE))).flatten()
      .union(PROPS.map(p => Set(act("addProperty", NONE, OWNER.get(p), p, NONE), act("deleteProperty", NONE, OWNER.get(p), p, NONE))).flatten())
  /// nested only: nest, move, take out (to = NONE)
  pure val PARENT_ACTS: Set[Act] =
    tuples(COLLS, COLLS.union(Set(NONE))).map(((c, t)) => act("setParent", NONE, c, NONE, t))

  pure val FLAT_ACTS = OBJECT_ACTS.union(DEFINITION_ACTS)
  pure val NESTED_ACTS = FLAT_ACTS.union(PARENT_ACTS)

  pure def allowed(s: State, a: Act): bool =
    if (a.kind == "assign") a.coll.in(s.alive) and not(a.coll.in(s.direct.get(a.obj)))
    else if (a.kind == "unassign") a.coll.in(s.direct.get(a.obj))
    else if (a.kind == "setValue") and {
      not((a.obj, a.prop).in(s.stored)), a.prop.in(s.props),
      a.coll.in(s.alive), a.coll.in(effective(s, a.obj)) }
    else if (a.kind == "createCollection") not(a.coll.in(s.alive.union(s.dead)))
    else if (a.kind == "deleteCollection") a.coll.in(s.alive)
    else if (a.kind == "addProperty") not(a.prop.in(s.props.union(s.deadProps))) and a.coll.in(s.alive)
    else if (a.kind == "deleteProperty") a.prop.in(s.props)
    else and {  // setParent: 409 collection.cycle on itself or anything inside it
      a.coll.in(s.alive), s.parent.get(a.coll) != a.to,
      a.to == NONE or (a.to.in(s.alive) and a.to != a.coll and not(a.coll.in(above(s, a.to)))) }

  pure def apply(s: State, a: Act): State =
    if (a.kind == "assign") { ...s, direct: s.direct.setBy(a.obj, cs => cs.union(Set(a.coll))) }
    else if (a.kind == "unassign") { ...s, direct: s.direct.setBy(a.obj, cs => cs.exclude(Set(a.coll))) }
    else if (a.kind == "setValue") { ...s, stored: s.stored.union(Set((a.obj, a.prop))) }
    else if (a.kind == "createCollection") { ...s, alive: s.alive.union(Set(a.coll)) }
    else if (a.kind == "deleteCollection") { ...s, alive: s.alive.exclude(Set(a.coll)), dead: s.dead.union(Set(a.coll)) }
    else if (a.kind == "addProperty") { ...s, props: s.props.union(Set(a.prop)) }
    else if (a.kind == "deleteProperty") { ...s, props: s.props.exclude(Set(a.prop)), deadProps: s.deadProps.union(Set(a.prop)) }
    else { ...s, parent: s.parent.set(a.coll, a.to) }

  /// the conventions bao has to keep in the flat model (IMPLIES by hand):
  /// file into the wider collection first, never take the wider one away
  /// while the narrower one is still on the object
  pure def keepsConvention(s: State, a: Act): bool =
    if (a.kind == "assign") IMPLIES.forall(((sub, sup)) => a.coll != sub or not(sup.in(s.alive)) or sup.in(s.direct.get(a.obj)))
    else if (a.kind == "unassign") IMPLIES.forall(((sub, sup)) => a.coll != sup or not(sub.in(s.alive)) or not(sub.in(s.direct.get(a.obj))))
    else true

  // ----------------------------------------------------------------- state

  var s: State        // now
  var prev: State     // before the last action
  var last: Act       // the last action
  var acts: Set[Act]  // the actions of this model (fixed by init)
  var kept: bool      // true: only actions that keep the conventions
  var steps: int

  pure val MAX_STEPS = 4
  pure val NOTHING = act("init", NONE, NONE, NONE, NONE)

  pure val BASE: State = {
    alive: Set("Clients", "Enterprise", "Key", "Projects", "Due"), dead: Set(),
    parent: COLLS.mapBy(_ => NONE),
    props: Set("industry", "sla", "rep", "due"), deadProps: Set(),
    direct: OBJS.mapBy(_ => Set()),
    stored: Set(("acme", "industry"), ("acme", "sla"), ("acme", "rep"), ("acme", "due"),
                ("bolt", "industry"), ("bolt", "sla"), ("proj", "due")),
  }
  /// Clients > Enterprise > Key; acme is a key account, bolt an enterprise client
  pure val NESTED0: State = { ...BASE,
    parent: BASE.parent.set("Enterprise", "Clients").set("Key", "Enterprise"),
    direct: Map("acme" -> Set("Key", "Due"), "bolt" -> Set("Enterprise"), "proj" -> Set("Projects", "Due")) }
  /// the same space, flat: every collection is assigned to the object itself
  pure val FLAT0: State = { ...BASE,
    direct: Map("acme" -> Set("Clients", "Enterprise", "Key", "Due"), "bolt" -> Set("Clients", "Enterprise"),
                "proj" -> Set("Projects", "Due")) }

  action initNested = all {
    s' = NESTED0, prev' = NESTED0, last' = NOTHING, acts' = NESTED_ACTS, kept' = false, steps' = 0 }
  action initFlat = all {
    s' = FLAT0, prev' = FLAT0, last' = NOTHING, acts' = FLAT_ACTS, kept' = false, steps' = 0 }
  /// flat, and every action keeps the conventions (what bao is told to do)
  action initFlatKept = all {
    s' = FLAT0, prev' = FLAT0, last' = NOTHING, acts' = FLAT_ACTS, kept' = true, steps' = 0 }

  action step = {
    nondet a = acts.oneOf()
    all {
      steps < MAX_STEPS, allowed(s, a), not(kept) or keepsConvention(s, a),
      s' = apply(s, a), prev' = s, last' = a, acts' = acts, kept' = kept, steps' = steps + 1,
    }
  }

  // ------------------------------------------------------------ properties

  def hidden(o: str): Set[str] = visible(prev, o).exclude(visible(s, o))
  def surfaced(o: str): Set[str] = visible(s, o).exclude(visible(prev, o))
  def changed: Set[str] = OBJS.filter(o => visible(prev, o) != visible(s, o))
  /// the action was on this object, or on the collection that owns p (or on p)
  def aimedAt(o: str, p: str): bool = last.obj == o or last.coll == OWNER.get(p)

  /// P1 no silent hiding: a shown value stops being shown only by an action
  /// on its object or on its owner
  val noSilentHiding = OBJS.forall(o => hidden(o).forall(p => aimedAt(o, p)))
  val noSilentHidingByMove = last.kind != "setParent" or noSilentHiding
  val noSilentHidingByDelete = last.kind != "deleteCollection" or noSilentHiding
  /// P1b no silent surfacing: a stored value that was not shown comes into
  /// view only by an action on its object or on its owner
  val noSilentSurfacing = OBJS.forall(o => surfaced(o).forall(p => aimedAt(o, p)))

  /// P2 locality: the objects whose shown values changed were FILED INTO the
  /// collection acted on (or are the object acted on)
  val blastWithinFiled = changed.subseteq(OBJS.filter(o => o == last.obj or last.coll.in(prev.direct.get(o))))
  /// ... weaker: they were at least effective members of it
  val blastWithinFamily = changed.subseteq(OBJS.filter(o => o == last.obj or last.coll.in(effective(prev, o))))
  /// one action changes what is shown for the values of at most one owner
  val oneOwnerPerAction =
    OBJS.map(o => hidden(o).union(surfaced(o)).map(p => OWNER.get(p))).flatten().size() <= 1

  /// ... the same, for an action on a collection or a property only
  val oneOwnerPerDefinitionAction = last.obj != NONE or oneOwnerPerAction

  /// P3 by structure: the members of a nested collection are members of its
  /// (alive) parent
  val childInParent = s.alive.forall(c =>
    s.parent.get(c) == NONE or not(s.parent.get(c).in(s.alive)) or members(s, c).subseteq(members(s, s.parent.get(c))))
  /// P3 by meaning: every Enterprise client is a Client, every Key account
  /// is an Enterprise client, every project has the Due field
  val coherent = IMPLIES.forall(((sub, sup)) =>
    not(sub.in(s.alive)) or not(sup.in(s.alive)) or members(s, sub).subseteq(members(s, sup)))

  /// P4 reversibility: after a hiding action, ONE action shows again
  /// everything that was shown before
  def restores(a: Act): bool = allowed(s, a) and OBJS.forall(o => visible(prev, o).subseteq(visible(apply(s, a), o)))
  val reversible = OBJS.forall(o => hidden(o) == Set()) or acts.exists(a => restores(a))
  val reversibleUnassign = last.kind != "unassign" or reversible
  val reversibleMove = last.kind != "setParent" or reversible
  val reversibleDeleteCollection = last.kind != "deleteCollection" or reversible
  val reversibleDeleteProperty = last.kind != "deleteProperty" or reversible
  val reversibleUnlessDelete = last.kind.in(Set("deleteCollection", "deleteProperty")) or reversible

  /// no value is ever removed from storage (both models)
  val nothingErased = prev.stored.subseteq(s.stored)
  /// the two start states show exactly the same values
  val sameStart = OBJS.forall(o => visible(NESTED0, o) == visible(FLAT0, o))

}

/// The NESTED model: every action, parents included.
module nested {
  import organizing.*
  action init = initNested
  action go = step
}

/// The FLAT + ATOMIC model: the same world, no parent is ever set.
module flat {
  import organizing.*
  action init = initFlat
  action initKept = initFlatKept
  action go = step
}

/// The tester report PRO-2725 as a test, and the two start states agree.
module reports {
  import organizing.*
  action doIt(a: Act): bool = all {
    allowed(s, a), s' = apply(s, a), prev' = s, last' = a, acts' = acts, kept' = kept, steps' = steps + 1 }
  /// move a sub-collection out of its parent: the parent's values vanish
  /// from every member, and moving it back shows them again
  run pro2725Test = initNested
    .then(doIt(act("setParent", NONE, "Enterprise", NONE, NONE)))
    .expect(hidden("acme") == Set("industry") and hidden("bolt") == Set("industry") and not(noSilentHiding)
            and restores(act("setParent", NONE, "Enterprise", NONE, "Clients")))
  /// the reverse leak: values stored during an earlier stay under a parent
  /// come back into view when the collection is moved under it again
  run resurfaceTest = initNested
    .then(doIt(act("setParent", NONE, "Enterprise", NONE, NONE)))
    .then(doIt(act("setParent", NONE, "Enterprise", NONE, "Clients")))
    .expect(surfaced("bolt") == Set("industry") and not(noSilentSurfacing))
  /// delete the middle collection: the top one's values go too, and no
  /// single action brings back everything
  run deleteMiddleTest = initNested
    .then(doIt(act("deleteCollection", NONE, "Enterprise", NONE, NONE)))
    .expect(hidden("acme") == Set("industry", "sla") and hidden("bolt") == Set("industry", "sla") and not(reversible))
  /// flat: the same delete hides only the deleted collection's own values
  run flatDeleteTest = initFlat
    .then(doIt(act("deleteCollection", NONE, "Enterprise", NONE, NONE)))
    .expect(hidden("acme") == Set("sla") and hidden("bolt") == Set("sla") and noSilentHiding)
  /// flat: nothing stops an Enterprise client from leaving Clients
  run flatDriftTest = initFlat
    .then(doIt(act("unassign", "bolt", "Clients", NONE, NONE)))
    .expect(not(coherent) and hidden("bolt") == Set("industry"))
  run startsAgreeTest = initNested.expect(sameStart)
}

/**
 * P5, field sharing: Tasks and Invoices are unrelated and both need `due`.
 * One object `x` is both a task and an invoice. Three designs:
 *   dup    — each collection defines its own `due`     (2 definitions)
 *   atomic — one collection `Due` owns `due`           (1 definition + 1 filing per object)
 *   nested — a parent `Dated` of both owns `due`       (1 definition, both collections must sit under it)
 * Here the value matters, so this module stores it (0 = not set).
 */
module sharing {
  pure val VALUES = Set(1, 2)
  /// design -> its `due` properties (owner.property)
  pure val DEFS = Map(
    "dup" -> Set("due_of_Tasks", "due_of_Invoices"),
    "atomic" -> Set("due_of_Due"),
    "nested" -> Set("due_of_Dated"))
  var design: str
  var value: str -> int    // the values of x

  action initDup = all { design' = "dup", value' = DEFS.get("dup").mapBy(_ => 0) }
  action initAtomic = all { design' = "atomic", value' = DEFS.get("atomic").mapBy(_ => 0) }
  action initNestedParent = all { design' = "nested", value' = DEFS.get("nested").mapBy(_ => 0) }
  action step = {
    nondet p = DEFS.get(design).oneOf()
    nondet v = VALUES.oneOf()
    all { value' = value.set(p, v), design' = design }
  }
  val definitions = DEFS.get(design).size()
  /// the object has ONE due date: every `due` it shows says the same
  val oneDueDate = value.keys().forall(p => value.keys().forall(q => value.get(p) == 0 or value.get(q) == 0 or value.get(p) == value.get(q)))
}

/**
 * The NESTED model with the any@v1 guard as implemented (program.py:
 * `_nesting_impact`, `_nesting_guard`, patch_collection, delete_collection,
 * remove_from_collection).
 *
 *  - delete_collection, and patch_collection {"parent": …} on a collection
 *    that HAS a parent, first count what the members of the collection lose
 *    (per collection left: the objects that hold a value under it). If that
 *    is not empty the call is refused with the counts and `n` (the number
 *    of objects that lose sight of a value); it goes through only as
 *    `confirm=n`. The interlock is that number and nothing else.
 *    (`tokenFix`, proposed: the confirm value names the counts themselves.)
 *  - remove_from_collection files the object under the nearest parent
 *    first (keep_parent=True, the default; kind "remove");
 *    keep_parent=False is the plain "unassign".
 *  - delete_property, nesting a top-level collection under a parent, and
 *    every other call have no guard.
 *
 * `withUi`: the user (or another member) also acts in the app between
 * bao's calls; those actions are unguarded (`via` = "ui").
 */
module guarded {
  import organizing.*

  var via: str                 // who did the last action: "bao" | "ui"
  var withUi: bool
  var pending: Act             // the call the last refusal was about
  var toldN: int               // the number that refusal named (-1: none)
  var told: Set[(str, int)]    // the counts it named: (collection, objects with values there)
  var confirmedLast: bool      // the last action went through with confirm=n
  var tokenFix: bool           // proposed: confirm must repeat the counts, not only n

  /// _nesting_impact: (object, collection) pairs — the object is a member
  /// of a.coll, leaves `collection` by this action, and holds a value there
  pure def impactPairs(st: State, a: Act): Set[(str, str)] = {
    val after = apply(st, a)
    tuples(members(st, a.coll), COLLS).filter(((o, c)) => and {
      c.in(effective(st, o)),
      not(c.in(effective(after, o))) or (a.kind == "deleteCollection" and c == a.coll),
      PROPS.exists(p => OWNER.get(p) == c and (o, p).in(st.stored)),
    })
  }
  pure def impactText(st: State, a: Act): Set[(str, int)] = {
    val ps = impactPairs(st, a)
    ps.map(((o, c)) => (c, ps.filter(((o2, c2)) => c2 == c).size()))
  }
  pure def impactN(st: State, a: Act): int = impactPairs(st, a).map(((o, c)) => o).size()
  /// the calls that carry the guard
  /// does the confirm value of the pending refusal pass now?
  def passes(a: Act): bool =
    pending == a and (if (tokenFix) told == impactText(s, a) else toldN == impactN(s, a))
  pure def hasGuard(st: State, a: Act): bool =
    a.kind == "deleteCollection" or (a.kind == "setParent" and st.parent.get(a.coll) != NONE)

  /// remove_from_collection(keep_parent=True)
  pure def applyRemove(st: State, a: Act): State = {
    val rest = st.direct.get(a.obj).exclude(Set(a.coll))
    val pid = st.parent.get(a.coll)
    val keep = and { a.coll.in(st.alive), pid != NONE, pid.in(st.alive),
                     not(pid.in(rest.map(c => chain(st, c)).flatten())) }
    { ...st, direct: st.direct.set(a.obj, if (keep) rest.union(Set(pid)) else rest) }
  }
  pure def applyBao(st: State, a: Act): State = if (a.kind == "remove") applyRemove(st, a) else apply(st, a)
  pure def allowedBao(st: State, a: Act): bool =
    if (a.kind == "remove") a.coll.in(st.direct.get(a.obj)) else allowed(st, a)

  pure val BAO_ACTS: Set[Act] = NESTED_ACTS.union(tuples(OBJS, COLLS).map(((o, c)) => act("remove", o, c, NONE, NONE)))

  /// only bao acts; confirm=<n> as implemented
  action init = all {
    s' = NESTED0, prev' = NESTED0, last' = NOTHING, acts' = BAO_ACTS, kept' = false, steps' = 0,
    via' = "bao", withUi' = false, tokenFix' = false, pending' = NOTHING, toldN' = -1, told' = Set(), confirmedLast' = false }
  /// bao and the user in the app; confirm=<n> as implemented
  action initUi = all {
    s' = NESTED0, prev' = NESTED0, last' = NOTHING, acts' = BAO_ACTS, kept' = false, steps' = 0,
    via' = "bao", withUi' = true, tokenFix' = false, pending' = NOTHING, toldN' = -1, told' = Set(), confirmedLast' = false }
  /// only bao acts; proposed: the confirm token names the counts
  action initFix = all {
    s' = NESTED0, prev' = NESTED0, last' = NOTHING, acts' = BAO_ACTS, kept' = false, steps' = 0,
    via' = "bao", withUi' = false, tokenFix' = true, pending' = NOTHING, toldN' = -1, told' = Set(), confirmedLast' = false }
  /// bao and the user in the app; proposed token
  action initUiFix = all {
    s' = NESTED0, prev' = NESTED0, last' = NOTHING, acts' = BAO_ACTS, kept' = false, steps' = 0,
    via' = "bao", withUi' = true, tokenFix' = true, pending' = NOTHING, toldN' = -1, told' = Set(), confirmedLast' = false }

  /// a call that the guard does not stop (no guard, or nothing would be hidden)
  action baoPlain(a: Act): bool = all {
    allowedBao(s, a), not(hasGuard(s, a)) or impactPairs(s, a) == Set(),
    s' = applyBao(s, a), prev' = s, last' = a, via' = "bao", confirmedLast' = false,
    pending' = pending, toldN' = toldN, told' = told }
  /// the guard refuses: nothing changes, the answer names the counts and n
  action baoRefused(a: Act): bool = all {
    allowedBao(s, a), hasGuard(s, a), impactPairs(s, a) != Set(),
    not(passes(a)),
    s' = s, prev' = s, last' = NOTHING, via' = "bao", confirmedLast' = false,
    pending' = a, toldN' = impactN(s, a), told' = impactText(s, a) }
  /// the same call again with confirm=<the number the refusal named>
  action baoConfirmed(a: Act): bool = all {
    allowedBao(s, a), hasGuard(s, a), impactPairs(s, a) != Set(),
    passes(a),
    s' = applyBao(s, a), prev' = s, last' = a, via' = "bao", confirmedLast' = true,
    pending' = NOTHING, toldN' = -1, told' = told }
  /// the user in the app: no guard
  action ui(a: Act): bool = all {
    withUi, a.kind != "remove", allowed(s, a),
    s' = apply(s, a), prev' = s, last' = a, via' = "ui", confirmedLast' = false,
    pending' = pending, toldN' = toldN, told' = told }

  action go = {
    nondet a = acts.oneOf()
    all {
      steps < MAX_STEPS,
      any { baoPlain(a), baoRefused(a), baoConfirmed(a), ui(a) },
      acts' = acts, kept' = kept, steps' = steps + 1, withUi' = withUi, tokenFix' = tokenFix,
    }
  }

  /// bao took the object out of exactly the collection that owns the value
  def direct(o: str, p: str): bool = last.obj == o and last.coll == OWNER.get(p)
  /// the refusal named the owner with at least as many objects as now lose it
  def announced(o: str, p: str): bool = confirmedLast and
    told.exists(((c, k)) => c == OWNER.get(p) and k >= OBJS.filter(o2 => hidden(o2).exists(p2 => OWNER.get(p2) == c)).size())

  /// G1 no silent hiding THROUGH any@v1: a value stops being shown by a
  /// call of bao only when bao took its object out of its owner, or a
  /// refusal named that owner and that many objects first
  val guardedNoSilentHiding = via != "bao" or OBJS.forall(o => hidden(o).forall(p => direct(o, p) or announced(o, p)))
  /// ... leaving out the two calls that have no guard by design
  val guardedExceptDeleteProperty = last.kind == "deleteProperty" or guardedNoSilentHiding
  val guardedExceptUnguarded = last.kind.in(Set("deleteProperty", "unassign")) or guardedNoSilentHiding
  /// the guard alone: what delete_collection / a move hides was announced
  val guardSound = not(last.kind.in(Set("deleteCollection", "setParent"))) or guardedNoSilentHiding
  /// G2 a confirmed call does what the refusal said (same counts)
  val confirmIsFresh = not(confirmedLast) or told == impactText(prev, last)
  /// G3 no silent surfacing through any@v1 (nesting under a parent has no guard)
  val guardedNoSilentSurfacing = via != "bao" or OBJS.forall(o => surfaced(o).forall(p => direct(o, p)))
  /// G4 remove_from_collection (keep_parent=True) touches one owner
  val removeOneOwner = last.kind != "remove" or oneOwnerPerAction
}
