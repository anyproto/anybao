// -*- mode: Bluespec; -*-

/**
 * The Main Context page: conditional seed + the HEAL rule for doubled
 * headings, N devices (any@v1 `_seed_context`, `_heal_context`).
 *
 * Document. Every seed writes the same headings at the same positions, so
 * after a merge the copies of one heading sit side by side, ordered by
 * block id: H1 copy 1, H1 copy 2, ..., H2 copy 1, H2 copy 2, ...
 * (copy c = the one device c wrote). A line of heading h has a SLOT k: it
 * sorts after copy k and before copy k+1 of h. A line typed by a device
 * that shows only its own copy lands after ALL copies (slot N: its position
 * is strictly between its heading and the next one); a line typed in the
 * doubled view under an earlier copy gets a lower slot. The model allows
 * every slot the writer's view permits.
 * "The lines under a copy" (what the rule reads) = the lines up to the next
 * shown heading block. A line whose copies <= its slot are all deleted
 * falls under the block before it: the last copy of the heading before, or
 * no heading at all ("orphan").
 *
 * Sync: blocks and deletes are both kept (union of blocks, union of
 * tombstones), pairwise between any two devices, in any order, any time.
 *
 * Seed (`_seed_context`): read body + version; if blank, PUT the headings
 * with ifVersion; a change since the read = 409 = write nothing.
 *
 * Heal rules (variable `rule`):
 *   "impl"     as implemented: of the copies of one heading the first WITH
 *              lines stays (the first of all when none has); a copy is
 *              deleted only when it has no lines.
 *   "first"    the first copy stays, a later copy is deleted only when it
 *              has no lines.
 *   "firstAll" the first copy stays, EVERY later copy is deleted (its
 *              lines then sit under the first copy of the same heading).
 * Not modelled: the append seed of a server that reports no version; the
 * user deleting or retyping a heading; headings the user adds; a user edit
 * landing between heal's read and its deletes on the SAME device.
 */
module heal {
  pure val N = 2
  pure val DEV = 1.to(N)
  pure val HEADS = Set(1, 2)
  pure val MAX_LINES = 2

  // heading copy (h, c); line (h, slot, writer)
  type Rep = { heads: Set[(int, int)], lines: Set[(int, int, int)], htomb: Set[(int, int)], ltomb: Set[(int, int, int)] }

  var rep: int -> Rep
  var pc: int -> str        // "idle" | "read" (between the seed's GET and PUT)
  var saw: int -> Rep       // the version the GET returned
  var rule: str

  pure def sh(r: Rep): Set[(int, int)] = r.heads.exclude(r.htomb)
  pure def sl(r: Rep): Set[(int, int, int)] = r.lines.exclude(r.ltomb)
  pure def blank(r: Rep): bool = sh(r) == Set() and sl(r) == Set()
  pure def copies(r: Rep, h: int): Set[int] = sh(r).filter(x => x._1 == h).map(x => x._2)
  pure def minOf(s: Set[int]): int = s.fold(N + 1, (a, b) => if (b < a) b else a)
  pure def maxOf(s: Set[int]): int = s.fold(0, (a, b) => if (b > a) b else a)
  /// the copy of h a line in slot k sits under (0 = none left: orphan)
  pure def under(r: Rep, h: int, k: int): int = maxOf(copies(r, h).filter(c => c <= k))
  /// what the rule reads: does a line sit under copy c of h (own lines, or
  /// orphans of the next heading when c is the last copy of h)
  pure def hasLines(r: Rep, h: int, c: int): bool = or {
    sl(r).exists(l => l._1 == h and under(r, h, l._2) == c),
    c == maxOf(copies(r, h)) and sl(r).exists(l => l._1 == h + 1 and under(r, h + 1, l._2) == 0)
  }
  pure def keepOf(r: Rep, h: int, rl: str): int = {
    val withL = copies(r, h).filter(c => hasLines(r, h, c))
    if (rl == "impl" and withL != Set()) minOf(withL) else minOf(copies(r, h))
  }
  pure def healed(r: Rep, rl: str): Rep = {
    val del = sh(r).filter(x => and {
      copies(r, x._1).size() > 1, x._2 != keepOf(r, x._1, rl),
      rl == "firstAll" or not(hasLines(r, x._1, x._2)) })
    { ...r, htomb: r.htomb.union(del) }
  }
  pure def merge(a: Rep, b: Rep): Rep =
    { heads: a.heads.union(b.heads), lines: a.lines.union(b.lines), htomb: a.htomb.union(b.htomb), ltomb: a.ltomb.union(b.ltomb) }

  pure val EMPTY: Rep = { heads: Set(), lines: Set(), htomb: Set(), ltomb: Set() }
  action initImpl = all {
    rep' = DEV.mapBy(_ => EMPTY), pc' = DEV.mapBy(_ => "idle"), saw' = DEV.mapBy(_ => EMPTY), rule' = "impl" }
  action initFirst = all {
    rep' = DEV.mapBy(_ => EMPTY), pc' = DEV.mapBy(_ => "idle"), saw' = DEV.mapBy(_ => EMPTY), rule' = "first" }
  action initFirstAll = all {
    rep' = DEV.mapBy(_ => EMPTY), pc' = DEV.mapBy(_ => "idle"), saw' = DEV.mapBy(_ => EMPTY), rule' = "firstAll" }

  action seedRead(d: int): bool = all {
    pc.get(d) == "idle", blank(rep.get(d)), not(rep.get(d).heads.contains((1, d))),
    pc' = pc.set(d, "read"), saw' = saw.set(d, rep.get(d)), rep' = rep, rule' = rule }
  action seedWrite(d: int): bool = all {
    pc.get(d) == "read",
    rep' = if (rep.get(d) == saw.get(d))
             rep.setBy(d, r => { heads: r.heads.union(HEADS.map(h => (h, d))), lines: r.lines,
                                 htomb: r.htomb.union(sh(r)), ltomb: r.ltomb.union(sl(r)) })
           else rep,                       // 409 markdown.conflict: nothing written
    pc' = pc.set(d, "idle"), saw' = saw, rule' = rule }
  /// the user (or bao) on device d types a line under copy c of heading h
  action write(d: int, h: int, c: int, k: int): bool = all {
    copies(rep.get(d), h).contains(c), k >= c, copies(rep.get(d), h).forall(c2 => c2 <= c or c2 > k),
    DEV.forall(e => not(rep.get(e).lines.contains((h, k, d)))),
    DEV.map(e => rep.get(e).lines).flatten().size() < MAX_LINES,
    rep' = rep.setBy(d, r => { ...r, lines: r.lines.union(Set((h, k, d))) }),
    pc' = pc, saw' = saw, rule' = rule }
  action healAct(d: int): bool = all {
    healed(rep.get(d), rule) != rep.get(d),
    rep' = rep.set(d, healed(rep.get(d), rule)), pc' = pc, saw' = saw, rule' = rule }
  action sync(a: int, b: int): bool = {
    val m = merge(rep.get(a), rep.get(b))
    all { a < b, rep.get(a) != m or rep.get(b) != m,
          rep' = rep.set(a, m).set(b, m), pc' = pc, saw' = saw, rule' = rule }
  }
  action step = {
    nondet d = DEV.oneOf()
    nondet e = DEV.oneOf()
    nondet h = HEADS.oneOf()
    nondet c = DEV.oneOf()
    nondet k = DEV.oneOf()
    any { seedRead(d), seedWrite(d), write(d, h, c, k), healAct(d), sync(d, e) }
  }

  val all_ = DEV.fold(EMPTY, (m, d) => merge(m, rep.get(d)))
  val views = DEV.map(d => rep.get(d)).union(Set(all_))
  pure def zeroFree(r: Rep): bool = HEADS.forall(h => r.heads.exists(x => x._1 == h) implies copies(r, h) != Set())
  pure def noOrphan(r: Rep): bool = sl(r).forall(l => under(r, l._1, l._2) != 0)

  /// S1 no line is ever deleted
  val linesKept = views.forall(r => r.ltomb == Set())
  /// S2 a heading that was written never has zero copies left
  val neverZero = views.forall(r => zeroFree(r))
  /// S3 a line always sits under a copy of the heading it was written under
  val lineInSection = views.forall(r => noOrphan(r))
  /// C1 the rule gives a stable result: healing twice = healing once
  val healIdempotent = views.forall(r => healed(healed(r, rule), rule) == healed(r, rule))
  /// quiet: every device holds the same document, no seed in flight, heal has nothing to do
  val quiet = and { DEV.forall(d => rep.get(d) == all_ and pc.get(d) == "idle"), healed(all_, rule) == all_ }
  /// P1 once quiet, no heading has a copy with no lines beside another copy
  val noEmptyDouble = quiet implies HEADS.forall(h => copies(all_, h).size() > 1 implies copies(all_, h).forall(c => hasLines(all_, h, c)))
  /// P2 once quiet, every heading is there once
  val noDouble = quiet implies HEADS.forall(h => copies(all_, h).size() <= 1)
  /// C2 healing the merged document on any device gives a safe document (the common end state)
  val endSafe = zeroFree(healed(all_, rule)) and noOrphan(healed(all_, rule))
  /// everything at once (used for the wide N=3 run of the proposed rule)
  val allHold = and { linesKept, neverZero, lineInSection, healIdempotent, endSafe, noEmptyDouble, noDouble }
}
