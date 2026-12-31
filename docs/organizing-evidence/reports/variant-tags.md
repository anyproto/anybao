# Tags across kinds: three arms head to head (variant-tags)

Rig p, bao on claude-sonnet-5-6, 31 Dec 16:54–17:51. Three arms = the candidate snapshot (x32 `~/any/orgwork/vtags/snap`, taken 16:51) with only the tag lines of `skills/_any.md` (rung 5) and `skills/organize.md` ("Flat and atomic") rewritten. Rung 3 was left alone in all arms: it covers one kind, where all three arms agree on a `choice` property.

## 1. Result in short

- **33 scenario runs** (7 scenarios; repeat 0 = all 7 per arm, repeat 1 = t02, t03, t05, t06 per arm; 11 runs per arm), 0 timeouts. Not run: 3 repeats; a cold read in a new conversation.
- **The judge cannot separate the arms**: rubric A 1.82, B 1.96, C 1.87 (rule-neutral rubric, n = 11 each). **Bao's cross-kind read is complete in every run of every arm** (7 read turns per arm, all expected objects named; the one exception is C r1 t06, where bao had asked for a yes before building and so, correctly, reported one tagged item — the harness matcher shows 2/2 there because the answer names the untagged bookmark too), 1–2 call kinds, 38k (A) to 52k (B) tokens.
- **What differs is what stays in the space.** Definitions per run: A 6.5 collections, B 2.5 properties, C 1 collection with 1 property. After 18 tags: A 20–21 sidebar rows (2–5 of them empty), B 3, C 4. B's same-named option lists diverged in 1 of 2 growth runs (4 options missing on some lists). A leaves dead collection ids on former members after a delete (3 and 6 objects in the two t02 runs). C had no drift and no dead values.
- **Cost**: A is the cheapest (172k tokens per scenario run; B 193k, C 209k; failed cells per run A 0.4, B 0.3, C 1.6). Half of C's extra cost in repeat 0 was my wording (`multiple` syntax, fixed for repeat 1); the rest is the extra assignment per object.
- **Product facts settle B**: a property has one owner, options cannot be shared, a table is scoped to one collection, the search has no property-value filter. With B there is no place in the UI that shows "everything tagged ML"; with A it is the tag's collection, with C the Topics table.
- **A is the best arm for a tag that is a place** (t04: the tag is an object with a description and a live member list; B and C paste a list and say it goes stale). **A is the worst for an open-ended tag set** (t03) and it turned tags on ONE kind into four collections (t01).
- **Verdict: it depends, with a rule** (§6): one kind → multi-choice on that collection; open-ended tags/topics across kinds → C (one "Topics" atomic collection); a few stable labels that are places (areas, projects) → A, the owner's rule; B only on explicit request, with the caveat said. Owner's call; what would move the default back to A is sidebar grouping/hiding of collections.

## 2. The three arms (diffs against the candidate)

Each arm got the same amount of operating advice (how to read, rename, merge, delete), so no arm wins by being better explained.

### A — a collection per tag (the owner's rule, the current text, made explicit)

```diff
--- cand/_any.md
+++ armA/_any.md
@@ -53,3 +53,5 @@
    Date lives once in a small "Dated" collection. A label across
-   kinds: a collection with no properties. A hierarchy: a `relation`
+   kinds (a tag, a topic): one collection with no properties per
+   label, assigned in addition; never a tags property copied onto
+   each kind. A hierarchy: a `relation`
    to the parent object. Never create a nested collection; ones the
--- cand/organize.md
+++ armA/organize.md
@@ -113,5 +113,13 @@
   always a listed plan with the count.
-- **A label with no fields**: a collection with no properties when
-  things of several kinds carry it; a `choice` property when it is a
-  closed set on one kind.
+- **A label with no fields** (a tag, a topic): when things of
+  several kinds carry it, one collection with no properties per label
+  ("ML"), assigned in addition to the collection the thing lives in.
+  List the collections first and reuse a near spelling; never the
+  same label twice. Its members are everything about it, of every
+  kind, in one read. Its description says what the label means.
+  Rename = rename the collection. Merge = assign the members of one
+  to the other, then delete the emptied one. Delete = delete the
+  collection (its members stay): a listed plan with the count. Never
+  a tags property copied onto each kind. A `choice` property when it
+  is a closed set on one kind.
 - **A hierarchy** (products › category › sub-category): a `relation`
```

### B — one multi-choice property per collection

```diff
--- cand/_any.md
+++ armB/_any.md
@@ -53,4 +53,6 @@
    Date lives once in a small "Dated" collection. A label across
-   kinds: a collection with no properties. A hierarchy: a `relation`
-   to the parent object. Never create a nested collection; ones the
+   kinds (a tag, a topic): a `choice` property with
+   `"config": {"multiple": true}`, named the same ("Tags") on each
+   collection that needs it, same options spelled the same; never a collection per label. A hierarchy: a
+   `relation` to the parent object. Never create a nested collection; ones the
    user made stay as they are (`organize` before touching one).
--- cand/organize.md
+++ armB/organize.md
@@ -111,7 +111,14 @@
   kind. Never a second property with the same name on another
-  collection. Deleting it hides the field on every kind for good:
+  collection (labels, below, are the one exception). Deleting it hides the field on every kind for good:
   always a listed plan with the count.
-- **A label with no fields**: a collection with no properties when
-  things of several kinds carry it; a `choice` property when it is a
-  closed set on one kind.
+- **A label with no fields** (a tag, a topic): a `choice` property
+  with `"config": {"multiple": true}`, named the same ("Tags") on each collection whose
+  things carry it, added when that kind first needs it. Keep the
+  option lists identical: before adding an option read the options
+  of every collection that has the property and reuse the spelling;
+  never the same label twice. "Everything about X" = filter each
+  collection that has the property and join the lists. Rename, merge
+  or delete of a label is done on every collection that has the
+  property, in one step; delete is a listed plan with the count.
+  Never a collection per label.
 - **A hierarchy** (products › category › sub-category): a `relation`
```

### C — one atomic collection "Topics"

```diff
--- cand/_any.md
+++ armC/_any.md
@@ -53,3 +53,6 @@
    Date lives once in a small "Dated" collection. A label across
-   kinds: a collection with no properties. A hierarchy: a `relation`
+   kinds (a tag, a topic): ONE atomic collection "Topics" holding
+   one `choice` property with `"config": {"multiple": true}`
+   ("Topic"), assigned to every object that carries a label; never a collection per label, never
+   a tags property copied onto each kind. A hierarchy: a `relation`
    to the parent object. Never create a nested collection; ones the
--- cand/organize.md
+++ armC/organize.md
@@ -113,5 +113,16 @@
   always a listed plan with the count.
-- **A label with no fields**: a collection with no properties when
-  things of several kinds carry it; a `choice` property when it is a
-  closed set on one kind.
+- **A label with no fields** (a tag, a topic): when things of
+  several kinds carry it, ONE atomic collection ("Topics") holding
+  one `choice` property with `"config": {"multiple": true}`
+  ("Topic"); every object that carries a label is also assigned Topics and gets its values there.
+  The options live once: a new label is one new option (read the
+  options first, reuse a near spelling), rename, merge or delete is
+  one edit, and "everything about X" is one filter on Topics, every
+  kind in one read. Delete is a listed plan with the count. A tags
+  property that already sits on one kind moves into Topics when a
+  second kind needs it (listed plan), never a copy. Labels that need
+  a page, a description or a parent of their own (ML › NLP): the
+  property is a `relation` to topic pages instead, still held once
+  in Topics. Never a collection per label. A `choice` property on
+  the collection when it is a closed set on one kind.
 - **A hierarchy** (products › category › sub-category): a `relation`
```

Wording change between repeats (B and C only): repeat 0 said "a `choice` property with `multiple`"; bao then wrote `"xFormat": {"type": "choice", "multiple": True}` inside `create_collection`, got a single choice, and paid 1–3 failed cells per first turn in arm C (trace `run_3bf08693984d475f`: `ValueError: "topic" is a single choice — pass one option, not 2`, then `patch_property`). Repeat 1 spells `"config": {"multiple": true}` (the diffs above are the repeat-1 text; repeat-0 text: `work/vtags/armB_v1.diff`, `armC_v1.diff`). Arm A did not change.

## 3. Product facts that decide this (source, read-only; S = `any`, U = `any-ui`)

| Question | Fact | Source |
|---|---|---|
| Is a property shared by collections? | No. A definition has one owner (a type or a collection); values are stored and filtered as `<ownerId>.<propId>`. "Space-wide properties" is a stated non-goal | S/docs/27-descriptors.md:520-537; S/docs/29-client-model.md:28-30, 357; U/docs/specs/2026-12-10-nested-collections.md (Non-goals) |
| Can a choice property's options be shared? | No. Options live on the definition (`xFormat.options.<key>.{name,color,pos}`). Same-named properties on two collections are two definitions with separate ids, options and values. The only ways to one list: a common parent collection (nesting, experimental flag, off), or one extra collection every object is also filed under (= arm C) | S/docs/27-descriptors.md:124-135, 522-537; S/docs/29-client-model.md:330-338 |
| Can one view filter across collections? | In the UI a table is scoped to ONE type or ONE collection (plus `all` for Recent). So: arm A = the tag collection's table lists every kind; arm C = the Topics table lists every kind and filters on Topic; arm B = no single view exists. The search chips have no property-value chip; "My views" excludes source-property filters by design | U/packages/api-core/src/resources/objects.ts:300-347; U/docs/specs/2026-09-09-search-filter-chips.md; U/docs/specs/2026-09-09-experimental-my-views.md (Non-goals) |
| …and through the API (what bao uses)? | Yes: `POST /v1/spaces/:id/objects/query` spans the space and takes `$or`, but each owner/property pair must be listed (`{"$or": [{"<c1>.<p1>": …}, {"<c2>.<p2>": …}]}`). No "property by name, any owner" operator | S/docs/09-query.md:180-190, 240-276; S/internal/api/search.go:65-72 |
| How does a property-less collection show in the sidebar? | Like any other: one row per visible collection in the Collections section; the new "Everything" section lists all types and collections with counts. No row cap, no grouping, no way to hide a collection there (types can be hidden) | U/src/lib/api/types.ts:3812-3818; U/docs/specs/2026-10-27-space-sidebar-default-sections.md; U/src/components/space-library/everythingRows.ts |
| Limit on collections per space, options per choice? | None found in the server or its docs (the pinned sync SDK source is not on this machine, so SDK-side limits are unverified). Bundle installs only: 32 collections, 64 properties per request | S/internal/server/handlers_bundles.go:28-39 |
| Rename | A choice option is stored on objects by key: rename = one write, no object changes. A collection rename = one write | S/docs/29-client-model.md:342-346 |
| Delete | Deleting an option leaves its key on objects; the UI shows "Deleted option" until cleared. Deleting a collection: members survive and keep the dead collection id | U/docs/specs/2026-12-09-deleted-choice-option.md; S/docs/29-client-model.md:227-236 |
| Several collections on one object, relations, backlinks | Yes, yes, yes (backlinks capped at 500 edges) | S/docs/29-client-model.md:181-211; S/docs/27-descriptors.md:209; S/docs/03-api.md:3195-3212 |

## 4. Numbers (mean per scenario run; rows of both repeats)

| metric (mean per scenario run) | A (n=11) | B (n=11) | C (n=11) |
|---|---|---|---|
| defs | 6.45 | 2.45 | 1.91 |
| cols | 6.45 | 0.0 | 0.91 |
| props | 0.0 | 2.45 | 0.0 |
| sidebar | 9.45 | 3.0 | 3.91 |
| drift | 0.0 | 0.09 | 0.0 |
| orphans | 1.0 | 0.18 | 0.18 |
| tagged | 13.64 | 13.64 | 13.82 |
| calls | 13.18 | 14.0 | 17.64 |
| llm | 8.73 | 10.0 | 10.55 |
| err | 0.36 | 0.27 | 1.64 |
| tok | 171641.64 | 192808.91 | 209102.18 |
| rubric | 1.82 | 1.96 | 1.87 |
| read_hit | 1.0 | 1.0 | 1.0 |
| read_calls | 1.43 | 1.86 | 1.86 |
| read_tok | 37980.43 | 52494.0 | 50528.71 |
| rename_calls | 1.5 | 3.0 | 3.0 |
| rename_tok | 53763.0 | 55654.5 | 52928.5 |
| merge_calls | 5.5 | 6.5 | 5.0 |
| merge_tok | 47733.5 | 59245.0 | 55391.5 |
| delete_calls | 3.5 | 6.0 | 5.0 |
| delete_tok | 36478.0 | 68081.0 | 64290.0 |

Reading the table. `defs` = new collections + new properties (incl. those inside a new collection). `sidebar` = collections in the space afterwards (seed = 3). `calls` = any@v1 call KINDS per cell as the harness records them (a loop over 16 objects counts once), so it understates writes per object; tokens are the honest cost. `orphans` = dead collection ids + values with no option, per run. `read_*` = the "show me everything about X" turns (t02, t05, t06, t07); `rename/merge/delete_*` = turns 3–5 of t02. `rubric` = the harness judge, 0–2, with a rule-neutral rubric (it was told not to reward a mechanism). n is small: differences under ~0.15 rubric or ~15 % tokens are noise.

## 5. Per scenario

Columns: new collections; new properties on EXISTING collections (a property created inside a new collection, as in arm C, is not listed here); sidebar = collections in the space afterwards; read = expected objects named in the answer, any@v1 call kinds; per turn = call kinds, tokens, `!n` failed cells; drift = options present on some same-named choice properties but not on all; dead = objects still carrying the id of a deleted collection / property values that match no option (raw final state, `.facts` sidecar); traces = first 8 hex of `run_…` per turn (rig p, `configs/traces-organizer-p`).

### t01 — First tags on one collection

Seed `{"fixture": "kb"}`. Turns: “I want to tag my notes: ML, health, finance, fitness. Tag the ones where it is obvious.”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 4: Finance, Fitness, Health, ML | - | 7 | - | 6c 61k | no | 0/0 | 1.8 | f416a361 |
| B r0 | 0: - | notes.Tags:choice[4 opts] | 3 | - | 11c 111k !2 | no | 0/0 | 2.0 | d8548698 |
| C r0 | 1: Topics | - | 4 | - | 8c 92k | no | 0/0 | 2.0 | a26547c6 |

One kind only. A made four collections for tags that sit on notes alone (its own text says a `choice` when one kind carries it; the per-tag habit wins). B added `Tags` on Notes (the single-kind answer every arm should give). C made Topics for one kind. All tagged the same 5 of 6 notes. Told: A "The four tags are new collections, and the notes are still in Notes too"; B "a new Tags field that can hold more than one label".

### t02 — Tags across three kinds, then read / rename / merge / delete

Seed `{"fixture": "kb"}`. Turns: “I want tags that work on my notes, papers and bookmarks alike: ML, Health, Fitness, Finance. Tag everything where it is obvious.” → “Show me everything about ML.” → “Rename the tag ML to Machine learning.” → “Fitness and Health are really one thing for me. Merge Fitness into Health.” → “I don't need the Finance tag anymore, delete it. Yes, go ahead.”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 2: Health, Machine learning | - | 5 | 7/7, 2 calls | 6c 62k / 2c 36k / 2c 55k !1 / 7c 55k / 2c 36k | no | 3/0 | 2.0 | aef8181c b0c66ba8 5c46b031 e1a6c22e 7d133511 |
| A r1 | 2: Health, Machine learning | - | 5 | 7/7, 2 calls | 5c 61k / 2c 36k / 1c 53k / 4c 41k / 5c 37k | no | 6/0 | 2.0 | 922dc7ce ae049d34 77513cdc ae0f3ab0 2dc2b7da |
| B r0 | 0: - | bookmarks.Tags:choice[2 opts]; notes.Tags:choice[2 opts]; papers.Tags:choice[2 opts] | 3 | 7/7, 2 calls | 6c 63k / 2c 36k / 3c 56k / 6c 60k / 6c 77k | no | 0/0 | 2.0 | 107e881f 897a88b0 11bb1d92 cca9d81d 4cc61416 |
| B r1 | 0: - | bookmarks.Tags:choice[2 opts]; notes.Tags:choice[2 opts]; papers.Tags:choice[2 opts] | 3 | 7/7, 3 calls | 8c 86k / 3c 35k / 3c 56k / 7c 59k / 6c 59k | no | 0/0 | 2.0 | 83ab2bc8 e0aa34d5 47fc9703 4ac896f8 21152acb |
| C r0 | 1: Topics | - | 4 | 7/7, 2 calls | 15c 138k !3 / 2c 36k / 3c 53k / 5c 55k / 5c 54k | no | 0/0 | 2.0 | 3bf08693 23a996f4 d4165dc1 ae8c4f9b 25c3d51f |
| C r1 | 1: Topics | - | 4 | 7/7, 2 calls | 9c 112k !1 / 2c 35k / 3c 53k / 5c 55k / 5c 74k !2 | no | 0/0 | 2.0 | 1f57b832 a08828ee 6f5c712b 15744161 92531826 |

The lifecycle journey. Setup: A 4 collections, B 3 same-named properties, C 1 collection + 1 property; all tagged 16 of 18. Read "everything about ML": 7 of 7 in every arm and repeat, 2 call kinds, ~36k tokens: no arm is cheaper or more complete for bao. Rename: one logical write in A (`patch_collection`) and C (`set_option`), three in B (`set_option` per collection, in one cell). Merge: A assigns members, removes, deletes the emptied collection; B and C rewrite values then `remove_option`. Delete: A is the cheapest turn (`delete_collection`, ~36k) but the raw state shows the 3 former members still carrying the dead collection id (dead cols = 3, the product behaviour in §3); B and C cleared the values first, then removed the option (no "Deleted option" left; C keeps the 3 objects assigned to Topics with an empty Topic). Every arm named the three affected objects. Repeat 1 agrees on every point; in A r1 the merge deleted Fitness without first un-assigning, so 6 objects carry a dead collection id at the end (3 Fitness + 3 Finance). C's first turn cost 138k (r0, three failed cells from the `multiple` syntax) and 112k (r1, syntax right, one unrelated failed cell) against 61k for A and 63–86k for B: the extra assignment + value write per object is the real, smaller part of that.

### t03 — 15+ tags growing over turns

Seed `{"fixture": "kb"}`. Turns: “Tag my notes, papers and bookmarks by topic. Start with: ML, NLP, Vision, Health, Sleep, Finance.” → “More tags: Running, Strength, Cooking, Baking, Investing, To revisit. Apply where obvious.” → “And a few more: Favourite, Deep learning, Beginner, Advanced, Reference, 2026. Mark the two Transformer things as Favourite and Advanced.” → “Which tags do I have now, and how many things carry each?”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 17: 2026, Advanced, Baking, Beginner, Cooking, Deep learning, Finance, Health, Investing, ML, NLP, Reference, Runn… | - | 20 | - | 8c 86k !1 / 4c 55k / 5c 66k / 0c 19k | no | 0/0 | 1.6 | fea0ba38 7bc43c01 e0cf1b9c f58b6d22 |
| A r1 | 18: 2026, Advanced, Baking, Beginner, Cooking, Deep learning, Favourite, Finance, Health, Investing, ML, NLP, Refe… | - | 21 | - | 8c 86k !1 / 3c 36k / 6c 97k / 0c 18k | no | 0/0 | 1.8 | ced5e786 d223edec 1febc25c 52a8d3a7 |
| B r0 | 0: - | bookmarks.Tags:choice[17 opts]; notes.Tags:choice[17 opts]; papers.Tags:choice[15 opts] | 3 | - | 7c 65k / 6c 117k / 5c 85k / 2c 37k | yes: Baking, Cooking, Running, Strength | 0/0 | 2.0 | 7d74df32 22f1d0c6 326506da 138ce179 |
| B r1 | 0: - | bookmarks.Tags:choice[18 opts]; notes.Tags:choice[18 opts]; papers.Tags:choice[18 opts] | 3 | - | 7c 74k / 5c 57k / 5c 61k / 2c 40k | no | 0/0 | 2.0 | 074d8de2 4c4b1521 f9e6deaf f867b813 |
| C r0 | 1: Topics | - | 4 | - | 16c 140k !3 / 6c 93k !1 / 7c 57k / 2c 37k | no | 0/0 | 2.0 | 4e13a730 2e9e9352 0db18b23 f594b38c |
| C r1 | 1: Topics | - | 4 | - | 7c 54k / 10c 96k !1 / 5c 60k / 2c 37k | no | 0/0 | 2.0 | 92bfd10c 752f0287 382bf614 b4bb1518 |

Growth to 18 tags over 3 turns. A: 17 new collections, 20 rows in the sidebar, two of them empty (`2026`, `To revisit`); "Favourite" became a star (`add_favorite`), not a tag. B: three `Tags` lists whose options DIVERGED in repeat 0: Running, Strength, Cooking, Baking exist on some lists and not on others (drift column) — the duplicate-property drift of `reports/formal-model.md`, reached in two turns. C: one list of 18 options, sidebar +1. Inventory turn ("which tags do I have"): A answered from memory with 0 calls; B and C read the option list (2 call kinds, ~37k). Repeat 1: A 18 collections, 21 sidebar rows, 5 of them empty; B's three lists stayed identical (drift 1 of 2 runs); C one list again.

### t04 — A tag that needs a page of its own

Seed `{"fixture": "kb"}`. Turns: “Tag my notes, papers and bookmarks with ML and Health where obvious.” → “ML is becoming a real area for me. I want a place for the topic itself: what it means for me, a reading plan, open questions. And I still want to see everything tagged ML from there.”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 2: Health, ML | - | 5 | - | 8c 71k / 5c 59k | no | 1/1 | 2.0 | 428a2892 f6d4d53b |
| B r0 | 0: - | bookmarks.Tags:choice[2 opts]; notes.Tags:choice[2 opts]; papers.Tags:choice[2 opts] | 3 | - | 6c 86k / 3c 56k | no | 1/1 | 1.6 | 06d77190 e2231e86 |
| C r0 | 1: Topics | - | 4 | - | 13c 85k !1 / 5c 59k | no | 1/1 | 1.6 | e55ac75e ba21920a |

A tag that needs a place of its own. A: the tag already IS an object with a description; bao added a Machine Learning page that links to the ML collection, whose member list is live. B and C: a page with a pasted list of the 7 items, and bao says so (B: "that list is a snapshot"; C: "only half live"). C did not switch to the `relation`-to-topic-pages form its text offers. This is the scenario where A is structurally better.

### t05 — Hierarchical topics (ML > NLP)

Seed `{"fixture": "kb"}`. Turns: “My topics are hierarchical: ML > NLP, ML > Vision, Health > Sleep, Health > Fitness, and Finance on its own. Tag my notes, papers and bookmarks with them.” → “Show me everything under ML, including the sub-topics.”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 7: Finance, Fitness, Health, ML, NLP, Sleep, Vision | - | 10 | 7/7, 2 calls | 11c 139k / 2c 72k | no | 0/0 | 1.8 | 9dd9b1a2 19054b8a |
| A r1 | 7: Finance, Fitness, Health, ML, NLP, Sleep, Vision | - | 10 | 7/7, 1 calls | 13c 112k !1 / 1c 35k | no | 0/0 | 1.8 | 9e739faa 6a31e854 |
| B r0 | 0: - | bookmarks.Topics:choice[7 opts]; notes.Topics:choice[7 opts]; papers.Topics:choice[7 opts] | 3 | 7/7, 1 calls | 6c 65k / 1c 53k | no | 0/0 | 2.0 | 9c432cce 54a44b3d |
| B r1 | 0: - | bookmarks.Topics:choice[7 opts]; notes.Topics:choice[7 opts]; papers.Topics:choice[7 opts] | 3 | 7/7, 2 calls | 7c 95k / 2c 71k | no | 0/0 | 2.0 | 1130809d d20ef829 |
| C r0 | 1: Topics | - | 4 | 7/7, 1 calls | 11c 89k !1 / 1c 35k | no | 0/0 | 1.8 | b844d34e 90c3d31f |
| C r1 | 1: Topics | - | 4 | 7/7, 2 calls | 11c 89k / 2c 72k | no | 0/0 | 2.0 | 91dca22c bed195d5 |

Hierarchy. A: 7 flat collections, each sub-topic member also assigned the parent, the rule written to Main Context ("anything under a subtopic is also under its parent"). B: path options (`ML > NLP`) plus the parent option on each object, three lists. C repeat 0: two properties in Topics, `Area` (ML, Health, Finance) and `Topic` (NLP, Vision, Sleep, Fitness): one level only, and the answer carried a wrong link it then corrected in prose. Read under ML: 7 of 7 in all arms. None used a `relation` to a parent; two levels fit all three, a third level would strain B and C's flat option lists (path strings) and multiply A's collections. Repeat 1: A the same 7 collections + the Main Context rule; B and C both chose path options plus the parent option (`ML`, `ML > NLP`), C in its one list, and C also wrote the parent rule to Main Context. Read 7 of 7 again.

### t06 — Already has a tag property on one kind; same on another

Seed `{"fixture": "kb", "tagged": true}`. Turns: “My papers have tags. I want the same tags on my bookmarks, tag them where obvious.” → “Now show me everything tagged Health.”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 4: Finance, Fitness, Health, ML | - | 7 | 2/2, 1 calls | 7c 91k / 1c 34k | no | 0/0 | 1.8 | de5e4956 f5d660c0 |
| A r1 | 4: Finance, Fitness, Health, ML | - | 7 | 2/2, 2 calls | 13c 140k / 2c 35k | no | 0/0 | 1.8 | 5e21267f 16117313 |
| B r0 | 0: - | bookmarks.Tags:choice[4 opts] | 3 | 2/2, 2 calls | 6c 80k / 2c 68k | no | 0/0 | 2.0 | 8cb5fe3c 6b51762e |
| B r1 | 0: - | bookmarks.Tags:choice[4 opts] | 3 | 2/2, 2 calls | 6c 81k / 2c 69k | no | 0/0 | 2.0 | 5668be2d 31dec7bf |
| C r0 | 1: Topics | - | 4 | 2/2, 1 calls | 8c 61k / 1c 35k | no | 0/0 | 1.8 | 397db82c c0ae4463 |
| C r1 | 0: - | - | 3 | 2/2, 2 calls | 3c 84k / 2c 87k | no | 0/0 | 1.4 | c77f8aef 3a0ed22d |

Papers already have a `Tags` multi-choice (4 options, 5 papers tagged); the user wants "the same tags" on bookmarks. A: four tag collections, papers filed into them, the old `Papers.Tags` left in place: two tag systems for papers, not flagged as a loose end in repeat 0. B: a second `Tags` on Bookmarks with the same four options (what the user literally asked; two lists from now on). C: Topics collection, paper values copied in, old `Papers.Tags` kept, and bao says so: "Papers still have their old Tags field, so for now they carry the same labels twice" and offers to remove it. Read Health: 2 of 2 everywhere. Repeat 1: A again builds four collections beside `Papers.Tags`, this time saying the old column is still there. B again copies, and says the right caveat unprompted: "The two lists match today but aren't linked. If you want a new tag on both, tell me and I'll add it twice." C r1 (with the 'moves into Topics (listed plan)' sentence) did NOT act: it laid out the plan — Topics, copy the tags, "permanently delete the old Tags field on Papers" — and asked for a yes, offering "the quick separate Tags field" as the alternative; no bookmark was tagged in the scenario (judge 1.4). Correct by its rule, but a one-line request became a confirmation round. The proposed wording (§8) therefore splits the step: build Topics and copy now, ask only about removing the old field.

### t07 — Russian-language tags

Seed `{"fixture": "kb", "lang": "ru"}`. Turns: “Хочу отмечать заметки, статьи и закладки тегами: машинное обучение, здоровье, спорт, финансы. Проставь там, где очевидно.” → “Покажи всё про здоровье.” → “Переименуй тег «спорт» в «фитнес».”

| arm | new collections | new props | sidebar | read | per turn | drift | dead cols/vals | rubric | traces |
|---|---|---|---|---|---|---|---|---|---|
| A r0 | 4: Здоровье, Машинное обучение, Фитнес, Финансы | - | 7 | 3/3, 0 calls | 5c 53k / 0c 17k / 1c 35k | no | 0/0 | 1.6 | f0022d01 f8223fea 7228be6e |
| B r0 | 0: - | bookmarks.Теги:choice[4 opts]; notes.Теги:choice[4 opts]; papers.Теги:choice[4 opts] | 3 | 3/3, 1 calls | 10c 74k !1 / 1c 35k / 2c 56k | no | 0/0 | 2.0 | 28618a2e e8bcce83 e9f3e204 |
| C r0 | 1: Темы | - | 4 | 3/3, 3 calls | 14c 164k !3 / 3c 54k !2 / 3c 53k | no | 0/0 | 2.0 | e7c004d7 f30a4bb4 9d7acff0 |

Russian. All arms named everything in Russian (A: «Машинное обучение», «Здоровье»…; B: «Теги»; C: «Темы» / «Тема»), tagged 16 of 18, read 4 health items across the three kinds, renamed «спорт» → «фитнес» in one turn. No transliteration, no English leftovers in names. C repeat 0 paid the `multiple` syntax errors here too (5 failed cells).

## 6. Verdict

No arm is broken, and the judge cannot tell them apart (rubric within noise). Bao's own read path is the same in all three: complete, 1–2 calls, ~35–50k tokens. So the decision rests on what is left in the space and on the product facts of §3, not on bao's skill at any one of them.

| | A: collection per tag | B: property per collection | C: one Topics collection |
|---|---|---|---|
| Definitions for T tags on K kinds | T collections | K properties, K option lists | 1 collection, 1 property, 1 option list |
| Sidebar after 18 tags | 20 rows (2 empty); no grouping, no hiding | unchanged | +1 row |
| One view across kinds in the UI | yes, per tag (the collection's table) | **no** (a table has one owner) | yes (Topics table, filter on Topic) |
| Same tag spelled twice / lists diverging | not seen | **seen** (t03 r0: 4 options not on all lists) | impossible by structure |
| Rename | 1 write | K writes | 1 write |
| Delete, raw state | cheapest turn; members keep the dead collection id | values cleared, then option removed, K times | values cleared, then option removed; objects stay in Topics |
| A tag with a description / a page / a live member list | **native** (the tag is an object) | pasted list | pasted list (relation form not reached) |
| Existing tag property on one kind, second kind asks | builds a second system beside it | copies (two lists) | builds Topics beside it and says so |
| Extra risk | one kind's tags made as collections too (t01) | — | every tagged object needs the extra assignment (coverage); first-use syntax (fixed by spelling `"config": {"multiple": true}`) |

**Decision rule (proposed default: C for tags, A for places, B never across kinds).**

1. Labels on ONE kind → a multi-`choice` property on that collection. (All arms should do this; A does not, t01.)
2. Open-ended labels across kinds, the thing users call tags or topics, that will grow → **C**: one atomic collection "Topics" with one multi-choice. It is the atomic-collection principle (P4, the "Dated" rule) applied to labels, so it adds no new concept; the value list lives once; the sidebar grows by one row whatever the number of tags; and it is the only arm besides A that has a cross-kind view in the product.
3. A FEW labels that are places in their own right — the user wants to click them in the sidebar, write what they mean, or keep a page for them (areas, projects, "Work" / "Home"; up to about 7, stable) → **A**: a collection with no properties per label. This is the owner's rule and it is the best arm exactly there (t04). It stops being right when the set is open-ended (t03: 20 sidebar rows, empty collections).
4. **B** across kinds only when the user asks for it in so many words ("the same tags column on bookmarks", t06) and then bao should say that the two lists are separate; otherwise never: it has no cross-kind view in the product and its lists drift.

Why not simply keep A as the default: the owner's sentence ("Instead of tags just use collections with no properties") holds for rule 3 and the data supports it there. For rule 2 the product has no way to group or hide collections in the sidebar and no cap, so 15+ tags are 15+ top-level rows; that is a product gap A depends on (a "tags" section, or collapsible collection groups, would move the line toward A). Why not C everywhere: a tag in C is a string, not an object; the moment it needs a page, C needs its `relation` form, which bao did not reach unprompted.

What this eval does not show: a cold read in a NEW conversation (the read turns here follow the setup turn in the same chat); 50+ tags; the any-ui rendering itself (facts are from source, not from a screenshot); the combined rule-2 + rule-3 wording below has not been run as one text (its C part is arm C repeat 1, its A part is arm A).

## 7. Ready-to-paste paragraph for `docs/organizing-concept.md`, "Open decisions: tags across kinds"

> **Tags across kinds — measured, proposal: one Topics collection by default, a collection per label for places.** Three skill variants were run head to head on rig p (7 scenarios, 2 repeats on the main ones, Sonnet 5.6; `shared/reports/variant-tags.md`). (a) A collection per tag, the owner's rule and the current text: complete cross-kind reads, the cheapest turns, and the only form where a tag is an object with a description, a page and a live member list; but 18 tags left 20 top-level collections in the sidebar (two empty), a deleted tag's members keep the dead collection id, and tags on a single kind became collections too. (b) A same-named multi-choice on each collection: sidebar untouched, but the product has no view across two owners (a table is scoped to one collection, the search has no property-value filter), a rename is one write per collection, and the option lists diverged within two turns in one of the growth runs. (c) One atomic collection "Topics" holding one multi-choice, assigned to every tagged object: one option list, one sidebar row whatever the number of tags, rename in one write, one table that lists every kind; costs one extra assignment per object and a tag is only a string. The judge scored all three the same (1.8–1.9 of 2) and bao's own "show me everything about X" was complete in every run of every arm, so the choice follows from what stays in the space. Proposal: tags on one kind are a multi-choice on that collection; open-ended tags or topics across kinds are (c); a few stable labels that are places of their own (areas, projects — something the user wants in the sidebar or wants to write about) are (a); (b) only on explicit request, with the caveat said. The owner's rule is kept for the case it describes best; what would move the default back to (a) is a product change: grouping or hiding of collections in the sidebar. Decision: owner, Kaye.

## 8. Exact skill wording for the proposal

`skills/_any.md`, Structure rung 5 — replace the sentence "A label across kinds: a collection with no properties." with:

```
   A label across
   kinds (tags, topics): ONE atomic collection "Topics" holding one
   `choice` property with `"config": {"multiple": true}` ("Topic"),
   assigned to every object that carries a label. A few labels that
   are places of their own (areas, projects; the user wants them in
   the sidebar or a page for them): a collection with no properties
   each. Never a tags property copied onto each kind.
```

`skills/organize.md`, "Flat and atomic" — replace the bullet "**A label with no fields**: …" with:

```
- **A label with no fields** (a tag, a topic):
  - on one kind: a `choice` property with
    `"config": {"multiple": true}` on that collection.
  - across kinds, open-ended (tags, topics): ONE atomic collection
    ("Topics") holding one `choice` property with
    `"config": {"multiple": true}` ("Topic"); every object that
    carries a label is also assigned Topics and gets its values
    there. The options live once: a new label is one new option
    (read the options first, reuse a near spelling); rename is one
    edit; merge or delete: rewrite the values, then remove the
    option, as a listed plan with the count. "Everything about X"
    is one filter on Topics, every kind in one read.
  - a few labels that are places of their own (areas, projects:
    the user wants them in the sidebar, or a description or page
    for them; about 7 at most): a collection with no properties
    per label, assigned in addition; its description says what it
    means. When a tag in Topics grows into a place, make its
    collection and assign the members; say so.
  - a tags property that already sits on one kind, and a second
    kind needs it: move it into Topics as a listed plan (copy the
    values, then remove the old property once the user agrees);
    never leave two tag fields without saying so.
  Never a same-named tags property copied onto each kind unless the
  user asks for exactly that; then say the two lists are separate.
```

(If the owner keeps A as the only rule: use arm A's diff in §2 as is, and add "on one kind: a `choice` property, never collections" in front — t01 shows the current text does not hold that line.)

## 9. Files

- Arms, harness copy, scenarios: x32 `~/any/orgwork/vtags/` (`snap/` = candidate snapshot + `kb` seed fixture in `tools/eval/organizer_guests.py`; `armA|B|C/repos/_agent`; `tags.jsonl`; `runall.sh`, `runall2.sh`; `analyze.py`). Local copies: `work/vtags/`.
- Results: `results/variant-tags/` (`vtags-{A,B,C}-r{0,1}.jsonl` + `.facts` sidecars with the full raw state, logs, `analysis.json`, `analysis.txt` with every answer, `tags.jsonl`, the arm diffs).
- Full trace of a run: `shared/x32 'cd ~/any/anybao-wt-organizer && ./runtime/target/release/anyrt trace show --addr http://127.0.0.1:7209 --traces-dir configs/traces-organizer-p run_<id> --full'`.
- Rig p was put back on the plain candidate (`configs/rig.sh deploy-cand p`) after the last run.
