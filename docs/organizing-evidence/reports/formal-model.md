# Nested vs flat + atomic collections — formal evidence

Files (all under `shared/reports/formal/`): `organizing.qnt` (the model, modules `organizing` / `nested` / `flat` /
`reports` / `sharing`), `context.qnt` (Main Context page, two devices), `results.txt` and `results-context.txt`
(verdict tables with traces), `logs/` (one log per check: `tlc.<model>.<invariant>.log`, `sim.*`, `ctx.*`,
`sharing.log`, `test.reports.log`), `itf/` (counterexamples as ITF JSON), `run_all.py` / `run_context.py` (rerun),
`probe.py` + `probe-rig-c.log` (the real-server experiments). Real semantics: `shared/reports/nesting-semantics.md`.
Rerun on x32: `cd ~/any/anybao-wt-organizer && nix develop -c sh -c "cd ~/any/orgwork/formal-model && python3 run_all.py"`.

## One page, plain language

The server never deletes a value in any of these actions. Every "loss" is a value that stays stored on the object
under its owner collection and is **no longer shown and no longer writable**. A value is shown only while its owner
is among the object's collections (filed, or reached through parents), the owner exists and the property exists.

**Nesting hides values in 4 ways that the flat model does not have, each one ordinary action on a collection that
is neither the object nor the owner of the hidden values:**

1. **Move a sub-collection out** of its parent → every object in it (and below it) stops showing the parent's values. Comes back only by moving it back (PRO-2725).
2. **Move a sub-collection to another parent** → the same, and values stored during an earlier stay under the new parent come back into view (the "hidden data resurfaces" half of PRO-2725).
3. **Delete a collection in the middle** (Clients › Enterprise › Key: delete Enterprise) → objects below lose Enterprise's values, which is expected, **and Clients' values too**: the chain stops at the deleted collection. No single action brings both back; Clients' values return by re-pointing each child at Clients, Enterprise's never.
4. **Delete a sub-collection that objects are filed into** → those objects also drop out of the parent and stop showing its values; the way back is one filing per object.

Plus one amplifier on the object itself: removing an object from the sub-collection takes away the values of **every**
collection above it in one step (3 owners in the model), where in the flat model one removal touches one owner.

**Flat + atomic cannot hide values this way** (checked exhaustively on the bounded model): a value stops being shown
only by an action on its own object or on its own owner, one action touches the values of one owner, and only objects
that were filed into the collection acted on are affected. **It can drift in 3 ways** nesting excludes by structure:

1. **Subset drift**: nothing stops an Enterprise client from being removed from Clients (or filed into Enterprise without Clients). One action; the object then misses from the Clients list.
2. **Coverage drift**: an object of a collection that should carry a shared field is not assigned the atomic collection (a project without Due) → the field is absent on it.
3. **Duplicate drift**: if the shared field is copied into each collection instead of living in one atomic collection, an object in both shows two values of the "same" field that can differ.

**The same in both models:** deleting a collection or a property hides its values for good (a deleted collection cannot
be restored; a property re-added under the same name is a new property — observed on rig c). Deleting an atomic
collection or a top parent is the widest single action in either model.

## What was modelled

One vocabulary (module `organizing`): objects, collections (alive / deleted, optional `parent`), each property with
one owner collection, direct filings per object, "a value is stored" per (object, property). Derived: effective
collections (direct + ancestors, the walk stops at a deleted collection — observed), visible values. Actions: assign /
unassign a collection on an object, set a value, create / delete collection, add / delete property, and (nested only)
set / change / clear parent. Flat + atomic is the same server with `parent` never used, so the two models differ only
in start state and allowed actions; both start states show exactly the same values (`startsAgreeTest`).
Start: Clients(industry) › Enterprise(sla) › Key(rep), Projects, atomic Due(due); acme = key account with Due, bolt =
enterprise client, proj = project with Due. Bound: 3 objects, 6 collections, 5 properties, **every sequence of up to
4 actions**, TLC exhaustive (nested 608,327 states; flat 83,493; flat + conventions 30,665); shortest traces by `quint run`.
Not modelled: views, Bin (observed: no effect), sync between devices, the value itself (except in `sharing`).

## Results

| Property | nested | flat + atomic | flat + atomic, bao keeps the conventions |
|---|---|---|---|
| nothing is erased from storage (`nothingErased`) | holds | holds | holds |
| **P1** no silent hiding (`noSilentHiding`) | **violated, 1 action** (move; delete) | holds | holds |
| P1b no silent surfacing (`noSilentSurfacing`) | **violated, 2 actions** | holds | holds |
| **P2** changed objects were filed into the collection acted on (`blastWithinFiled`) | **violated, 1 action** | holds | holds |
| P2 weaker: they were at least in its family (`blastWithinFamily`) | holds | holds | holds |
| P2 one action changes the values of one owner (`oneOwnerPerAction`) | **violated, 1 action** | holds | holds |
| **P3** by structure: members of a child are members of its parent (`childInParent`) | holds | n/a (trivial) | n/a |
| P3 by meaning: Enterprise ⊆ Clients, Key ⊆ Enterprise, Projects ⊆ Due (`coherent`) | violated only by a move (the user's own restructuring) | **violated, 1 action** | **holds** |
| **P4** a hiding unassign has a one-action inverse (`reversibleUnassign`) | holds | holds | holds |
| P4 a hiding move has a one-action inverse (`reversibleMove`) | holds (move back) | n/a | n/a |
| P4 delete collection / delete property reversible | **violated** | **violated** | **violated** |
| P4 everything but deletes reversible (`reversibleUnlessDelete`) | holds | holds | holds |

Shortest counterexamples, verbatim from `results.txt` (start: Enterprise in Clients, Key in Enterprise; acme filed in
[Due, Key] shows [due, industry, rep, sla]; bolt filed in [Enterprise] shows [industry, sla]; proj filed in [Due, Projects] shows [due]):

```
nested  noSilentHidingByMove      1. setParent(Key, Projects)  ->  acme no longer shows ['Clients.industry', 'Enterprise.sla']
nested  noSilentHidingByDelete    1. deleteCollection(Enterprise)  ->  acme no longer shows ['Clients.industry', 'Enterprise.sla']; bolt no longer shows ['Clients.industry', 'Enterprise.sla']
                                  end: acme in ['Due', 'Enterprise', 'Key']; bolt in ['Enterprise']; deleted: ['Enterprise']
nested  noSilentSurfacing         1. setParent(Enterprise, Due)  ->  acme no longer shows ['Clients.industry']; bolt no longer shows ['Clients.industry']
                                  2. setParent(Due, Clients)  ->  acme now shows ['Clients.industry']; bolt now shows ['Clients.industry']
nested  blastWithinFiled          1. deleteCollection(Clients)  ->  acme no longer shows ['Clients.industry']; bolt no longer shows ['Clients.industry']   (neither was filed into Clients)
nested  oneOwnerPerAction         1. unassign(acme, Key)  ->  acme no longer shows ['Clients.industry', 'Key.rep', 'Enterprise.sla']
flat    coherent                  1. unassign(bolt, Clients)  ->  bolt no longer shows ['Clients.industry']    end: bolt in ['Enterprise']
both    reversibleDeleteCollection 1. deleteCollection(Clients)  ->  acme no longer shows ['Clients.industry']; bolt no longer shows ['Clients.industry']
both    reversibleDeleteProperty  1. deleteProperty(Due.due)  ->  acme no longer shows ['Due.due']; proj no longer shows ['Due.due']
```
Tests in module `reports` (all pass, `logs/test.reports.log`): `pro2725Test` (move Enterprise out: acme and bolt lose
`industry`, moving back restores), `resurfaceTest`, `deleteMiddleTest` (delete Enterprise: 4 values hidden on 2 objects,
2 of them Clients' own; **no single action restores**), `flatDeleteTest` (same delete, flat: 2 values, only Enterprise's),
`flatDriftTest`.

**Blast radius of one action, worst case.** Nested: (objects filed anywhere in the sub-tree of the collection) ×
(properties of the collection and of every collection above it) — the model's delete of Enterprise: 2 objects × 2
owners. Flat: (objects filed into that collection) × (its own properties) — the same delete: 2 objects × 1 owner.
The 16-level backend cap (6 in the app) is the multiplier.

**P5 field sharing** (module `sharing`, `logs/sharing.log`; random simulation only, 10,000 samples — the TLA+ export of this module failed to parse, the state space is 3–9 states; Tasks and Invoices unrelated, both need `due`):

| Design | Definitions | Per-object cost | "one due date" invariant | What goes wrong |
|---|---|---|---|---|
| duplicate (`Tasks.due`, `Invoices.due`) | 2 (N for N collections) | 0 | **violated in 2 steps**: `due_of_Tasks = 2`, `due_of_Invoices = 1` | two columns with one name; a view over both cannot sort by "due"; rig c: two different propIds |
| atomic (`Due.due`) | 1 | one extra filing per object | holds | coverage drift (an object not assigned Due) |
| nested (parent `Dated.due`) | 1 | 0 | holds | both collections must sit under `Dated`; a collection has ONE parent, so a second shared field with a different audience cannot be added the same way; and failure ways 1–4 above now apply to it |

## Organizer rules (proposed wording)

**Under nesting — for `skills/organize.md` (verbatim):**

> **Moving or deleting a collection that has a parent, or that has sub-collections, changes what other objects show.**
> Before any of these, list the plan and act only after a yes:
> - **Move a sub-collection out, or to another parent**: say "N objects will stop showing <parent>'s fields (<names>). The values stay stored and come back only if it is moved back." If the new parent held this collection before, add: "Fields filled back then will show again."
> - **Delete a collection that has sub-collections**: never delete it first. Move each sub-collection to the collection above (or to the top level), then delete. Otherwise the objects below also lose the fields of every collection above the deleted one.
> - **Delete a sub-collection that objects are filed into**: first file each of its objects into the parent, then delete. Otherwise they drop out of the parent too.
> - **Remove an object from a sub-collection**: file it into the parent in the same step unless the user said it should leave the whole family.
> - **Delete a collection or a property**: permanent. Its values are never shown again; a property made again under the same name does not bring them back. Say the count of objects that have a value.
> Never move a collection to "see how it looks": a move is the one action that hides other collections' values.

> **When to nest:** only when every member of the child is a member of the parent *and will stay one* (the child will not be moved). If the group might later stand alone or move, keep it flat and assign both collections.

**Under flat + atomic — conventions bao must keep by hand (verbatim; the model's `keepsConvention` makes `coherent` hold):**

> - **Wider first.** When a collection is a subset of another by meaning (Enterprise clients are Clients), record the pair in the Main Context ("Enterprise clients ⊆ Clients") and file an object into the wider collection before, or together with, the narrower one.
> - **Never take the wider one away alone.** Do not remove an object from the wider collection while it is still in the narrower one; remove the narrower first, or both.
> - **A shared field lives in one small collection** (one or two properties) named for the field. Never create a second property with the same name in another collection; assign the small collection instead. Record in the Main Context which collections carry it ("every Project has Due").
> - **Coverage.** When filing an object into a collection that carries a shared-field collection, assign that one in the same step. On tidy-up, list objects that miss it and offer to add it.
> - **Deleting a shared-field collection or its property** hides that field on every object of every collection that uses it, for good: listed plan with the count, always.

Checks bao (or an eval) can run to detect drift: for each recorded pair X ⊆ Y, query `{"any.collections": X}` minus `{"any.collections": Y}` — must be empty.

## Main Context page under two devices (`context.qnt`)

Model: the derived bundle gives one page id on every device (so there is always one page — not the issue). The body is
a set of blocks that sync as a CRDT; `ensure_space_context` reads the body, and if blank PUTs the skeleton — two calls,
no `ifVersion`. PUT diffs against what the device holds now and deletes what is not in the text (docs/03-api.md
"Versions and conflicts"). **Assumption, not verified (one device per rig): blocks inserted by a PUT get fresh ids.**
TLC exhaustive, two devices, ≤ 2 ensures each (`results-context.txt`, traces in `sharing-and-context-traces.log` and `logs/ctx.*`):

| Design | at most one skeleton | user's "Do not" line never deleted | a seeded page keeps a skeleton |
|---|---|---|---|
| **current code** | **violated** | **violated** | holds |
| PUT carries `ifVersion` of the read | **violated** | holds | holds |
| + repair "two skeletons → keep the first, delete the rest" | violated (TLC); by construction only until the repair runs — convergence itself was not checked | holds | holds |
| + repair "keep my own skeleton" (wrong repair) | violated | holds | **violated** (both devices delete the other's → none left) |

Counterexample 1, current code, lost "Do not" line (6 steps, TLC shortest): B reads the body (blank) → A reads (blank) →
A writes the skeleton → the user adds a "Do not" line on A → sync → **B writes the skeleton it decided on before the
sync: the PUT diff deletes the user's line**, and the delete syncs back to A.
Counterexample 2, two skeletons (5 steps): A and B both read blank (B offline or not yet synced), both write, sync → the
page has the five headings twice. Likely in practice: device B gets the page object before its blocks, or is offline.

Fixes: (1) in `ensure_space_context`, seed with the version of the read — `PUT {"content", "ifVersion": <version from the
GET>}`, treat `409 markdown.conflict` as "someone seeded, write nothing" (`created: False`); or seed with
`append_markdown`, which never deletes. This closes the lost-line trace. (2) Duplicate skeletons cannot be prevented on
the client; either the server seeds the derived root's body with derived block ids, or `get_space_context` repairs on
read: if the five headings appear twice, delete the later empty copy — always the **later** one in document order, never "the other device's".
