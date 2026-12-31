# Formal model, round 2: heal rule, shared rules, nesting guard, drift, exclusivity

Files: `anybao/docs/organizing-model/` — `heal.qnt`, `run_heal.py`, `results-heal.txt` (item 1); `organizing.qnt` modules and
result files named in §2 and §3; `lean/` (items 4, 5); `README.md` has the exact command per property. Round 1: `reports/formal-model.md`.

## One page

| # | Property | Verdict | Bounds | Shortest counterexample |
|---|---|---|---|---|
| 1 | Heal rule **as implemented**: no user line is ever deleted | holds | TLC, whole state space: 2 devices × 2 headings × 2 lines (1,140 states); 3 devices × 1 heading × 2 lines (92,321 states) | — |
| 1 | as implemented: a heading never has zero copies | **violated** | same | 8 steps: both seed, sync; A heals (no lines: keeps copy 1, deletes copy 2); a line is typed on B under copy 2; B heals (copy 2 has the line: keeps it, deletes copy 1); sync → **no "Purpose" heading left, the line sits above all headings** |
| 1 | as implemented: a line stays under its own heading | **violated** | same | 8 steps: A types a line between the two copies of "Do not"; B, which has a line under copy 2 only, heals and deletes copy 1; sync → A's line now reads as part of the section before |
| 1 | as implemented: empty doubles are removed once quiet | holds | same | — (two copies that both hold lines stay doubled, as designed) |
| 1 | all devices end with the same page | holds by construction (the merge is a union of blocks and deletes; heal reads only the page; healing twice = healing once, checked) | same | — |
| 1 | **Proposed rule** ("the first copy stays, every later copy next to it is deleted"): all of the above, and no double is left at all | **holds** | 896 states (2 devices); 74,118 states (3 devices, the seven properties checked as one conjunction) | — |
| 1 | Half-way rule ("first copy stays, later copies deleted only when empty") | safe, but **doubles stay** in the common case | same | 7 steps: lines typed before the sync sit under the last copy; the first copy is empty and kept, the last has lines and is kept |
| 2 | Shared rules, show-and-ask: bao never replaces a line its user was not shown; never acts against an unseen line | holds | TLC, whole state space: 2 members (679 states), 3 members (524,134 states) | — |
| 2 | show-and-ask: a member whose rule was replaced is shown the replacement at their bao's next turn at the latest | holds | same | — |
| 2 | show-and-ask: no silent winner **at every moment** | holds for 2 members; **violated for 3** | same | 9 steps: Q and R are each shown S's line and both replace it at once; the merge keeps R's; Q's rule is gone, R never saw it, Q has not yet been shown R's (Q's next turn shows it) |
| 2 | show-and-ask: baos never act under two different rules | **violated** (stated limit) | same | 4 steps: both members state a rule and act before any sync |
| 2 | last writer wins with no protocol (observed behaviour) | **all violated** | 2 members | 4 steps: Q's bao writes "English"; sync; R's bao edits the line without showing R; sync → Q's page says "German" |
| 3 | Nesting guard as implemented: no silent hiding through any@v1 | **violated** | TLC, every sequence of up to 4 calls, ~792,000 states | 1 call: `remove_from_collection(acme, Key, keep_parent=False)` hides Clients', Enterprise's and Key's values, no refusal |
| 3 | guard: what a confirmed call hides was announced | **violated** | same | 4 bao-only calls: file acme into Clients; `delete_collection(Enterprise)` refused "Clients: 1, Enterprise: 2", n=2; remove acme from Clients; `delete_collection(Enterprise, confirm=2)` accepted — Clients' values hidden on 2 objects, 1 was announced |
| 3 | guard with the proposed confirm value (per-collection counts): every hiding by delete_collection or a move was announced | holds, for bao alone (792,121 states) and for bao + unguarded app user (2,901,380 states) | same | — |
| 3 | default `remove_from_collection` touches one owner's values | holds | same (792,624 states) | — |
| 3 | no silent surfacing of old values | **violated** | same | 2 calls: remove acme from Key with `keep_parent=False`; file it into Enterprise → Clients.industry shows again, no notice |
| 3 | "no hiding without a user turn in between" | today's design: **no** (by construction, not model-checked) | — | 2 calls in one run: the refusal hands out n, the same run replays it |
| 4 | Flat + atomic, two conventions: every Enterprise member is a Clients member | **proved** (Lean 4, `coherent_invariant`) | any number of objects, collections, recorded pairs; any number of bao's actions on one device | — |
| 4 | the same under a UI filing, an unchecked pair, or a two-device merge | **violated** (proved: `ui_assign_breaks`, `ui_unassign_breaks`, `unchecked_record_breaks`, `merge_breaks`) | — | one action each; merge: A removes Clients from o, B files o into Enterprise, both legal, merged: o in Enterprise only |
| 4 | chain Key ⊆ Enterprise ⊆ Clients after deleting Enterprise | **outer pair no longer enforced** (`delete_middle_drops_chain`) | — | delete Enterprise, then file a Key account that is not a Client |
| 5 | One object, one type: "one thing is two kinds" without a duplicate | **impossible** (proved: `excl_two_kinds_needs_duplicate`); additive: possible (`additive_represents_all`) | any sizes | — |
| 5 | One object, one type: "kind changes later" | possible, but the old kind's values are hidden in the same step (`excl_retype_hides_old`); additive: nothing hidden (`additive_add_hides_nothing`), both field sets can show (`additive_can_show_both`) | any sizes | — |

## 1. The heal rule (`heal.qnt`)

**Model.** N devices, each with its copy of the page; sync is pairwise, any time, any order, and keeps every block and every delete.
Seed = read, then a conditional PUT of the headings (a change since the read → 409 → nothing written). Every seed writes the same
headings at the same positions, so after a merge the copies of one heading sit side by side in block-id order, the same order on
every device. A line has a slot: a line typed while the device shows one copy lands after ALL copies of that heading (its position
is between its heading and the next heading); a line typed in the doubled view can land between two copies. Heal runs on any device
at any time on what that device holds. TLC explores every reachable state (no step bound).

**Why the implemented rule fails.** Which copy "has lines" depends on which lines the device has received. Two devices that hold
different lines pick different copies to keep, each deletes the other's, and the deletes merge. Reading only the document makes
the rule the same on every device, but the documents are not the same until sync. Every step of the trace is ordinary: device A
runs `ensure_space_context` before it receives a line that device B's user typed under the doubled heading.

```
neverZero, rule as implemented (results-heal.txt; H<heading>.<copy>):
 4. dev1: H1.1 H2.1            | dev2: H1.2 H2.2                     both seeded, not synced
 5. dev1: H1.1 H1.2 H2.1 H2.2  | dev2: H1.1 H1.2 H2.1 H2.2           sync: doubled
 6. dev1: H1.1 H2.1            | dev2: H1.1 H1.2 H2.1 H2.2           dev1 heals: keeps the first copies
 7. dev1: H1.1 H2.1            | dev2: H1.1 H1.2 line H2.1 H2.2      a line is typed on dev2 under H1.2
 8. dev1: H1.1 H2.1            | dev2: H1.2 line H2.1                dev2 heals: H1.2 has the line, H1.1 is deleted
    after sync:  line H2.1     — heading 1 is gone on every device
```

**Minimal change.** Keep the first copy, always; delete every later copy of the same heading that directly follows a copy of it
(only lines between them). The lines of a deleted copy then sit under the first copy — same heading text, nothing moves to another
section, no line is touched. Which copy stays no longer depends on lines, so all devices delete the same blocks. Proposed code,
`_heal_context` in `programs/any@v1/program.py`, replacing everything from `copies, cur = {}, None` to `return n`:

```python
        copies, prev = {}, None   # heading key -> [(block id, the heading before it is a copy of it)]
        for r in rows:
            if r.get("type") == "heading":
                key = ((r.get("style") or {}).get("level"),
                       (r.get("text") or "").strip().lower())
                copies.setdefault(key, []).append((r.get("id"), prev == key))
                prev = key
        n = 0
        for group in copies.values():
            for bid, follows_copy in group[1:]:
                if not follows_copy:
                    break   # another heading sits between: deleting would move lines to it
                if bid:
                    self.delete_block(space, oid, bid)
                    n += 1
        return n
```
Docstring / `ANYV1.md` wording: "of the copies of one heading that sit side by side, the first stays and the others are deleted;
their lines then sit under the first. Copies with another heading between them are left for the user."

**Caveats.** (a) Assumed, not verified on two real devices: seeds give equal positions and `sort=["nav.pos","id"]` gives the same
order everywhere; if a server orders equal positions differently per device, no document-only rule converges. (b) Not modelled:
the append seed of a server with no `version` (its headings land after the other device's whole skeleton, so copies are not side
by side; the proposed rule then deletes nothing and the doubles stay, the implemented rule can move a line to another section);
the second conditional PUT of the caller's `markdown`; a user deleting or retyping a heading; a line typed on the same device
between heal's read and its deletes. (c) Progress is checked as a state property ("once all devices hold the same page and heal
has nothing to do, no double is left"), not as a liveness property under fairness; heal runs only when `ensure_space_context` is
called, so a page nobody calls it on stays doubled. (d) 3 devices were checked with one heading (two headings: not finished in time).

## 2. Shared spaces: no silent winner (`sharing2.qnt`, `results-sharing.txt`)

Each member has a replica; a rule line is a last-writer-wins register merged per line. "Acknowledged" = the loser was shown what now
stands, or the replacement was made in place by a member who had been shown the loser's rule. Round 1's `sharing` module failed to
export because of its `DEFS` map; it is restructured as `fieldsharing` and now exhaustive (duplicate: violated in 2 steps; atomic
and nested hold). Under show-and-ask the two protocol properties hold for 2 and 3 members. What the protocol cannot give: with three
members, two replacements of one line at the same moment leave one loser unseen until that member's bao next runs; and members who
have not synced each act on their own rule. So the honest wording of the principle is "never replaced without being shown at the
next turn", not "at every moment". Re-runs: the 3-member checks were killed by the memory guard on the check machine and re-run alone at 17:37; the logs are the clean runs.

## 3. The nesting guard (`organizing.qnt` module `guarded`, `results-guard.txt`)

Modelled from `program.py` (`_nesting_guard` 4490–4553, `patch_collection` 4628–4638, `delete_collection` 5339–5343,
`remove_from_collection` 5380–5419). **User actions in the app are unguarded** and stay so; the guarantee is about calls bao makes.

**any@v1 paths that still hide values with no refusal:**
- `remove_from_collection(..., keep_parent=False)` (5380/5412): 1 call, three owners' values.
- `delete_property` (5285–5300): docstring only. `delete_type` (5305–5318) and `set_type` (5351–5362): the old type's values are orphaned (types are not in the model; from code reading).
- `delete_collection` / move with a stale `confirm=<n>`: `confirm != n` compares only the object count (4548).
- The guard reads the cached catalog (`_parent_map`, 4471) and counts only the first 1000 members (4498).
- `patch_collection` nesting a top-level collection (4631) skips the guard; it cannot hide, but old values surface with no notice.
- Checked and clean: no other route writes `parentId` (`_patch_def` 4417–4421 only via `patch_collection`; `create_collection` never re-parents, 4722); a `defaultType` change hides nothing; deleting an object's last collection is the default remove (one owner).

**confirm is not an interlock against the model itself.** Two designs, argued on the model's structure, not model-checked (the
module has no user-turn variable; this is the open item for round 3):
(a) today — the number comes from the refusal and the same run may send it back: refuse → confirm is a legal 2-call path, so "no
hiding without a user turn in between" does not hold; the interlock only forces a second call.
(b) `confirm` accepted only against a refusal recorded in an EARLIER run: every guarded hiding then has a user turn between refusal
and action, so the property holds for guarded calls — and only for them: `delete_property`, `delete_type`, `set_type` and
`keep_parent=False` need the same refusal first.

Proposed change, verbatim (the test in `_nesting_guard`, 4545–4552):
```python
token = ",".join(f"{k}:{c}" for k, c in sorted(impact["hidden"].items())) or str(impact["n"])
if confirm != token:
    raise ValueError(f"{fn}: {what} would hide values — {self._impact_text(impact)}. Nothing was changed. "
                     f'Tell the user exactly this first; after their yes call again with confirm="{token}".')
```
Also proposed, not written out: record the refusal (collection, token, run id) and accept the token only in a later run;
`delete_property(…, confirm=)` refusing with the count of objects that hold a value; `keep_parent=False` and a nesting
`patch_collection` returning a `warning` that names what changes.
Not run: `guardSound` and `confirmIsFresh` with the count token.
The first three rows of `results-guard.txt` ran before the `tokenFix` variable was added (same transitions).

## 4. Flat + atomic drift (`lean/OrganizingModel/Coherence.lean`)

Proved for arbitrary types of objects and collections and an arbitrary relation of recorded pairs, no bound:
`coherent_invariant` — from a coherent state, any sequence of bao's actions stays coherent, where bao's actions are: file a set
of collections in one step if every recorded wider one is already filed or in the set (`WiderFirst`); remove a set if no narrower
one stays filed (`NotWiderAlone`); create a collection that nothing is filed in and no pair names; record a pair after checking its
members; delete a collection, delete an object, forget a pair (no precondition).

**What breaks it — the exact list** (each proved as "a coherent state + this one action = an incoherent state"):
1. A UI filing into the narrower collection only: drag into Enterprise, "new object" inside the Enterprise view, a template or
   default that files there, bulk add (`ui_assign_breaks`).
2. A UI removal from the wider collection only, single or bulk (`ui_unassign_breaks`).
3. A pair written into the Main Context without checking members (`unchecked_record_breaks`).
4. Sync, with no UI action: two devices each take one convention-keeping action and the per-filing merge is incoherent
   (`merge_breaks`). Assumption: filings merge per filing (not checked on a rig).
5. Deleting the middle of a chain: not incoherent by itself, but Key ⊆ Clients is no longer enforced unless recorded itself
   (`delete_middle_drops_chain`). Rule for bao: record the transitive pair too, or re-record on delete.
Cannot break it: values, properties, views, types, delete object, delete collection, forget a pair.

**What server-side "implied collections" would buy** (`implied_always_coherent`): if the server showed membership as the closure
over the recorded pairs, coherence would hold in every state with no convention — cases 1, 2 and 4 disappear, case 3 disappears if
the pair is the server feature itself; case 5 remains. Until then bao re-checks each pair on tidy-up
(`{"any.collections": X}` minus `{"any.collections": Y}` must be empty).

## 5. One object, one type vs additive collections (`lean/OrganizingModel/Exclusivity.lean`)

| Need | one object, one type | additive collections |
|---|---|---|
| each thing has one kind | fine (`excl_ok_when_one_kind`) | fine |
| one thing is two kinds | every faithful representation duplicates the object (`excl_two_kinds_needs_duplicate`) | one object, any set of kinds (`additive_represents_all`) |
| the kind changes later | retype keeps the object but hides all old-kind values in the same step (`excl_retype_hides_old`) | adding the new kind hides nothing; the old one is removed later or never (`additive_add_hides_nothing`) |
| was a lead, now a client, both field sets shown | no such state (`excl_never_both`) | exists (`additive_can_show_both`) |

## Ready-to-paste "Proof" paragraphs for `docs/organizing-concept.md`

**P4 (append to the Proof bullet):**

> For any size, not only the bounded model: a Lean 4 proof (`docs/organizing-model/lean/OrganizingModel/Coherence.lean`,
> `coherent_invariant`) shows that if bao files a narrower collection only when each recorded wider one is already filed or is
> filed in the same step, and removes a wider one only together with the narrower ones, then after any number of bao's actions
> every member of a narrower collection is a member of the wider one, for any number of objects, collections and recorded pairs.
> The guarantee covers bao's own actions on one device. One unguarded filing in the app, a pair recorded without checking its
> members, or two devices each taking one rule-keeping action before they sync breaks it (each proved as a one-step
> counterexample), so bao re-checks each recorded pair on tidy-up. Deleting the middle collection of a chain stops enforcing the
> outer pair unless that pair is recorded itself. If the server computed implied membership, the property would hold in every
> state with no convention (`implied_always_coherent`). The guard on nested collections was model-checked too (`organizing.qnt` module `guarded`, every sequence of up to 4 calls,
> about 792,000 states): the default `remove_from_collection` touches one owner's values. The `confirm=<n>` interlock as shipped
> is not sound: a membership change between refusal and confirm keeps n and hides more than was announced (4 calls), and the same
> run can send the number back, so no user turn is forced. `remove_from_collection(keep_parent=False)`, `delete_property`,
> `delete_type` and `set_type` hide without a refusal. User actions in the app are unguarded.

**P6 (replace the sentences on the heal rule in "Proof-backed design note"; true once the proposed `_heal_context` is in):**

> Doubled headings are healed by a rule checked with TLC on every reachable state of a model with 2 devices (2 headings) and 3
> devices (1 heading), with seeds, typed lines, heals and syncs in any order (`docs/organizing-model/heal.qnt`,
> `results-heal.txt`): of the copies of one heading that sit side by side, the first stays and the others are deleted; their
> lines then sit under the first. No line is deleted, a heading never disappears, a line never moves to another section, and once
> the devices have synced no double is left. The first rule we shipped ("the first copy with lines stays; only empty copies are
> deleted") failed the same check in 8 steps: two devices that had received different lines each kept a different copy, and after
> sync the heading was gone. Limits: the model assumes both seeds place the headings at the same positions; the append seed of a
> server without versions is not modelled.

**P6, if pasted before the code change:** replace the last three sentences with: "The check found a fault in the shipped rule (8
steps: two devices that have received different lines each keep a different copy; after sync the heading is gone and the line
sits above all headings). The fix (first copy stays, later side-by-side copies are deleted) passes the same check and is proposed
in `reports/formal-model-2.md` §1."

**P8 (Proof bullet):**

> Model-checked (`docs/organizing-model/sharing2.qnt`, TLC on every reachable state, 2 and 3 members, last writer wins per
> line): under show-and-ask a bao never replaces a line its user was not shown and never acts against a line its user has not
> seen, and a member whose rule was replaced is shown the replacement at their bao's next turn at the latest. Not guaranteed:
> with three members, two replacements of one line at the same moment leave one loser unseen until that next turn; and members
> who have not synced can each act on their own rule. Without the protocol every one of these properties fails within 5 steps.

## Caveats (all items)

- Bounded where it says bounded: the Quint results are for the stated sizes; only items 4 and 5 are proofs for any size.
- The models encode server behaviour: round 1's rig observations, plus two assumptions not checked on a rig — equal seed positions
  with the same tie order on every device (item 1) and per-filing merge (item 4).
- Shortest traces come from random simulation after TLC reported the violation; they may not be the absolute shortest.
- Not run or not finished: 3 devices with two headings (item 1); `healIdempotent` for the half-way rule at 3 devices (stopped by
  the memory guard); the guard checks listed in §3; the "earlier run" confirm design (argued, not checked).
- Re-run after the memory guard killed them: the 3-device heal checks from 17:19 on (re-run one at a time, the logs are the
  completed runs) and the 3-member sharing checks.
- Logs and ITF traces: `docs/organizing-model/logs/` (items 2, 3) and `logs/heal.*` (item 1; its ITF traces are on x32 `~/any/orgwork/formal2/c/itf`).
