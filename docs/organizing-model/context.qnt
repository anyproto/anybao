// -*- mode: Bluespec; -*-

/**
 * The Main Context page under two devices (any@v1 `ensure_space_context`).
 *
 * What the code does (program.py, ensure_space_context):
 *   1. ensure the derived bundle `bao.context/v1` -> the same root id on
 *      every device, computed offline (so there is always ONE page);
 *   2. read the body; 3. if it is blank, PUT the skeleton.
 * Steps 2 and 3 are two calls with no `ifVersion` between them.
 *
 * The body is a set of block records that sync as a CRDT: blocks written on
 * two devices are both kept (union), a delete is a tombstone that syncs.
 * `PUT` diffs the given text against the blocks the device holds NOW: what
 * is not in the text is deleted (docs/03-api.md, Versions and conflicts).
 *
 * ASSUMPTION (not verified on a rig: one device per rig): the blocks a PUT
 * inserts get fresh ids, so two devices that both seed leave two skeletons.
 *
 * Blocks: 1 = the skeleton written by device A, 2 = the skeleton written by
 * device B (one block stands for the five headings), 3 = the user's
 * "Do not" line.
 */
module context {
  pure val DEVICES = Set("A", "B")
  pure val SKEL = Map("A" -> 1, "B" -> 2)
  pure val SKELS = Set(1, 2)
  pure val DONOT = 3
  pure val MAX_ENSURES = 2

  type Replica = { blocks: Set[int], tombs: Set[int] }

  var rep: str -> Replica
  var pc: str -> str            // "idle" | "read" (between the read and the PUT)
  var sawEmpty: str -> bool     // what the read of step 2 saw
  var sawRep: str -> Replica    // the body version of that read
  var runs: str -> int
  /// "current" = today's code; "ifVersion" = the PUT carries the version of
  /// the read; "heal" = ifVersion + a repair that keeps the lowest skeleton;
  /// "healOwn" = ifVersion + a repair that keeps this device's own skeleton
  var design: str

  pure def shown(r: Replica): Set[int] = r.blocks.exclude(r.tombs)
  pure def skeletons(r: Replica): Set[int] = shown(r).intersect(SKELS)
  pure def lowest(xs: Set[int]): Set[int] = xs.filter(x => xs.forall(y => x <= y))

  /// PUT skeleton: keep one skeleton if the body has one (same text ->
  /// unchanged), else insert this device's; delete every other block
  pure def putSkeleton(r: Replica, d: str): Replica =
    if (skeletons(r) != Set()) { ...r, tombs: r.tombs.union(shown(r).exclude(lowest(skeletons(r)))) }
    else { blocks: r.blocks.union(Set(SKEL.get(d))), tombs: r.tombs.union(shown(r)) }

  pure val EMPTY: Replica = { blocks: Set(), tombs: Set() }
  action init = all {
    rep' = DEVICES.mapBy(_ => EMPTY), pc' = DEVICES.mapBy(_ => "idle"), sawEmpty' = DEVICES.mapBy(_ => false),
    sawRep' = DEVICES.mapBy(_ => EMPTY), runs' = DEVICES.mapBy(_ => 0), design' = "current" }
  action initIfVersion = all {
    rep' = DEVICES.mapBy(_ => EMPTY), pc' = DEVICES.mapBy(_ => "idle"), sawEmpty' = DEVICES.mapBy(_ => false),
    sawRep' = DEVICES.mapBy(_ => EMPTY), runs' = DEVICES.mapBy(_ => 0), design' = "ifVersion" }
  action initHeal = all {
    rep' = DEVICES.mapBy(_ => EMPTY), pc' = DEVICES.mapBy(_ => "idle"), sawEmpty' = DEVICES.mapBy(_ => false),
    sawRep' = DEVICES.mapBy(_ => EMPTY), runs' = DEVICES.mapBy(_ => 0), design' = "heal" }
  action initHealOwn = all {
    rep' = DEVICES.mapBy(_ => EMPTY), pc' = DEVICES.mapBy(_ => "idle"), sawEmpty' = DEVICES.mapBy(_ => false),
    sawRep' = DEVICES.mapBy(_ => EMPTY), runs' = DEVICES.mapBy(_ => 0), design' = "healOwn" }

  /// step 2 of ensure: read the body
  action ensureRead(d: str): bool = all {
    pc.get(d) == "idle", runs.get(d) < MAX_ENSURES,
    pc' = pc.set(d, "read"), sawEmpty' = sawEmpty.set(d, shown(rep.get(d)) == Set()),
    sawRep' = sawRep.set(d, rep.get(d)), runs' = runs.set(d, runs.get(d) + 1),
    rep' = rep, design' = design }
  /// step 3 of ensure: PUT the skeleton if the read saw a blank body
  action ensureWrite(d: str): bool = all {
    pc.get(d) == "read",
    val conflict = design != "current" and rep.get(d) != sawRep.get(d)   // 409 markdown.conflict: write nothing
    rep' = if (sawEmpty.get(d) and not(conflict)) rep.set(d, putSkeleton(rep.get(d), d)) else rep,
    pc' = pc.set(d, "idle"), sawEmpty' = sawEmpty, sawRep' = sawRep, runs' = runs, design' = design }
  /// the user writes a "Do not" line on a device that shows a skeleton
  action userDoNot(d: str): bool = all {
    skeletons(rep.get(d)) != Set(), DEVICES.forall(e => not(DONOT.in(rep.get(e).blocks))),
    rep' = rep.setBy(d, r => { ...r, blocks: r.blocks.union(Set(DONOT)) }),
    pc' = pc, sawEmpty' = sawEmpty, sawRep' = sawRep, runs' = runs, design' = design }
  /// the two devices sync (never, late or often: "offline" is no sync)
  action sync = {
    val m = { blocks: rep.get("A").blocks.union(rep.get("B").blocks), tombs: rep.get("A").tombs.union(rep.get("B").tombs) }
    all { rep.get("A") != m or rep.get("B") != m, rep' = DEVICES.mapBy(_ => m),
          pc' = pc, sawEmpty' = sawEmpty, sawRep' = sawRep, runs' = runs, design' = design }
  }
  /// the repair: two skeletons on the page -> delete all but one
  action heal(d: str): bool = all {
    design.in(Set("heal", "healOwn")), skeletons(rep.get(d)).size() > 1,
    val keep = if (design == "heal") lowest(skeletons(rep.get(d))) else Set(SKEL.get(d))
    rep' = rep.setBy(d, r => { ...r, tombs: r.tombs.union(skeletons(r).exclude(keep)) }),
    pc' = pc, sawEmpty' = sawEmpty, sawRep' = sawRep, runs' = runs, design' = design }

  action step = {
    nondet d = DEVICES.oneOf()
    any { ensureRead(d), ensureWrite(d), userDoNot(d), heal(d), sync }
  }

  /// at most one skeleton on the page, on every device
  val oneSkeleton = DEVICES.forall(d => skeletons(rep.get(d)).size() <= 1)
  /// the user's "Do not" line is never deleted
  val doNotKept = DEVICES.forall(d => not(DONOT.in(rep.get(d).tombs)))
  /// a page that was seeded never shows no skeleton at all
  val skeletonStays = DEVICES.forall(d => rep.get(d).blocks.intersect(SKELS) == Set() or skeletons(rep.get(d)) != Set())
  /// with all three
  val safety = oneSkeleton and doNotKept and skeletonStays
}
