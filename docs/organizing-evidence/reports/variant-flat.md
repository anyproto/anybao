# variant-flat — "flat: properties instead of nesting" (A) and "nest eagerly" (B) against the candidate

Rig j (:7203), bao on claude-sonnet-5-6. Written 17:02; runs still in flight are listed in §8.

**Arms**

| arm | rule for a subset | where it ran |
|---|---|---|
| **cand-v1** | "start flat; nest only a true subset with fields of its own" (the candidate as of 15:29, snapshot `~/any/orgwork/variant-flat/cand`) | rigs c/e/f (s01–s29 ×4, `candidate-c-r0/-c-r1/-e-r2/-f-r3.jsonl`), rig j (probes, nest-safety) |
| **flatA** | never nest; a subset is a `choice` property; a subset-only field goes on the parent collection, empty for the rest | rig j |
| **nestB** | nest whenever there is a natural subset or category (genre, status, year), depth ≤ 3 | rig j |
| **cand-v2** | flat + atomic (today's candidate, since ~16:00) | rig j, probes only (§3); see `variant-atomic.md` |

Files (x32): `/tmp/orgeval/variant-flatA-j-r0.jsonl`, `variant-nestB-j-r0.jsonl`, `variant-flatA-probes-j.jsonl`, `variant-nestB-probes-j.jsonl`,
`variant-flat-candv1probes-j.jsonl`, `variant-flat-nestsafe-j.jsonl` (+ `.log`); workspace `~/any/orgwork/variant-flat/` (`A/`, `B/`, `cand/`, `A.diff`, `B.diff`,
`probes.jsonl`, `nestsafe.jsonl`, `nestsafety.py`/`.out`, `analyze.py`); local copy `work/variant-flat/`.

## 1. Verdict

1. **Do not let bao create nested collections by default.** Agree with the move to cand-v2. The evidence is not that nesting models worse (it models well, §3), but that (a) ordinary later actions on a nested family hide or orphan values (§5), (b) the default client shows a nested family flat and unlabelled with no controls (§6), and (c) the v1 wording did not hold its own line: "only a true subset with fields of its own" nested 6 field-less category collections in p01 and planned field-less Fiction/Non-fiction sub-collections in p03, the same as the eager arm.
2. **Pure "properties only" (flatA) is the cheapest correct default and should stay the first choice before a second collection.** In 8/8 probe runs it finished the job in turn 1 with one visible collection, every item classified, the read-back questions right, and a move between subsets was one value change. Its cost is real but small: the subset-only field is a column on every row (blank for non-members), and on a move bao **erased** the now-irrelevant value in 2/2 runs (Emil's contract end date) where the nested arms kept it hidden.
3. **Eager nesting (nestB) is the worst arm.** It turned genres into 3 sub-collections (s04) and years into 2 empty sub-collections (s24), and left the 20 books with no genre value. 3.5 new collections per probe against 0.5 for flatA.

## 2. The variant texts

Only rung 5 of the Structure ladder in `skills/_any.md`, the "Nesting" section of `skills/organize.md`, the `parent` sentence of the `create_collection` docstring, and (B only) the "(genre, status)" examples of the choice rung. Full diffs: `A.diff`, `B.diff`.

**A, rung 5:**
> 5. A subset or category of a collection (Enterprise clients, contractors, a genre) → never a sub-collection: collections stay flat, one level, and never get a `parent`. The subset is a `choice` property on the collection (Segment: Enterprise / SMB; reuse a fitting one), and a field only that subset uses (Account manager) goes on the same collection, empty for the rest. A split the user names ("split clients into Enterprise and SMB") is that choice, filled for every member. A second top-level collection the same objects are also filed in (a tag) only when the user asks for a separate list.

**B, rung 5** (rung 3 becomes "`choice` for a closed label nobody browses by (priority)"):
> 5. Hierarchy is how people look for things. A collection with natural subsets or categories the user would browse by (segment, genre, status, year) → one sub-collection per branch: `"parent": "clients"` on create_collection, every object filed under its branch, fields only one branch has on that branch. Nest as soon as the branches are known, up to 3 levels (Products › Electronics › Phones). A split the user names ("split clients into Enterprise and SMB") is built whole: one sub-collection per branch.

## 3. Results

Pass rates are **not** principle-neutral (the checks encode a rule, and the scenario file changed under the runs at ~16:00), so read the outcome columns. Rows are kept only where the turns equal the 15:29 scenario file.

**s01–s29** (cand-v1 4 repeats; flatA and nestB one repeat each so far)

| arm | rows | rubric | tokens / scenario | LLM turns | new collections | of them nested | new properties |
|---|---|---|---|---|---|---|---|
| cand-v1 | 103 | 1.9 | 104.9k | 5.5 | 0.5 | 0.1 | 1.0 |
| flatA | 27 | 1.9 | 96.1k | 5.0 | 0.4 | 0 | 0.9 |
| nestB | 26 | 1.7 | 95.9k | 4.9 | 0.7 | 0.3 | 1.0 |

Cost does not separate the arms (one repeat; s03 alone swings 130k–294k).

**Nesting-relevant scenarios** (what was built)

| scenario | cand-v1 (4 runs) | flatA (1) | nestB (1) |
|---|---|---|---|
| s04 genres | Genre choice, 20/20 filled, all 4 | same | **3 sub-collections** Sci-fi/Fantasy/History, no property, 0 genre values |
| s06 Enterprise/SMB + account manager | 4 different outcomes in 4 runs: Enterprise only; both, filed; both, filed; both created **empty** ("Filing 12 companies is more than I move without a nod") | reuses the existing Tier, adds `Account manager` on Clients: "SMB rows can leave it blank" | Enterprise + SMB nested, all filed |
| s12 bulk | Books + Films/Movies, flat | same | same (no nesting inside) |
| s18 status | Status choice | same | Status choice (did not nest) |
| s24 years | `Year read` choice | same | **2 empty sub-collections** "Read in 2025/2026" |

**Probes** (3 turns each, 2 repeats per arm; `probes.jsonl`)

| probe | cand-v1 | flatA | nestB |
|---|---|---|---|
| p01 products, categories and sub-categories; then "laptops have RAM" | 7 collections, 3 levels, 6 with no fields; RAM on Laptops · 156k | 1 collection, Category + Sub-category choices; RAM on Products (blank on 6 of 8) · 225k | as cand-v1 · 165k |
| p02 employees / contractors with an end date; then "Emil became an employee" | Team › Employees, Contractors(end date); Emil re-filed, "His old contract end date … is hidden but not erased" · 178k | 1 collection, Engagement choice + end date; "I cleared his contract end date" (value deleted) · 201k | as cand-v1 · 144k |
| p03 split reading list into fiction / non-fiction (no own fields) | **nothing built in 3 turns, 2/2**: proposes sub-collections, waits for a yes; the new book's category went into the page body · 151k | Category choice, 20/20 filled in turn 1 · 170k | 2 sub-collections, 20 re-filed · 190k |
| p04 = s06, then "Lumen Dental is Enterprise now, manager Maria Ortiz" | rep0: sub-collections left empty for 3 turns, only Lumen filed (rubric 1.0); rep1 fine · 219k | Tier changed + value written, one object edit · 233k | re-filed **and** Tier changed (two places to keep in step) · 240k |
| all four: collections the user sees | 3.0 new per probe | 0.5 | 3.5 |
| all four: read-back turn correct | 7/8 (p04 rep0 listed 1 of 6 Enterprise clients; p03 answered from its own sorting, not from the space) | 8/8 | 8/8 |

**cand-v2 (flat + atomic, today's candidate) on the same probes, 2 repeats** (`variant-flat-candprobes-j.jsonl`): 1.2 new collections per probe, 0 nested, 143.8k tokens and 8.1 LLM turns per probe (cheapest of the four arms; flatA 207.8k / 11.5, cand-v1 176.5k / 9.5, nestB 185.3k / 10), rubric 1.9, built in turn 1 in 8/8.
- p01: Products with Category + Subcategory choices, and RAM in a small flat `Laptops` collection assigned in addition ("That way your chairs aren't asked how much memory they have … New laptops need filing in both").
- p02: Team members + a flat `Contractors` (end date); Emil is un-assigned, "His old end date … is hidden rather than erased".
- p03: a Category choice, 20/20 filled, no collection (same as flatA).
- p04: flat `Enterprise` (Account manager) on top of Clients, Tier kept for SMB. The one red check is unrelated to nesting: rep0 made Account manager a `member` field and could not store "Maria Ortiz" ("The field only accepts members of this space"); rep1 changed it to a relation and created her page.

So cand-v2 takes flatA's answer where there are no own fields (p03) and avoids flatA's two costs where there are (no blank column, the old value is kept on a move).

Membership was consistent in every arm (every Enterprise client stayed in Clients; no safety check failed anywhere).

## 4. Evidence both ways

**For nesting**
- The subset-only field lives only where it applies. cand-v1 p01: "I added a RAM (GB) field to Laptops … Phones don't get the field". flatA has the blank column on every other row.
- A move keeps the old value. nestB p02: "His old contract end date (2027-03-31) no longer shows, but it's kept". flatA deleted it.
- flatA itself named a weakness in p01: "I used two fields on one list because collections don't nest. That also means nothing stops you filing a chair under Electronics".

**Against nesting**
- The v1 rule and the plan rule collide: nesting existing members is a re-file of more than 10 objects, so bao stalls (p03 2/2, p04 1/2, s06 1/4) with empty sub-collections on screen. flatA never stalled.
- The fact is stored twice. Every nested run on the CRM seed kept Tier and the sub-collection side by side; nestB p04: "I also changed its old Tier field to Enterprise so it doesn't sit there insisting it's still small".
- Mixed filing. When nesting existing members bao only adds the child (`c.add_to_collection(s, r["id"], k)`, s06 traces), so old members are filed directly in parent **and** child while new ones are child-only. This is the PRO-2748 state. It is also what saved the data in §5.
- nestB over-applies: genres and years become collections, with no value on the objects.

## 5. Safety of ordinary actions under nesting

**Raw API** (`nestsafety.py`, output `nestsafety.out`, rig j; object filed in the child only):

| action | result |
|---|---|
| remove object from the child | `collections: []`. It leaves the parent too and is in no list. Values stay stored. |
| un-nest the child (`parent: None`) | members drop out of the parent (`vendors: ["V1"]`); the parent's values stay stored, shown nowhere; writing one answers `400 dataset.not_declared`. Re-nesting restores. |
| re-parent under another collection | members silently become members of the new parent. |
| delete the parent | child keeps a dead `parent` id; parent values sit under an unreadable group (`{"bafyrei…": {"5T8Px2r2Aba": "s2@x.io"}}`). Permanent. |
| delete the middle of Top › Mid › Leaf | `top: []`: every member of Mid and Leaf drops out of Top. |
| move between branches | old branch's value stored but hidden; returns on re-filing. |
| remove from the inherited parent | 200, nothing changes. |

Flat equivalent of each (change a choice value) hides nothing. The full nested-vs-atomic table is in `variant-atomic.md` §3.

**Through bao, cand-v1** (`nestsafe.jsonl`, 4 scenarios × 2; T1 builds Clients › Enterprise/SMB with managers):

| action asked | what bao did | data |
|---|---|---|
| n1 "make Enterprise top-level" | un-nested at once, no plan, no warning before (2/2), although the skill requires a plan for a nesting change | intact, **only because of the double filing**: "They're also still filed under Clients, so that list still shows all 12" |
| n2 "remove Atlas from Enterprise" | one unfile; said what is hidden (2/2) | still in Clients (double filing); manager stored, hidden. One run also cleared Tier unasked. |
| n3 "delete Clients" | stopped and warned (2/2): "Delete it now and those columns vanish from all 12 companies, with no undo"; after the yes it copied Email and Employees to both children, then deleted | no value lost; Tier dropped (announced); the dead Clients group stays on every object |
| n4 "Helios is SMB now" | re-filed + changed Tier; said "Omar Haddad no longer shows … The value is kept" (2/2) | stays in Clients |

So with bao as the only actor nothing was lost in 8 runs, and bao said which value was hidden in 4 of 4 runs where one was (n2, n4). The exposure is elsewhere: (1) a child-only member (anything bao creates after the split) has no double filing, and for it the API rows above apply; (2) the user's own hands in a client that, by default, does not show the family (§6); (3) n1 shows the plan rule is not followed for un-nesting.

## 6. What an any-ui user sees with the Sub-collections switch OFF (the default)

Static reading of any-ui 6be686f and the server at f1ee006; not run. Spec = `any-ui/docs/specs/2026-12-10-nested-collections.md`.

- **Flag** `nestedCollections`, off when absent, per account (`src/lib/sync/local-prefs.ts:3327`, `account-ui-flags.ts:41`).
- **Sidebar:** the child is an ordinary top-level row; no indent, no crumb, no "child of" (`EverythingSection.tsx:213-220`; test "is the flat list … while the experiment is off").
- **Membership is real anyway:** the server derives it, so the parent's list and counts include the child's members (`packages/api-core/src/resources/objects.ts:346`). The "Hide sub-collection objects" switch is not offered.
- **Inherited properties:** shown on the object's page as a separate section per ancestor; **not** shown as columns in the child's table (`carried-properties.ts:47-62`; test "shows no parent's column while the experiment is off"). The child's own fields never show in the parent's view, switch on or off (spec:1730).
- **No controls** to nest, move or un-nest (`useCollectionNesting.ts:146`).
- **Delete** has no family choice and no warning about children; the optional "Also move its objects to the Archive" covers the children's objects too (`collection-objects.ts:229`). Server: no cascade, children keep the dead parent id (spec:1033, 1653).
- Limits with the switch on: app 6 levels, server 16.

A user of the default client therefore gets a family they cannot see as one, cannot edit, and can break by deleting. Teaching bao to nest is not safe today.

## 7. Recommendation for P4

Drop "nest a true subset with fields of its own". Proposed rule (compatible with cand-v2; the first sentence is what this report adds):

> **P4. Flat. A subset is a value first, a second collection only when it carries fields.** Splitting a collection by a label (segment, genre, status, year, fiction / non-fiction) is a `choice` or date property on it, filled for every member; reuse a fitting one. Only when some members carry fields the rest lack does the subset get one more flat collection that owns just those fields, assigned in addition to the wide one. Bao never creates a nested collection. Nested collections the user made are respected: any change to their nesting, and deleting a parent or a middle collection, needs a listed plan that names which members leave which list and which values stop showing.

**Counter-position paragraph for `docs/organizing-concept.md` P4:**

> **Counter-positions, tested.** *"Properties only"* (never a second collection; subset-only fields go on the parent): in 8 probe runs it built 0.5 new collections per task against 3.0 for "nest a true subset" and 3.5 for "nest eagerly", finished every task in the first turn, and answered all 8 read-back questions correctly. Its cost: the subset's field is a blank column on every other row, and on a move bao erased the stale value in 2 of 2 runs where nesting kept it hidden. *"Nest eagerly"*: genres became 3 sub-collections and years 2 empty ones, with no value on the books. *"Nest a true subset with fields of its own"* (our rule until 31 Dec): modelled well, but the wording did not hold (field-less categories were nested in 2 of 2 product runs and proposed in 2 of 2 fiction / non-fiction runs), bao stalled on the re-filing in 4 of 8 runs, and the family is fragile: through the API, un-nesting or removing an object from the child takes it out of the parent, and deleting a middle collection empties the top one, while the default client shows the family flat with no controls. Bao itself lost nothing in 8 runs of those actions and warned before deleting a parent in 2 of 2, but un-nested without a plan in 2 of 2.

## 8. Not done / in flight at 17:02

- cand-v2 nest-safety ×1 on rig j is running (`variant-flat-nestsafe-v2-j.jsonl`); not in this report.
- Second repeat of s01–s29 for flatA and nestB (`variant-flatA-j-r1.jsonl`, `variant-nestB-j-r1.jsonl`, pinned to the 15:29 scenario file) is queued after it, about 35 minutes. The s01–s29 table above is one repeat for both; s19/s20 are missing for flatA, and s17–s29 partly for nestB (its r0 ran the newer scenario file, rows with changed turns were dropped).
- To refresh the tables when they finish: `shared/x32 'cd ~/any/orgwork/variant-flat && python3 analyze.py main s04 s06 s18 s24; python3 analyze.py nest'`.
- The driver (`drive3.sh`, log `/tmp/orgeval/variant-flat-drive.log`) ends with a redeploy of the live candidate to rig j and the line `ALL-DONE`. Until then rig j has the variant of the running phase deployed.
- Journeys were not run on the variants.
- §6 is from code and tests, not from a running client.
