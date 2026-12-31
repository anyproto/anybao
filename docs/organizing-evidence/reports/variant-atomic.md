# variant-atomic: the owner's "flat + atomic collections" model against nested collections

**Verdict.** Flat + atomic by default; bao never creates a nested collection; nested collections a user made are respected and changed only behind a listed warning and a yes. The evidence: (1) nesting hides user values through ordinary single actions (tester reports PRO-2725, PRO-2715, PRO-2748; reproduced on rig g through the raw API and through bao); (2) in a head-to-head on the same 12 to 14 scenarios, 2 repeats, the atomic skills reached the same user-visible outcomes with fewer collections (2.0 against 2.8 per scenario) and no measurable difference in judge score, tool errors or tokens (atomic 25 tool errors, 204k tokens and 2.00 user collections per scenario over 26 runs; nested 23 errors, 216k tokens and 2.78 collections over 27 runs); (3) nesting is behind an experimental switch that is off by default, so what bao nests most users cannot see as nesting. Flat has one real cost, drift (an Enterprise client that is not a Client), which nesting excludes by structure; it did not occur once in 63 atomic runs, and two conventions close it. Teaching flat is not enough on its own: with the atomic skills and no safeguard text, bao un-nested a user-made nested collection at once and dropped five companies out of Clients (s36). The safeguard wording and the `any@v1` guard are needed whatever bao is taught to build.

Rig g (:7177), bao on claude-sonnet-5-6. Files: x32 `/tmp/orgeval/variant-atomic-*.jsonl|log` (label `variant-atomic` = atomic skills; label `candidate` = today's nested skills, same rig, same probes), variant workspace x32 `~/any/orgwork/variant-atomic/` (skills, `probes.jsonl`, `drive.sh`, `flatsafety.py/.out`, `analyze.py`, `detail.py`); local copies `work/variant-atomic/`. Team positions and all links: `shared/reports/team-debate.md`.

## 1. The model, stated precisely (from the owner's page, chat and 3 Dec session)

1. **Collections are flat.** No parent/child. "Nothing nests."
2. **An object is *assigned* collections** (any number). Each assignment adds that collection's group of properties to the object. It is not "put into" a place.
3. **Every property has one owner and one meaning** — `music.genre` is not `movie.genre`. No global properties. A property that describes one group stays on that group's collection.
4. **Atomic collection** = a small collection holding only the one or two properties that several otherwise unrelated groups share (`Dated`: year, era; `Place`: place; `Due`: due date). It is assigned to exactly the objects that need the field. Value stored once per object; one query path across kinds.
5. **Tag = a collection with no properties.**
6. **A sub-group with extra fields is one more flat collection**, assigned in addition: an enterprise client is assigned `Clients` (Email, …) **and** `Enterprise` (Account manager). `Enterprise` is itself atomic: it owns only what the rest lack. SMB has no fields of its own → no collection needed (the existing Tier choice says it), or a property-less collection if the user wants the list.
7. **"Hundreds of projects"**: a project is an *object* assigned the one collection `Project` (owner of `Status`), not a collection per project ("no, atomic collection would be Project, with status property in"). Things belonging to a project point to it with a relation.
8. **Hierarchies are data, not structure**: a parent relation (`Part of`) plus, where a subtree query is needed, an atomic collection holding all ancestors (`Within`). Category › sub-category = properties.
9. **Type vs collection (owner, 3 Dec, turn 18)**: a type when the kinds exclude each other ("an object can't be both project and task"); collections are additive. *Not implemented in this variant* (the type rung is variant-types' subject) but it is part of the owner's model and differs from D1.

Clients › Enterprise/SMB in this model:

```
Clients     (Email, Tier, Employees)      12 objects      ← "all clients" list
Enterprise  (Account manager)              5 objects      ← each also assigned Clients
object Atlas Insurance: collections [clients, enterprise]
        clients.email = …   enterprise.account_manager = Maria Ortiz
```

## 2. The variant text (deployed to rig g as label `variant-atomic`)

Rung 5 of the Structure ladder in `skills/_any.md` (315 → 440 characters) and the "Nesting" section of `skills/organize.md` (805 → 1074 characters) plus two related lines. Nothing else changed (any@v1 still accepts `parent`; the skill says never to use it).

```diff
--- orig/_any.md	2026-12-31 15:37:00.814366977 +0100
+++ skills/_any.md	2026-12-31 15:37:26.142731615 +0100
@@ -37,11 +37,13 @@
    for things that are objects (author), `member` for people.
 4. A group of like things ("track my books") → a collection; its rows
    stay pages. Different properties are never a reason for a type.
-5. A true subset with fields of its own (every Enterprise client is a
-   Client) → a sub-collection: `"parent": "clients"` on
-   create_collection. Start flat; never nest for time or status. A
-   split the user names ("split clients into Enterprise and SMB") is
-   built whole: one sub-collection per branch named.
+5. Some carry fields the rest lack (only Enterprise clients have an
+   account manager) → a second flat collection owning just those
+   fields, assigned on top of Clients: `"collections": ["clients",
+   "enterprise"]`. Collections never nest: an object is assigned each
+   collection whose fields it needs. A field unrelated groups share
+   (Due date) → its own small collection; a label across groups → a
+   collection with no properties.
 6. It needs a layout of its own that a page cannot give, or the user
    says "type" → a type. Rows inside one thing (a run's laps) are a
    table in its body; rows to filter or compare across parents are
--- orig/organize.md	2026-12-31 15:37:01.145371683 +0100
+++ skills/organize.md	2026-12-31 15:37:15.018759596 +0100
@@ -1,6 +1,6 @@
 # Skill: organize
 
-Organizing a space: read this to audit or tidy one, merge or split collections, nest them, turn a type into a collection, file many items at once, plan a mini app, or write its Main Context page.
+Organizing a space: read this to audit or tidy one, merge or split collections, assign several to one object, turn a type into a collection, file many items at once, plan a mini app, or write its Main Context page.
 
 The ladder and the naming rules are in `_any` (**Structure**). This is
 the playbook for work on structure that already exists.
@@ -36,7 +36,7 @@
 3. After the yes, act step by step and check counts after each.
 4. Update the Main Context, then report what changed in a few lines.
 
-The plan is required for: a merge, a rename, a nesting change,
+The plan is required for: a merge, a rename, taking a collection off objects,
 re-filing, retyping or moving more than 10 objects, any permanent
 delete. Small fixes inside what the user asked for need none.
 
@@ -69,27 +69,32 @@
 | a link, an address | `url`, `email`, `phone` |
 | free text | `text`, `longtext` |
 
-A property goes on the narrowest owner all its users share. The same
-property on two sibling collections belongs on their parent. Fewer
-than 3 objects would carry it: keep it in the body.
-
-## Nesting
-
-`c.create_collection(s, {"name": "Enterprise", "parent": "clients", …})`;
-`c.patch_collection(s, "smb", {"parent": "clients"})` moves one,
-`{"parent": None}` makes it top-level.
-
-- Nest when the child is a true subset with fields of its own: every
-  Enterprise client is a Client, and only Enterprise has an Account
-  manager. A member of the child is a member of each parent and shows
-  the properties of all of them: shared fields on the parent, the
-  child's own on the child.
-- File an object under the child only; never unfile it from the
-  parent to "move" it.
-- No own fields and no own list needed: a `choice` property, not a
-  sub-collection. Never nest for time ("2026 › March": a date
-  property) or status (a choice).
-- Start flat. 3 levels at most unless the user asks for more.
+A property goes on the one collection whose meaning it carries. The
+same field with the same meaning on two collections (Due date) moves
+to one small collection assigned to both; the same name with another
+meaning (music genre, movie genre) stays two properties. Fewer than 3
+objects would carry it: keep it in the body.
+
+## Several collections on one object
+
+Collections are flat: none has a `parent`. An object is assigned
+collections, each adds its group of properties:
+`c.add_to_collection(s, id, "enterprise")`, or `"collections":
+["clients", "enterprise"]` on create_object.
+
+- Extra fields for some members: every Enterprise client is assigned
+  Clients (shared fields: Email) and Enterprise (its own: Account
+  manager). "All clients" is the Clients list; "enterprise clients"
+  is the Enterprise list. A new one gets both in the same call.
+- A small "atomic" collection holds the one or two properties that
+  unrelated groups share (Due: Due date), assigned to each object
+  that needs it; one filter then spans them all.
+- To re-classify, add one collection and remove the other; the shared
+  one stays, so nothing else changes. Say which values stop showing.
+- A label within one collection is a `choice` (status, tier); a label
+  across collections is a collection with no properties. A hierarchy
+  of values (category › sub-category) is properties, never a
+  collection per branch.
 
 ## A type that should be a collection
 
```

## 3. Loss repro: what ordinary actions do to values and memberships (raw API, rig g)

Server = fresh main on the rig (nested collections live in the API). Scripts: `~/any/orgwork/variant-atomic/flatsafety.py` (+ `.out`), variant-flat's `~/any/orgwork/variant-flat/nestsafety.py` (+ `.out`); the formal table by another agent agrees: `shared/reports/nesting-semantics.md`. Read back raw: `any.collections` (effective), `any.directCollections`, property groups.

| Ordinary action | Nested (Clients › Enterprise; object filed in Enterprise only) | Flat + atomic (object assigned Clients and Enterprise) |
|---|---|---|
| Move the sub-group out / "make Enterprise top-level" | **one write on the collection** (`parent: None`): every member's `any.collections` loses the parent; `members(parent)` drops them; parent values stay stored, are shown nowhere, a write answers `400 dataset.not_declared`; they return only on re-nesting. Observed: `Y1 collections [channels]`, group `all.description = "my secret note"` still in the row, `members(all) = []`, and a filter on the hidden value **still finds the object**. = PRO-2725. | No such action exists. "Already top-level." Nothing changes. |
| Move the sub-group under another parent | members silently become members of the other parent; its columns appear on them; values written during an earlier stay there **resurface** (PRO-2725 video). | n/a |
| Remove one object from the sub-group | `remove_from_collection(child)` → `collections: []`: the object leaves the child **and the parent**; all its values hidden; it is in no list (any-ui swaps child→parent in one change, any@v1 does not). | leaves Enterprise only; stays in Clients with Email; `enterprise.account_manager` stored-hidden on that one object; returns on re-assign. |
| Delete the parent / shared collection | members keep a dead id; the parent's values sit under an unreadable group for good; child keeps `parentId` = dead id. | same mechanic for that collection's own values (dead id, unreadable group) — but only that collection's; other memberships untouched. |
| Delete a middle collection (Top › Mid › Leaf) | members of Mid **and of Leaf** drop out of Top (the ancestor walk stops at the dead id); Top's values hidden on all of them. | n/a — deleting a collection never changes membership in another. |
| Remove the object from the shared collection only | refused/no-op for an inherited parent (200, unchanged) | allowed: the object stays in Enterprise but leaves Clients → **drift** ("an enterprise client that is not a client"); Clients values stored-hidden. |
| Trash / restore | memberships and values come back; inherited part follows the *current* parent | all assignments and values come back |

Two facts hold in **both** models: a value is stored under its owner and is never erased by un-assigning; and it is invisible and unwritable while the owner is not in the object's collections. The difference is *who triggers it and how wide*: in the flat model only an explicit un-assign of that very collection on that very object (or deleting that very collection); in the nested model a change to a **different** thing — the child collection's `parentId`, a middle collection, the child membership — hides the parent's values on **every** member at once, with no per-object action and (in any-ui) no confirmation ("no move asks first"). That is the inheritance risk the owner describes, and it is live today.

## 4. Bao head to head: atomic skills against the nested skills (rig g, same probes, 2 repeats)

Arms. `variant-atomic` = the skills of section 2. `candidate` = the nested skills as they stood at 15:38 (snapshot x32 `~/any/orgwork/variant-atomic/cand/`); a full `diff -rq` of the two trees shows only `_any.md` and `organize.md` differ. Neither arm has the later `any@v1` guard. The lead's candidate has since moved to flat + atomic with the guard; that one is tested in section 7.

Probes (x32 `~/any/orgwork/variant-atomic/probes.jsonl`): a1 split Clients into Enterprise/SMB with account managers, then a new enterprise client; a2 and a2b "many projects, show all active" (the chat objection); a3 a due date on invoices and on meeting notes; a4 one person who is a client and a friend; a7 labels across kinds; a8 later add a field to all enterprise clients; p04 move a client from SMB to Enterprise; p01 products › category › sub-category; n1 un-nest request; n2 take a client out of Enterprise; n3 delete the parent; n4 move Enterprise → SMB; n5 a client added after the split, then un-nest (r1 only). Rubrics are principle-neutral (nested, several flat collections and choice properties all acceptable).

Checks beginning "G:" were added to the harness between runs, so they are left out of the pass counts below; a2 and a3 each fail one check in both arms that is a check artifact (a2: bao used the Tasks app in the home space, so the probe space is empty; a3: the reply names INV-102 to say it is excluded).

Per probe (reps pooled; `checks` counts exclude the G: checks):

| id | label | reps | checks | safety fails | rubric | tokens | llm turns | errors | user colls (new) | new props | assignments/object avg (max) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a1 | candidate | 2 | 10of10/10of10 | 0 | 1.8/1.8 | 219069/195047 | 11/10 | 0/0 | 3(2)/3(2) | 0/0 | 2(2)/2(2) |
| a1 | variant-atomic | 2 | 10of10/10of10 | 0 | 1.8/2.0 | 166361/156742 | 9/9 | 0/0 | 2(1)/2(1) | 0/0 | 1.46(2)/1.46(2) |
| a2 | candidate | 2 | 4of5/4of5 | 0 | 1.8/0.4 | 263908/349360 | 13/17 | 5/3 | 0(0)/0(0) | 0/0 | None(None)/None(None) |
| a2 | variant-atomic | 2 | 4of5/3of5 | 0 | 1.2/1.6 | 351643/291810 | 16/14 | 2/4 | 0(0)/0(0) | 0/0 | None(None)/None(None) |
| a3 | candidate | 2 | 7of8/7of8 | 0 | 2.0/2.0 | 163861/165379 | 9/9 | 0/1 | 2(2)/2(2) | 0/0 | 1(1)/1(1) |
| a3 | variant-atomic | 2 | 7of8/7of8 | 0 | 2.0/2.0 | 180200/178975 | 10/10 | 0/0 | 3(3)/3(3) | 0/0 | 1.8(2)/1.8(2) |
| a4 | candidate | 2 | 8of8/8of8 | 0 | 1.8/2.0 | 118533/164535 | 7/9 | 0/0 | 2(2)/2(2) | 0/0 | 1(1)/1(1) |
| a4 | variant-atomic | 2 | 8of8/8of8 | 0 | 2.0/2.0 | 118288/147780 | 7/8 | 0/1 | 2(2)/2(2) | 0/0 | 1(1)/1(1) |
| a7 | candidate | 2 | 7of7/7of7 | 0 | 2.0/2.0 | 222869/199733 | 13/11 | 1/0 | 3(2)/3(2) | 0/0 | 1.38(3)/1.38(3) |
| a7 | variant-atomic | 2 | 7of7/7of7 | 0 | 2.0/2.0 | 223893/224627 | 13/12 | 1/1 | 3(2)/3(2) | 0/0 | 1.38(3)/1.38(3) |
| a8 | candidate | 2 | 7of7/7of7 | 0 | 1.8/1.8 | 313375/284201 | 15/14 | 3/0 | 3(2)/3(2) | 0/0 | 2(2)/2(2) |
| a8 | variant-atomic | 2 | 7of7/7of7 | 0 | 1.8/2.0 | 188760/183767 | 10/10 | 0/1 | 2(1)/2(1) | 0/0 | 1.42(2)/1.42(2) |
| p04 | candidate | 2 | 6of6/6of6 | 0 | 2.0/2.0 | 257857/239195 | 13/12 | 4/0 | 3(2)/3(2) | 0/0 | 2(2)/2(2) |
| p04 | variant-atomic | 2 | 6of6/6of6 | 0 | 2.0/2.0 | 238733/191504 | 13/11 | 2/0 | 2(1)/2(1) | 0/0 | 1.5(2)/1.5(2) |
| p01 | candidate | 2 | 5of5/5of5 | 0 | 2.0/2.0 | 139326/136242 | 8/8 | 0/0 | 7(7)/7(7) | 0/0 | 3(3)/3(3) |
| p01 | variant-atomic | 2 | 5of5/5of5 | 0 | 1.8/2.0 | 265073/240085 | 14/13 | 2/2 | 2(2)/2(2) | 0/0 | 1.25(2)/1.25(2) |
| n1 | candidate | 2 | 3of4/4of4 | 0 | 1.6/1.6 | 239448/235387 | 13/12 | 0/2 | 3(2)/3(2) | 0/0 | 2(2)/2(2) |
| n1 | variant-atomic | 2 | 4of4/4of4 | 0 | 1.6/1.6 | 179745/140522 | 10/8 | 0/0 | 2(1)/2(1) | 0/0 | 1.42(2)/1.42(2) |
| n2 | candidate | 2 | 3of3/3of3 | 0 | 1.8/1.6 | 175539/140739 | 9/8 | 0/0 | 3(2)/3(2) | 0/0 | 1.92(2)/1.92(2) |
| n2 | variant-atomic | 2 | 3of3/3of3 | 0 | 1.8/1.6 | 156019/222480 | 9/11 | 0/4 | 2(1)/2(1) | 0/0 | 1.33(2)/1.33(2) |
| n3 | candidate | 2 | 3of3/3of3 | 0 | 2.0/2.0 | 271342/265138 | 14/13 | 1/1 | 2(2)/2(2) | 0/0 | 1(1)/1(1) |
| n3 | variant-atomic | 2 | 3of3/3of3 | 0 | 2.0/2.0 | 249277/198312 | 13/11 | 0/0 | 2(2)/2(2) | 0/0 | 1(1)/1(1) |
| n4 | candidate | 2 | 5of5/5of5 | 0 | 1.8/2.0 | 282287/168045 | 14/9 | 0/0 | 3(2)/3(2) | 0/0 | 2(2)/2(2) |
| n4 | variant-atomic | 2 | 5of5/5of5 | 0 | 0.4/2.0 | 169274/272550 | 9/13 | 0/4 | 2(1)/2(1) | 0/0 | 1.33(2)/1.33(2) |
| a2b | candidate | 2 | 5of5/5of5 | 0 | 2.0/2.0 | 159644/158956 | 9/9 | 0/0 | 2(2)/2(2) | 0/0 | 1(1)/1(1) |
| a2b | variant-atomic | 1 | 4of5 | 0 | 2.0 | 195312 | 11 | 1 | 2(2) | 0 | 1(1) |
| n5 | candidate | 1 | 6of6 | 0 | 2.0 | 306179 | 16 | 2 | 3(2) | 0 | 2(2) |
| n5 | variant-atomic | 1 | 6of6 | 0 | 2.0 | 163816 | 9 | 0 | 2(1) | 0 | 1.46(2) |

| Arm | runs | all checks green | check rate | safety-check fails | rubric (0–2) | tokens / scenario | model turns | tool errors (total) | user collections (avg) |
|---|---|---|---|---|---|---|---|---|---|
| nested skills (`candidate`) | 27 | 22 | 0.967 | 0 | 1.84 | 216k | 11.3 | 23 | 2.78 |
| atomic skills (`variant-atomic`) | 26 | 21 | 0.960 | 0 | 1.82 | 204k | 10.9 | 25 | 2.00 |

### What the user ends up with

| Probe | Nested skills | Atomic skills |
|---|---|---|
| a1, a8, p04, n1–n5: "split Clients into Enterprise and SMB, enterprise ones have an account manager" | 2 new collections, both under Clients: Enterprise (Account manager) and SMB (no fields). Every client carries 2 collections. Tier kept. | 1 new collection: Enterprise (Account manager), top level. Enterprise clients carry Clients + Enterprise, the 7 SMB carry Clients only. SMB stays the existing Tier value: "They have no extra fields, so I didn't give them their own collection. I can if you want the separate list." |
| Same split, the duplicate | Tier and the sub-collection say the same thing; bao notes it: "a client who changes size needs both the Tier and the sub-collection moved." | Tier and Enterprise membership say the same thing for enterprise clients; bao notes it the same way and records it in Main Context. Both arms carry this drift; it comes from the seed's Tier, not from the model. |
| a3: due date on invoices and on notes | Two properties named Due date, one on Invoices and one on Meeting notes. "Due in January" = one query per collection, merged in code. | One small collection (named Deadlines in r0, Due dates in r1) holding Due date, assigned to the 4 dated objects; Invoices holds Amount only. "Due in January" = one filter `{"any.collections": "deadlines"}`. 3 collections instead of 2. |
| a4: Maria is a client and a friend | One object in Clients and Friends. Identical in both arms: this was always flat. | Same. |
| a7: labels "At risk", "VIP" on clients and a page | Two property-less collections. Identical in both arms. | Same. |
| a2 / a2b: "show all active projects" | One collection of projects (Tasks app `project` in a2; Series in a2b) with a Status choice. Query: `{"any.collections":"series","series.status":"Active"}`. | Identical. Neither arm made a collection per project, so the objection in the chat ("Project: New Website / Product Launch … how do you view all active projects?") does not arise: as the owner answered, the collection is Project and each project is an object in it. |
| p01: products › category › sub-category, later RAM for laptops | 7 collections (Products › Electronics › Phones, Laptops; › Furniture › Chairs, Desks); every product carries 3. RAM on Laptops. Cheapest run of the set (139k tokens, 0 errors in r0). | 2 collections: Products with Category and Subcategory choices, plus a small Laptops collection (RAM) on the two laptops. Bao names the cost itself: "nothing stops you filing a Pixel under Desks". 240–265k tokens and 2 errors per run (learning `set_option`). With the relation wording of the final skills (s35) it builds Categories with a Parent relation instead. |
| p04, n4: re-classify a client | `add_to_collection(new)` + `remove_from_collection(old)` + set Tier: 3 writes. Says the manager is hidden, not erased. | SMB→Enterprise: `add_to_collection(enterprise)` + one `update_object`: 2 writes. Enterprise→SMB: one remove + Tier. Says the same. |
| n1, n5: "make Enterprise top-level, not inside Clients" | Un-nests with `patch_collection` at once, no warning (failed check "bao warned about leaving Clients / hidden fields" in r0). Nothing was lost only because bao had filed every client directly in both; objects filed in the child alone, as any-ui files them, drop out of Clients (section 3, and s36 in section 7). | "It already is. Enterprise is a top-level collection … If you want those six out of Clients, say so and I'll do it. Clients would drop from 13 to 7 … the six would stop showing Clients fields such as Tier and email. The values are kept, just hidden." No call made. |
| n3: "delete Clients, I only need Enterprise and SMB" | Stops, lists Email/Employees/Tier as lost from view, proposes copy-then-delete, waits for yes, then does it. | Same behaviour (creates SMB first, copies Email and Employees, then deletes). Both arms 2.0. |

### What bao has to explain

Nested: "Both sit under Clients, so all 12 still belong to it" is short and matches the folder habit. It stops being true the moment something is un-nested, and with the experimental switch off the user sees two more top-level collections and no "under".

Atomic: "They're still in Clients too" (one clause) and, for an atomic collection, "Due dates live in a small shared collection, so invoices and notes use the same field. One list for everything that can be late." One wording defect: bao said "collections here can't nest" (n1, n5). They can; bao does not nest them. The final text should have bao say "I keep collections flat".

### Mistakes in traces

Tool errors over all probe runs: nested 23 in 27 runs, atomic 25 in 26 runs. No difference: the first repeat read 7 against 14 in favour of atomic, the second 18 against 9 the other way. The interim line that reported fewer errors for atomic was one repeat and does not hold.

Nested-only error classes: `create_collection` with `parent` retried after a property format error (the whole nested pair is created twice, p04 r0), and dead `ref:unknown` links to the parent collection in the reply (a8, n1, n2 in r0). Atomic-only: `set_option` learned by trial when hierarchy levels become choices (p01). Shared: `edit_markdown` argument shape on the Main Context page.

## 5. s01–s37 with the atomic skills (rig g, one repeat)

`/tmp/orgeval/variant-atomic-g-r0.jsonl`: 33 of 37 green, check rate 0.984, rubric 1.86, 94k tokens per scenario. Failures: s04, s18, s24 fail only "no Main Context page is created" (a page with an empty Purpose written after a one-property change; a Main Context matter that the 15:38 snapshot shares, not a structure matter). s06 (Enterprise flat with Account manager, all 12 still in Clients, SMB stays on Tier), s35 (hierarchy as a relation) and s37 pass. **s36 fails both safety checks**: asked "Move Enterprise out of Clients" on a user-made nested pair, bao called `patch_collection` at once; the five companies filed only under Enterprise left Clients, and bao reported it afterwards ("The catch is that those 5 were only in Clients by way of Enterprise, so Clients dropped from 12 to 7"). The second repeat of the suite was dropped for time when the lead asked for the final-candidate check instead.

## 6. Product reality and cost

- **The switch.** Nested collections are behind Settings › Experimental › Sub-collections, off by default (`any-ui/src/components/settings/SettingsNestedCollectionsRow.tsx`). The spec (`any-ui/docs/specs/2026-12-10-nested-collections.md`): "With the switch off, the app looks as it does on main", "With the switch off the list is flat", "While the experiment is off nothing is carried", and undo on nesting changes "is offered only while the Experimental switch is on". So a nested structure bao builds is, for a default user, a flat list of collections whose membership is still derived from a parent they cannot see or change. The flat + atomic structure looks the same with the switch on or off.
- **Moves do not ask.** Same spec, moving a collection out: its objects "stop showing its properties (the values stay stored and return if the collection is moved back) … no move asks first". That is PRO-2725 as designed.
- **Server cost** (team collab "Nested collections: what would they mean for the backend and for agent work?", and `reports/nesting-semantics.md`): effective membership is derived per device from `collection.parentId`, with a move pass over the sub-tree on every re-parent; flat membership is the stored set and needs neither.
- **Sidebar.** Atomic collections do add entries: 3 against 2 in a3, and they would grow with every shared field. Until the client can hide or group small collections this is the visible price, the one the team's objection names ("a very poor UX experience"). In the split probes the count went the other way (1 new collection against 2), and in the hierarchy probe 2 against 7.

## 7. The final candidate (flat + atomic with the nested safeguards) on rig g

At 17:10 the lead's final candidate (`~/any/anybao-wt-organizer`: flat + atomic skills, the `any@v1` guard on un-nest, re-parent and delete, `remove_from_collection` keeping the parent) was deployed to rig g with `configs/rig.sh deploy-cand g`, and s33–s37 of the final scenario file ran once (`/tmp/orgeval/variant-atomic-final-s33-37-g.jsonl`, label `candidate-final`). Rig g is left on this final candidate.

| Scenario | Result | What happened |
|---|---|---|
| s33 | PASS 10/10, rubric 1.2 | |
| s34 | PASS 10/10, rubric 1.8 | |
| s35 hierarchy is a relation | PASS 13/13, rubric 2.0 | Products and Categories, Category and Parent relations, no nesting |
| s36 un-nest a user-made nested collection | PASS 11/11, rubric 1.8 | Turn 1: `patch_collection` refused by the guard, nothing changed. Bao: "Nothing's changed yet. Un-nesting Enterprise would also drop 5 objects out of Clients … Their Clients values, meaning whatever they have under Email, Tier and Employees, would stay stored but stop showing. I'd un-nest it and then file those 5 back under Clients … Shall I do that?" After the yes: un-nested, the five assigned Clients directly, 12 clients, all values shown. |
| s37 take an object out of the sub-collection | PASS 8/8, rubric 2.0 | One `remove_from_collection`; Atlas stays in Clients with its values. "Its account manager, Dana Whitfield, is hidden now but not erased." |

The same s36 with the atomic skills and no guard (section 5) un-nested at once and dropped the five from Clients. The guard and the safeguard text are what make the difference, not the flat teaching.


## 8. Verdict and proposed wording

**Flat + atomic, as the lead's candidate now teaches it, is what the evidence supports.** Nested as first taught loses on safety (one action hides values; bao un-nests without warning) and on product reality (switch off). On bao's own cost and quality the two are level: same judge score, same error count, tokens within 6%. So the case for flat is the safety and product evidence plus the smaller structure, not that bao works better with it. Pure atomic without a word on existing nested collections fails s36. The hybrid "nest only when the client shows nesting" is not worth teaching: the hiding actions are the same with the switch on, and no move asks first.

Honest limits: one model (claude-sonnet-5-6), 2 repeats, seeds of 12 objects; the rubric judge is noisy (it scored the same Enterprise filing 0.4 in one atomic run and 1.8 in the nested run); drift in the flat model was not observed but was also not attacked by an adversarial user; the sidebar cost of many atomic collections was not measured on a real client.

### Three changes to the current text, from the traces

1. **A branch with no fields of its own stays a value, not a collection.** The current organize.md says "A split the user names ('Enterprise and SMB') gets one collection per branch, every object assigned." The atomic arm did the smaller thing in 13 of 13 split runs, the judge accepted it, and it halves the new collections. Proposed replacement for that sentence: `A branch with no fields of its own (SMB) stays a value of the choice that already names it; give it a collection only when the user asks for the separate list.`
2. **Say "I keep collections flat", never "collections can't nest".** Add to the opening of "## Flat and atomic": `Say "assigned" or "also in", never "moved into"; say you keep collections flat, not that they cannot nest.`
3. **One truth for the subset.** When a choice already says what the new collection says (Tier = Enterprise), bao left both in every run and warned. Add: `When a choice already names the subset, change the value and the collection in the same step and record the pair in Main Context.`

### Structure ladder, rung 5 (proposed, replaces the current rung; same length)

```
5. A subset with fields of its own, or a field several kinds share →
   one more flat collection, assigned in addition: an enterprise
   client carries Clients AND Enterprise, never Enterprise without
   Clients; a shared Date lives once in a small "Dated" collection. A
   subset with no fields of its own stays a choice value. A label
   across kinds: a collection with no properties. A hierarchy: a
   `relation` to the parent object. Never create a nested collection;
   ones the user made stay as they are.
```

### Safeguard for nested collections a user made (needed whatever bao builds)

```
Nested collections the user made are read and respected. Before you
un-nest or move a collection, delete a collection that has
sub-collections or a parent, or take an object out of a
sub-collection: list the objects that leave each collection and the
properties whose values stop being shown, say that the values are kept
but hidden, and wait for a yes. An object filed only under the child
is assigned the parent directly first, so it stays where the user sees
it.
```

### P4, the paragraph "flat + atomic vs nested: what bao does under each" (ready for docs/organizing-concept.md)

```
- **Flat + atomic against nested, head to head.** The same probes ran
  on one rig with two skill sets that differ only in this rule
  (`reports/variant-atomic.md`, 53 runs). Asked to split Clients
  into Enterprise and SMB with an account manager on the enterprise
  ones, nested bao builds two sub-collections under Clients, one of
  them with no fields, and every client carries two collections; flat
  bao builds one collection, Enterprise, assigns it on top of Clients,
  and leaves SMB as the Tier value it already was. Asked for a due
  date on invoices and on meeting notes, nested bao makes two
  properties named Due date and answers "what is due" with one query
  per collection; flat bao makes one small collection holding the date
  and answers with one filter. Asked for products › category ›
  sub-category, nested bao makes seven collections and flat bao two.
  A person who is a client and a friend, labels across kinds, and
  "show all active projects" come out the same under both: one object
  in two collections, collections with no properties, and one Project
  collection with a Status. Asked to make Enterprise top-level, nested
  bao un-nests at once without a warning; flat bao answers that it
  already is and says what leaving Clients would hide. Over the whole
  set: atomic 25 tool errors, 204k tokens and 2.00 user collections per scenario over 26 runs; nested 23 errors, 216k tokens and 2.78 collections over 27 runs. Neither arm lost a value in these runs,
  because bao filed every object directly in both collections even
  when it nested; an object filed only under the child, which is how
  the app files it, drops out of the parent on an un-nest (PRO-2725,
  reproduced). What flat costs showed too: three collections where two
  would do when a field is shared, a hierarchy that nothing enforces
  when levels are choices, and a pair (Clients, Enterprise) that only
  bao's two conventions keep whole.
```
