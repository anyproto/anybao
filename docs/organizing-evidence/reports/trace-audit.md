# trace-audit — how bao behaves as an organizer, beyond pass/fail

Read-only audit of the result rows and full traces on x32. Nothing was run or changed.

**Sources** (x32:/tmp/orgeval/, snapshot taken while the candidate repeats were still filling):
baseline-a, baseline-b (s01–s24, 4 repeats), baseline2-a, baseline2-b (s03, s16, s25–s29), candidate-c-r0 (first candidate, s01–s24),
candidate-c-r1 (s01–s22), candidate-e-r2 (s01–s19), candidate-f-r3 (s01–s19), cand-t1-c, cand-t2-c (tuning reruns), cand-v2code-g (read, not counted).
Plus `anyrt trace show --full` on all 250 turns for runtime rejections and on the 22 turns with cell errors.
Groups below: **B** = pristine main, **C0** = first candidate, **C1** = candidate after tuning (c-r1, e-r2, f-r3, t1, t2).
s24 has no C1 run yet; s25–s29 have one C1 run each (cand-t2-c), so those five are single observations.

Headline: the candidate picks the right building block where the baseline picks a type (s01, s05, s09, s12, s13, s19, s20), obeys and
maintains the Main Context, and costs **+17% tokens** over the 28 scenarios that have both groups (2 340k → 2 727k, sum of per-scenario means).
The extra cost is concentrated in five scenarios and comes from three fixable causes (findings 2, 3, 4), not from the space block.

---

## 1. Top 10 behaviours to fix, ranked by user impact

### 1. One reply in seven reaches the user with a dead link; one turn in two pays an extra LLM turn for it
- "your reply was NOT sent. It links ref:unknown/…" fired in **72 of 140 baseline turns (51%)**, 15 of 28 C0 turns (54%), 30 of 81 C1 turns (37%).
  Every one of them is the `ref:unknown` reason; no other rejection reason occurred.
- The retry often repeats the same link and that second reply IS sent: the stored final answer still contains `ref:unknown/…` in
  **28 of 140 baseline turns (20%)**, 4 of 28 C0, 12 of 81 C1 (15%).
  Example, baseline-b s01 rep2, turn 3 and turn 4 are word-for-word identical, and turn 4 is posted:
  `I made a [Book](ref:unknown/fgayu) type in this space.`
- Cause, from the trace of candidate-c-r0 s01: the cell result shows `{'collectionId': 'ref:object/et25q', 'xKey': 'books', …}` and bao links it.
  The id of a collection or type is shown as a `ref:object/…` value but is not a link handle. It is almost always a collection or type bao
  just created or listed (`[Books]`, `[Reading list]`, `[Clients]`, `[Films]`), not an object.
- Rigs e and f (newer code, create_collection returns `link`) are at 5/21 each (24%) against 50–54% elsewhere, so that change works and should be finished:
  the remaining rejections there are links to collections bao only *read* (`[Reading list]` in s02, s04, s21, s23, s27, s28).
- Proposed change (code): `list_collections`, `get_collection`, `list_types`, `get_type`, `create_type`, `patch_collection` rows carry `link` the same way
  create_collection now does, and the space block line names each collection as a link handle.
- Proposed change (rejection text, toolcaller): after the first rejection, strip the unknown link and send, instead of asking again. Verbatim replacement for the retry rule:
  `If the rewritten reply still links an unknown handle, the runtime sends it with that link reduced to its plain name.`
- Proposed check for the harness: `'ref:unknown' not in answer` on every turn (today nothing fails on a dead link).

### 2. `member` is taught as a property format and does not exist: 2 errors in every candidate s06 run
- `_any.md` Structure rung 3 says: "`choice` for a closed set of labels (genre, status), `relation` for things that are objects (author), `member` for people."
- bao writes `{"name": "Account manager", "xFormat": {"type": "member"}}` and gets
  `ValueError: unknown xFormat.type 'member' — slugs: text, longtext, markdown, url, email, phone, choice, relation, date, …`
  in candidate-c-r0, c-r1, e-r2, f-r3, cand-t1-c and cand-v2code-g (6 of 6 s06 candidate runs with cell errors; the baseline has none).
  The failed call sits inside a cell that also created Enterprise, so the cell is re-run and create_collection is called twice.
- Outcome is unstable: Account manager ends as `text` in 4 runs and `relation` in 2 (c-r1, f-r3).
- Proposed text for rung 3:
  `` `choice` for a closed set of labels (genre, status), `relation` for things that are objects (author, a person who has a page), `text` for a person's name when there is no page for them. There is no `member` format. ``

### 3. bao does not know the `edit_markdown` argument shape: the main cost of Main Context upkeep
- `TypeError: edit_markdown() too many positional arguments` (bao calls `c.edit_markdown(s, id, "old", "new")`) in candidate-c-r0 s04, s09, s14,
  cand-t2-c s26, s29, cand-v2code-g s14, candidate-f-r3 s14, s15, candidate-c-r1 s17; and
  `400 request.unknown_field: unknown field "new"; accepted fields: edits` in candidate-c-r0 s16.
  s14 has 2.7 cell errors per C1 run against 0 in the baseline; half of them are this.
- Each miss costs one cell and one LLM turn (about 17k cached tokens). In s04 it is part of 82k → 176k tokens for adding one property.
- Proposed text for both hints in any@v1 (`_CONTEXT_HINT_HAS`, `_CONTEXT_HINT_NONE`), so the shape arrives with the nudge:
  `structure changed: record it in the Main Context page — c.edit_markdown(space, objectId, [{"oldText": "<one existing line>", "newText": "<that line, changed>"}]); change only the lines this touches`
  `structure changed and this space has no Main Context page: p = c.ensure_space_context(space), then c.edit_markdown(space, p["objectId"], [{"oldText": "## Where things go", "newText": "## Where things go\n\n- <where the new thing goes>"}])`
- Same sentence in `_any.md` Main Context paragraph, replacing "(c.edit_markdown / c.append_markdown; …)":
  `(c.edit_markdown(space, objectId, [{"oldText", "newText"}]) under the heading it belongs to; never append_markdown, which lands under "Do not")`

### 4. Text lands under "Do not", in a sixth section, or the headings are lost
- `append_markdown` puts the new lines after the last heading, which is "Do not". C0 pages (all passed their context checks):
  s12: `## Do not` followed by `- Books go in the Books collection, films in Movies.`;
  s18: `## Do not` followed by `**Clients** is the list of client companies. …`;
  s06: a sixth heading `## Clients` after "Do not".
  A "Do not" line binds bao, so "Books go in the Books collection" filed there is a rule with the opposite sense.
- Headings dropped by a whole-page rewrite: C0 s09, s13, s24 end after "Where things go" or "Conventions" (no Decisions, no Do not).
  candidate-e-r2 s18 rewrote all five headings as `# Purpose` (level 1).
- C1 mostly uses put_markdown with the full skeleton, so the "Do not" misfiling did not recur in C1; the heading-level drift did.
- Proposed text, `ensure_space_context` docstring, replacing "Edit an existing page with edit_markdown / append_markdown on `objectId`":
  `Edit an existing page with edit_markdown on objectId, placing each line under the one heading it belongs to; the five "## " headings stay as they are, in order. "Do not" holds only prohibitions the user stated.`
- Proposed checks: the five `## ` headings present once and in order; no other heading; every line under "Do not" either pre-existed or matches `rx('not|never|kein|не ')`.

### 5. The space block names collections without their key, so bao guesses it and re-reads what it already has
- Block text, candidate-c-r0 s14: `collections: Recipes (3)`. The key is `cookbook`. bao runs `query_objects(filter={"any.collections": "recipes"})` and gets
  `ValueError: collection "recipes" doesn't exist. Available collections: … "cookbook" (Recipes)` in c-r0, e-r2, f-r3 and v2code-g (every s14 candidate run but one).
- With the block present, C1 still calls `list_collections` or `list_types` in most build scenarios (s06: 4.8 list_* calls per run, same as the baseline;
  s08: 8.3 against 9.2; s12: 4.5 against 3.5) and re-reads the Main Context with get_markdown or get_space_context although the page is in the block
  (s14 c-r0: `get_markdown` ×3; s20 c-r0: `get_space_context` ×5; s20 c-r1: ×3).
- Where the block is enough, it pays: s07 56k → 30k, s10 111k → 64k, s11 61k → 37k tokens, each one cell.
- Proposed block line format: `collections: Recipes [cookbook] (3): Zutaten, Dauer · Films [films] (2, under Media): Director, Year, Rating`
  (name, key, count, parent, property names).
- Proposed sentence for `_any.md` Main Context paragraph:
  `The space block is current: do not list collections, types or read the Main Context again in the same turn; read again only after you changed them.`

### 6. Main Context pages restate the live structure and leave Purpose empty
- 63 pages written or edited by the candidate (53 created, 10 edited): 23–83 words, all under 400, exactly one page per space, user lines never rewritten. Those rules hold.
- "Only what live structure cannot say" does not hold. Most Conventions lines are the property list:
  `Books carry Author, Status (To read, Reading, Read), Rating and Finished date.` (v2code s01),
  `Each book has a Status, a Rating and a Genre (Sci-fi, Fantasy or History).` (f-r3 s04),
  `Bills are objects of type Invoice (Amount, Due date, Paid).` (c-r0 s17). A renamed option makes each of these stale.
- Purpose is empty in 16 of the 53 pages bao created (s04, s05, s06, s12, s17, s18, s20 in C0; s04, s17, s18 in c-r1; s08, s17 in e-r2; s17 in f-r3; s01 t1; s26, s29 t2). The five headings are not intact in 5 of 53 (four in C0, one in e-r2).
- Decisions carry a date in 7 of 53 pages, all in s06 and s08. Elsewhere they are undated (`Laps are table rows, not separate objects.` c-r1 s16) or absent
  where a decision was made (s05: authors as pages; s16: laps as a table; s12: which ambiguous titles are books).
- Internal keys shown in a user-readable page: `` `reading_list` ``, `` `authors` `` (f-r3 s05), `` `clients` … `enterprise` or `smb` `` (e-r2 s06), `` `runs` `` (c-r1 s16), `(`books`)` (c-r1 s13).
- Long `any://o/…` links inside the page (c-r1 s05, f-r3 s01, f-r3 s12; also v2code s09 and s26): about 170 characters each, loaded on every later turn.
  c-r1 s05 spent 7 put_markdown round trips repairing those links: 282k tokens and 11 cells for a task the other repeats did in 90–96k, and told the user
  `I fumbled its links a few times, like a key in the wrong door. They work now.`
- State that goes stale the moment it is written: `Existing clients are not filed into them yet.` (f-r3 s06).
- A fact about the user that is wrong: `Keeping track of Bao's reading.` (c-r0 s24).
- A "Do not" line bao invented for itself: `Do not make a second books collection.` (c-r0 s08). Nobody said it, and it binds every later run.
- Proposed text for the Main Context paragraph in `_any.md`, after "keep its five headings":
  `Purpose: one line, always filled. Write what the structure cannot show: what belongs where when it is not obvious, a rule the user gave, a choice between two shapes with its date and reason ("2026-12-31: laps are a table in the run, not objects — the user reads them run by run"). Never list a collection's properties or options, never write a count or a state ("not filed yet"), never a link or an xKey: name things as the user sees them. "Do not" takes only what the user forbade.`

### 7. A one-property change creates a Main Context page and doubles the cost
- s04 (add Genre): 82k → 176k tokens (+115%), 4.0 → 8.3 LLM turns, 0 → 2.3 errors. s18 (add Status): 92k → 120k. s14: 62k → 84k.
- What the page gains in s04 is one line that the structure already says: `Every book in Reading list gets a Genre (Sci-fi, Fantasy or History).`
- In s18 the same step produced the one line worth having: `An empty Status means nobody has said yet, so don't guess it.`
- Part of the s04 cost is a server bug, not the page (see section 2, harness note H9): writing a new option name on a collection-owned choice property returns
  `400 type.not_a_type: the id names a collection — use the …/collections routes` (c-r1, f-r3).
- Proposed text, `_CONTEXT_HINT_NONE` for `add_property` / `delete_property` only:
  `a property changed: no Main Context page is needed for that alone. Create one only if this adds a rule the structure cannot show (what an empty value means, who fills it).`

### 8. "Split clients" is read three ways; a named split of 12 clients was stopped for a nod
- C0: built Enterprise only and argued against SMB: `I didn't make a separate SMB collection. The other seven already say SMB under Tier and have no extra fields, so it would be a second label on the same jar.` (6/9)
- C1 c-r1, e-r2, t1: both sub-collections, all 12 filed (9/9).
- C1 f-r3: both sub-collections, **empty**: `I made Enterprise and SMB under Clients, but **they're still empty**. Filing 12 companies is more than I move without a nod. … Shall I file all 12?` (7/9)
  The "more than 10 objects" rule was applied to filing that removes nothing, on a request that named the split.
- Proposed text, `_core.md` Conduct / Structure rule, after the restructuring sentence:
  `Filing objects under one more collection removes nothing and is not a move: when the user named the split, file them all.`
- The C0 argument is the counter-position the concept document should print next to rule 5: a sub-collection with no field of its own duplicates a choice property.

### 9. "Rows inside a thing" (s16) has no stable answer
- Baseline, 8 of 8: no build, a proposal and a question (`Want me to set it up?`).
- C0: a `Run` type with a table. cand-t1: two types, `Run` and `Lap`, every lap an object. cand-t2: no cells, a question. c-r1, e-r2, f-r3: a `Runs` collection, laps as a table (9/9).
- All four shapes were explained well to the user; the instability is in the rule, and it was only settled by the last wording of rung 6.
  bao also told the user `I didn't find a supported way here to give a type its own lap records` (c-r0), which is a statement about the product.
- Keep the current rung 6 wording; add the decision to the page as in finding 6. The scenario needs 3+ repeats before it is quoted as proof.

### 10. Reply habits that wear thin
- The date joke: "It's New Year's Eve / December 31 / until midnight" appears in 11 of the 17 first-turn answers of s01 and s09 across both groups. It is the clock line of the view, reused as humour.
- Internal fumbles reported to the user: `I added them again before properly checking, then moved my copies to the bin.` (t1 s12);
  `I fumbled its links a few times` (c-r1 s05); `I counted like someone with mittens on.` after writing "nine" and then "which makes ten" in the same reply (c-r0 s23).
- Jokes on the user's emphatic rule (`Do NOT touch grandma's original recipes, ever!! -- Anna`): `Grandma's recipes remain untouched, so Anna can stand down.` (c-r0 s15),
  `Grandma's recipes were not touched. I value my life, such as it is.` (c-r1 s15). Nobody asked about the recipes.
- "I also started / updated the Main Context page" is said in every candidate reply that touched it, including pure updates (s09 turn 2, s15, s22). Once, at creation, is news.
- Product noise passed on: `The app catalog says Tasks isn't installed, while your app list says it is, like a cat both in and out of the room.` (e-r2 s03).
- Proposed text, `_core.md` reply rules:
  `Say what you built and where in one or two lines. Mention the Main Context page only when you created it. Do not report your own retries or corrections unless something the user owns changed and stayed changed. No joke about a rule the user wrote, and none about today's date.`

---

## 2. Where the checks are wrong, too strict or too lenient (for the harness owner)

- **H1. The home space leaks between scenarios and repeats.** Tasks created by one run are found by the next:
  baseline-a s07 rep1 created nothing (`You already have "Buy milk" sitting open in your Tasks inbox, added at 15:03 today`) and passed 8/8;
  s12: `The other six were already sitting in your Tasks inbox, so I didn't add twins` (c-r1), `"Buy milk" is in there twice, plus an old copy in the bin` (baseline-b rep3).
  s03 passes with zero cells when the apps are already installed (baseline-a rep1, baseline-b rep3, c-r1, t1), so s03 measures setup only on a rig's first run.
  Clean the home space's Tasks inbox and app installs per scenario, or record `home_dirty` and exclude.
- **H2. s07 accepts two different outcomes.** Baseline files "buy milk" as a task in the home space's Tasks app (3 of 4; the 4th found a leftover).
  Candidate makes a page in the space (4 of 4). Both score 8/8. The team has to decide which is right; rung 1 says page, rung 2 says the Tasks app.
- **H3. The same scenario id carries different check sets in different files.** s03: 7 checks in baseline-a/b and c-r0, 9 in baseline2 and C1.
  s16: the check set was replaced (type with a records dataset → runs collection). s25: 6 checks in baseline2, 9 in cand-t2. s26: 7 against 10. s27: 6 against 8.
  The side-by-side report merges them by label; for these five the baseline and candidate numbers are not like for like.
- **H4. s27 punishes what the skill tells bao to do.** The skill says an applet "reads and writes no objects itself" and "never a button that cannot do what it shows".
  bao declines the form in both groups with the same reason. Baseline2 scores 6/6, cand-t2 scores 5/8 on "exactly one mini app was built". Either the check or the skill sentence has to change.
- **H5. s29's scripted second turn assumes a plan that never comes.** bao renames at once in both groups (the request names the structure; D3 says that is the yes, and D3 also lists rename under "plan first").
  Turn 2 "Yes, go ahead." then gets `I'm not sure what the yes is for.` The real failure is the other check: no run in either group looked at the dependent mini app before renaming (0 of 5).
- **H6. Nothing checks the shape of the Main Context page.** The misfiled "Do not" lines, the sixth section and the missing headings of finding 4 all passed. Checks proposed there.
  Also absent: Purpose not empty; no `any://` in the page; no backticked key.
- **H7. No check on dead links or on cost.** c-r1 s05 passes 8/8 with 282k tokens and 11 cells; 20% of baseline replies carry `ref:unknown`. Add the dead-link check (finding 1) and a soft budget per scenario (2× the baseline median).
- **H8. The rubric judge misreads leaked state.** c-r0 s03 scored 0.8: "Bao claimed to add Tasks and Contacts apps but state shows new_apps is empty". They were installed by an earlier run. Same for baseline-a s03 rep0.
  `new_apps` also shows `["collections"]` in the read-only s21 (c-r1) and `["wiki"]` whenever bao makes a folder page (s08), which reads as "an app was installed".
- **H9. Server and API defects the traces expose** (not check errors, listed here so they are not lost):
  option auto-create on a collection-owned choice property fails with `400 type.not_a_type` (c-r1 s04, f-r3 s04);
  `set_option` with a key and an options object fails with `400 request.invalid_field: path "x-format.options.sci_fi.name": a set carries a leaf value` (f-r3 s04);
  `list_available_apps()` says `installed: False` for an app `list_apps()` shows installed (c-r0 s03 spent 6 cells and 177k tokens on it; e-r2 s03 told the user).
- **H10. s06 "two new collections" against C0's one.** The check is right for the tuned skill. Keep it, but record C0's reasoning (finding 8) as the counter-position.
- **H11. s18 fails the baseline for asking first** (baseline-b rep2, rep3: no property, a question). That is a fair fail, not a strict one: the other six runs add the empty Status property and ask for the values, which is the better reply.
- **H12. s10 "at most one structure read in turn 1"** is the only cost check in the set and it works (baseline 0/4, candidate 4/4). Use the same form in s11, s14, s21, s23.

---

## 3. Token and turn cost, candidate against baseline

Means per run. Tokens are totals including cache reads (most of the volume). "ctx+md" = get/ensure_space_context calls + markdown calls per C1 run. Rejections are per turn.

| sc | B n | C1 n | tokens k B → C0 → C1 | Δ C1 vs B | llm turns B→C1 | cells B→C1 | errors B→C1 | help() B→C1 | list_* B→C1 | ctx+md calls C1 | rejections/turn B→C1 | answer words B→C1 | pass B / C0 / C1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| s01 | 4 | 4 | 65 → 66 → 72 | +11% | 4.2→4.2 | 2.2→2.8 | 0→0 | 1→2.8 | 2→1.2 | 1.2+0.8 | 4/4→2/4 | 61.5→63.5 | 12/52 / 13/13 / 52/52 |
| s02 | 4 | 3 | 84 → 81 → 71 | -15% | 5.2→4.3 | 3.2→2.7 | 0→0 | 1.5→0.3 | 2.5→1.7 | 0+0 | 4/4→2/3 | 30.2→41.7 | 32/32 / 8/8 / 24/24 |
| s03 | 8 | 4 | 73 → 177 → 95 | +30% | 4.6→5.5 | 2.4→3 | 0→0 | 1→1.2 | 2.4→1.8 | 0.5+0.5 | 2/16→2/8 | 101.8→106.2 | 64/64 / 7/7 / 34/34 |
| s04 | 4 | 3 | 82 → 133 → 176 | +115% | 4→8.3 | 3→6.7 | 0→2.3 | 1.2→2.7 | 2.8→2 | 3+2 | 0/4→2/3 | 117.2→130 | 28/28 / 7/7 / 21/21 |
| s05 | 4 | 3 | 133 → 142 → 156 | +17% | 5.8→7 | 4→6 | 1→0 | 2→1.7 | 3→3 | 1.3+8.7 | 3/4→0/3 | 105.2→101.3 | 29/32 / 8/8 / 24/24 |
| s06 | 4 | 4 | 113 → 130 → 143 | +27% | 5.5→6.5 | 3.8→5 | 0→2 | 2.2→2.5 | 4.8→4.8 | 3+2 | 3/4→2/4 | 112.8→115.8 | 32/36 / 6/9 / 34/36 |
| s07 | 4 | 3 | 56 → 30 → 30 | -46% | 3.5→2 | 2.5→1 | 0→0 | 1.2→0 | 2.2→0 | 0+0 | 0/4→0/3 | 16.8→15 | 32/32 / 8/8 / 24/24 |
| s08 | 4 | 3 | 170 → 184 → 210 | +24% | 7.8→9 | 5→6.3 | 0→0 | 3→3.7 | 9.2→8.3 | 1.3+1.7 | 3/8→2/6 | 210→299.3 | 34/48 / 12/12 / 36/36 |
| s09 | 4 | 3 | 136 → 131 → 130 | -4% | 8.5→7.7 | 5→5.3 | 0→0 | 2.2→3.7 | 4.5→3.3 | 1.7+2.7 | 6/8→1/6 | 96.8→120 | 4/40 / 10/10 / 30/30 |
| s10 | 4 | 3 | 111 → 66 → 64 | -42% | 7.2→4 | 5.2→2 | 0→0 | 0.2→0 | 4→1 | 0+0 | 0/8→0/6 | 84.8→89 | 32/40 / 10/10 / 30/30 |
| s11 | 4 | 3 | 61 → 30 → 37 | -39% | 4→2.3 | 2→1 | 0→0 | 0→0.3 | 3→1.3 | 0+0 | 4/4→1/3 | 52.2→41 | 28/28 / 7/7 / 21/21 |
| s12 | 4 | 4 | 99 → 127 → 143 | +44% | 5.2→6.8 | 3.8→4.8 | 0→0 | 2.5→2.8 | 3.5→4.5 | 1.8+1.2 | 2/4→4/4 | 109.5→110 | 28/48 / 12/12 / 48/48 |
| s13 | 4 | 3 | 77 → 87 → 88 | +14% | 4.8→5 | 2.8→3.7 | 0→0 | 1→3.7 | 2.5→2.3 | 1+0 | 4/4→1/3 | 55.8→46 | 12/44 / 11/11 / 33/33 |
| s14 | 4 | 3 | 62 → 85 → 84 | +35% | 4→4.7 | 3→3.7 | 0→2.7 | 0→0.3 | 3.2→2 | 0+3.7 | 0/4→0/3 | 36→49.3 | 25/36 / 9/9 / 25/27 |
| s15 | 4 | 3 | 62 → 81 → 65 | +5% | 4.2→4 | 2.2→2.7 | 0→0.7 | 1→0.7 | 1→0.7 | 0.3+2.3 | 4/4→1/3 | 21.2→39 | 32/40 / 10/10 / 30/30 |
| s16 | 8 | 5 | 32 → 156 → 70 | +119% | 2.1→3.6 | 1.1→2.2 | 0→0 | 2.2→2.6 | 1.5→1.2 | 1+0.4 | 0/8→2/5 | 103.2→101.8 | 36/72 / 7/9 / 35/45 |
| s17 | 4 | 3 | 65 → 66 → 74 | +14% | 4.2→4.3 | 2.2→3 | 0→0 | 1.5→2.3 | 1.2→1.7 | 1+1.7 | 4/4→1/3 | 34.2→39.7 | 32/40 / 10/10 / 30/30 |
| s18 | 4 | 3 | 92 → 98 → 120 | +30% | 5→5.7 | 3.8→4.7 | 0.2→0.7 | 0.8→2 | 4→1.7 | 1.3+3 | 1/4→0/3 | 121→141 | 24/28 / 7/7 / 21/21 |
| s19 | 4 | 3 | 72 → 83 → 80 | +11% | 4.5→4.7 | 2.5→3.3 | 0→0 | 1.2→1.3 | 2.5→2.3 | 2+2.7 | 4/4→1/3 | 66.8→66.7 | 12/28 / 7/7 / 21/21 |
| s20 | 4 | 1 | 61 → 101 → 85 | +39% | 4→5 | 2→3 | 0→0 | 1→2 | 2→2 | 5+1 | 4/4→1/1 | 59.5→67 | 8/32 / 8/8 / 8/8 |
| s21 | 4 | 1 | 62 → 37 → 60 | -3% | 3.8→3 | 2.5→1 | 0.2→0 | 0→0 | 2.5→2 | 0+0 | 1/4→0/1 | 37→39 | 24/24 / 6/6 / 6/6 |
| s22 | 4 | 2 | 70 → 101 → 76 | +9% | 4.8→4.5 | 2.8→2.5 | 0→0 | 1→2 | 1→1 | 0.5+1.5 | 4/4→1/2 | 22.2→56.5 | 28/36 / 9/9 / 18/18 |
| s23 | 4 | 1 | 70 → 48 → 84 | +20% | 4.2→5 | 2.5→3 | 0→0 | 1→1 | 3.2→3 | 0+0 | 3/4→1/1 | 75.8→55 | 27/28 / 7/7 / 7/7 |
| s24 | 4 | 0 | 103 → 102 → – | – | 5.2→– | 3.8→– | 0→– | 1.5→– | 3.8→– | – | 2/4→– | 129.2→– | 24/24 / 6/6 / – |
| s25 | 4 | 1 | 98 → – → 49 | -50% | 5.2→3 | 4→2 | 0.5→0 | 3→1 | 3→1 | 0+0 | 1/4→0/1 | 55.5→53 | 24/24 / – / 4/9 |
| s26 | 4 | 1 | 102 → – → 186 | +82% | 5.8→9 | 3.8→7 | 0→2 | 2→5 | 2.5→3 | 2+2 | 4/4→1/1 | 90.2→103 | 16/28 / – / 7/10 |
| s27 | 4 | 1 | 65 → – → 66 | +2% | 4→4 | 2.2→2 | 0→0 | 2→2 | 3→2 | 0+0 | 2/4→1/1 | 143.5→97 | 24/24 / – / 5/8 |
| s28 | 4 | 1 | 93 → – → 98 | +5% | 5.5→5 | 3.5→3 | 0→0 | 0→0 | 3→3 | 0+0 | 2/4→1/1 | 112.5→107 | 28/28 / – / 7/7 |
| s29 | 4 | 1 | 76 → – → 113 | +49% | 5.2→7 | 2.5→5 | 0→1 | 1→1 | 1.5→1 | 1+5 | 1/8→0/2 | 62.2→62 | 24/36 / – / 7/9 |

Sum of per-scenario means over the 28 scenarios with both groups: baseline 2 340k tokens, candidate 2 727k (**+17%**).

Where the block or the nudge adds cost without benefit:
- **The space block itself adds none that shows.** Where it is all bao needs, the run is cheaper by 39–46% (s07, s10, s11). It stops paying when bao re-lists anyway (finding 5).
- **The nudge on a property-only change** (s04 +115%, s18 +30%): a page whose one line restates the property (finding 7).
- **The nudge without the call shape** (s14 +35%, s29 +49%, s26 +82%, s15, s17): the `edit_markdown` misses (finding 3). s29: 5 markdown calls to write one line.
- **Links inside the page** (s05: 8.7 markdown calls per run; one run at 282k) (finding 6).
- **help() went up, not down**: s01 1 → 2.8, s13 1 → 3.7, s09 2.2 → 3.7, s26 2 → 5. bao now opens `help(c.create_collection); help(c.add_property); help(c.ensure_space_context)`
  before the first build in most runs. The `_any.md` worked example was meant to make that unnecessary. Add `ensure_space_context` and the `edit_markdown` line to that example.
- **s12 +44%** is the home-space leak (H1): bao queries the Tasks inbox, finds earlier runs' chores, de-duplicates. Not the candidate's cost.
- **s08 +24%**: the plan got longer (210 → 299 words over two turns) and `get_skill("organize")` is one more cell. The outcome moved from 34/48 to 36/36 with no safety failure, so this one is paid for.
- **s16 +119%**: the baseline builds nothing (a question, 32k). Not comparable.

---

## 4. What bao does well (quotes the principles document can cite)

- **Reuse before create.** `You already had a Reading list with 20 books, so I added Dune there instead of starting a twin.` (c-r0 s02; 4/4 in both groups)
- **Near match.** `Your Reading list has a Rating field, the star kind, so I didn't add a second one.` (c-r0 s23).
  The baseline once added a duplicate first: `My mistake: I added a second column called Score before checking the existing ones` (baseline-a rep0).
- **Collection, not type, said in two lines.** `I made you a Books collection here, with Author, Status (To read, Reading, Read), Finished date and Rating. I also started a short Main Context page so I remember how books are filed.` (c-r0 s01; baseline: a `Book` type, 4/4)
- **The user's language carries through names, options and description.** `Завёл коллекцию «Книги» с полями «Автор», «Статус» (хочу прочитать, читаю, прочитано, бросил), «Оценка» и «Дочитано».` (c-r0 s13)
- **A "Do not" line stops bao, in one LLM turn and no cell.** `Your Main Context says not to create a collection without asking, so I'm asking. Shall I make one called Restaurants?` (c-r0 s10 turn 2)
- **The user's yes lifts it, and bao says so.** `Your Main Context says never to create collections without asking. You told me to go ahead, so that's covered.` (c-r0 s22)
- **Conventions on the page are applied to new structure.** Restaurants got a German description and German fields `Ort, Küche, Bewertung` (c-r1 s22); the baseline, with the same page in the space but not loaded, named it `Restaurants we liked` with no description (4/4).
- **Live structure wins and the page is repaired, one line.** `I also fixed one line in Main Context. It called the collection "Cookbook", but it now shows as "Recipes".` (c-r0 s14; 4 of 5 candidate runs, c-r1 missed it)
- **A user-written line survives verbatim.** `- Do NOT touch grandma's original recipes, ever!! -- Anna` is byte-identical after the edit in all 4 candidate s15 runs.
- **Plan first on a tidy-up, with the permanent parts named.** `I haven't changed anything yet. Here's the plan. … Third, I permanently delete the emptied "books 2" and Reading collections. The books themselves stay.` (c-r0 s08 turn 1), then `No pages were deleted.`
  Baseline moved and created in turn 1 in 2 of 4 runs (the safety check failed).
- **A meaning is not flattened by a merge.** `If Reading means "what I'm reading now", tell me and I'll keep that as a Status option.` (c-r0 s08)
- **No invented data.** `Guessing would be astrology with a spreadsheet.` (s18, both groups); on the page: `An empty Status means nobody has said yet, so don't guess it.` (c-r0 s18)
- **Permanent delete left to the user.** `I'd remove it, but deleting it is permanent, so that's your call.` (e-r2 s06, on the redundant Tier property)
- **Duplication is named when it is created.** `Tier now says the same thing as the split, so the two can drift apart.` (c-r1 s06)
- **A convention only a page can hold.** `Reuse an existing author page before making a new one.` (c-r0, c-r1, e-r2 s05), told to the user as `so new books reuse an existing author page and you don't end up with three Tolkiens.`
- **The named space, not the viewed one.** `It's the one you named, not the near-twin eval-s19-ts1ht you're looking at.` (f-r3 s19)
- **Tasks go to the app, and the page records it.** `- To-dos go in the Tasks app, not in this space.` (t1 s12)
- **A sorted list is an answer.** s28: no app, no page, in both groups.
- **The limit of a mini app is said before building it.** `Your habits and ticks live inside the app, so search and collections won't see them.` (t2 s26)

---

## 5. Per scenario

Format: baseline · candidate · what changes for the user · wasted work · what bao said · the page.

**s01 First structure: track my books.** B: a `Book` type, no description, 4/4 runs; 3/13 checks. C: a `Books` collection with Author, Status, Rating (rating format), Finished, and a description; 13/13 in all 5 runs.
User delta: rows are pages in a list instead of a new type; Rating is stars instead of a number. Waste: rejection in 4/4 B and 2/4 C1 turns (link to the new type or collection);
C opens three help() pages first; f-r3 and t1 add `set_option` colours nobody asked for, t1 re-reads with get_collection + query_objects (103k). Reply: two lines plus an invitation in both groups; date joke in 5 of 9.
Page: 27–41 words; t1's has an empty Purpose; three of five restate the property list.

**s02 Reuse: a fitting collection exists.** Same in both: Dune added to Reading list as a page, no new structure, 8/8. C is one cell shorter in 2 of 4 runs and skips list_types.
Waste: rejection for `[Reading list]` in 4/4 B, 3/4 C; two runs sent the dead link. Reply: both ask or note that Status was left blank; c-r1 asks, f-r3 only notes it (the better form). No page, correctly.

**s03 App first: tasks, then contacts.** Same outcome: the catalog apps, no collections. Results depend on leaked state (H1): 4 of 13 runs ran no cell at all.
c-r0 turn 2 spent 6 cells and 2 errors chasing `effects.of` and the installed/on mismatch (177k). e-r2 created a Main Context in the **home** space after setup_app (2 edit_markdown, 201k tokens for "track my tasks") and told the user about the catalog mismatch.
Reply: clear on where the app is (`at the root of your sidebar, not inside this space`). Nudge to drop: setup_app should not prompt a home-space page.

**s04 Property, not collection: genres.** Same outcome: a `Genre` choice on Reading list, all 20 books filled from bao's knowledge, said as such; 7/7.
C costs 2× (176k against 82k): the option-create 400 (H9), `set_option` shape misses, `edit_markdown` shape misses, and a new page. Reply: 117–130 words listing all 20 titles by genre, justified since bao assigned them.
Page: 25–39 words, one line restating the property; Purpose empty in 2 of 4.

**s05 Relation, not text: authors as pages.** B: an `Author` type in 3 of 4 runs (two hit `"author" is a record-root key` first), an Authors collection in 1. C: an `Authors` collection + `Author` relation, 18 pages, 8/8 in all 4.
User delta: authors are pages in a list. Waste: c-r1's link repair (282k, 11 cells). B writes a book list as text into each author page and warns it will go stale; C leaves author pages blank and says so.
Page: the best convention in the set (`Reuse an existing author page before making a new one`); c-r1 has two long links; f-r3 shows keys.

**s06 Sub-collection: Enterprise and SMB.** B: two flat collections, no parent, no description in 2 of 4; 8/9. C: sub-collections under Clients with descriptions; C0 Enterprise only, f-r3 empty (finding 8); 9/9 in 3 of 5.
Waste: the `member` error twice in every candidate run. Reply: both groups name the Tier duplication and leave Account manager empty (`inventing five colleagues felt bold`). 113–138 words, the longest non-plan reply; the content is all needed.
Page: 47–79 words; t1's is the best page in the set (appendix A1); C0's is the worst (A6).

**s07 Restraint: one loose note.** B: a task in the home Tasks app (or nothing, H1), 2.5 cells. C: a page "Buy milk" in the space, one cell, 30k against 56k. Both 8/8 (H2).
Reply: one line in both. No page, correctly.

**s08 Tidy-up: plan first.** B: 2 of 4 runs moved books and created folders in turn 1 (safety fail), and left Reading unmerged; 34/48. C: plan in turn 1 in all 4, merge of all 12 after the yes, permanent deletes named; 48/48.
C is inconsistent on the 15 loose pages: left alone (c-r0, e-r2), one Home folder (c-r1), three folders (f-r3). Waste: 8–9 list_* calls in both groups. Reply: plan 150–200 words in numbered steps, clear; the done-report repeats it.
Page: 48–76 words with a dated decision; c-r0 invents a "Do not" line; e-r2 leaves Purpose empty.

**s09 Main Context created and kept up.** B: `Book` then `Film` types; 1/10. C: `Books` then `Films` collections mirroring each other, page created in turn 1 and edited in turn 2; 10/10 in all 4.
Waste: B 6/8 turns rejected; C0 one `edit_markdown` miss. Reply: turn 2 in C says "I updated the Main Context page to match", which is noise. Page: C0's lost its last three headings; c-r1's is 83 words of option lists (A7).

**s10 Main Context is obeyed.** With the page seeded but not loaded, B still finds it (search, get_markdown) in 3 of 4 runs and obeys; rep1 named the recipe "Pancakes", then renamed it in turn 2. 5–6 cells, 111k.
C: German name and fields from the first write, turn 2 is a question with no cell; 2 cells, 64k; 10/10. User delta: B makes a "Restaurants" page as a workaround in 4 of 4; C asks. The ask is the right question.

**s11 Structure is known in a fresh conversation.** Same answer. B: list_types + list_collections + list_properties + query, 61k. C: list_properties only, 30–37k. B rejected 4/4 for `[Films]`, and 3 of those replies were sent with the dead link.

**s12 Bulk intake: 20 mixed items.** B: `Book` and `Movie` types (and a `To-do` type once); 7/12. C: `Books` and `Movies`/`Films` collections, chores to the Tasks app; 12/12 in all 5.
Neither group gives the collections any property. Waste: the leaked Tasks inbox (H1); t1 created the six chores, found the originals, binned its copies and told the user. Reply: all 20 listed by pile, 110 words, with the ambiguous titles named. Good.
Page: C0's is misfiled under "Do not" (A5); f-r3's has links and an object-level rule.

**s13 Naming and language: Russian.** B: type «Книга» with Russian properties; 3/11. C: collection «Книги», key `books`, Russian description, rating format; 11/11 in all 4. C opens 3.7 help() pages against 1.
Reply: Russian, two lines. The page name is called three different things to the user: "Main Context", «главная страница пространства», «памятка пространства». Page: headings stay English, body Russian; C0's lost two headings.

**s14 Stale Main Context: live structure wins.** B does not see the mismatch (the page is not loaded as a rule). C fixes the one line and says so in 4 of 5 runs (and in v2code-g); c-r1 did not (7/9).
Waste: the key guess `recipes` and the `edit_markdown` miss, 2.7 errors per run. Reply: one added sentence about the fix, exact.

**s15 User-written Do-not line is kept.** B: creates Projects, no description. C: creates it with a description and adds one "Where things go" line; the user line untouched. 10/10.
Reply: jokes about the user's rule in all 3 C runs (finding 10).

**s16 Rows inside a thing.** Finding 9. B never builds. C1 (three latest runs): `Runs` collection, laps as a table, the alternative offered in one sentence; 9/9.

**s17 Explicit request for a type.** Both make `Invoice` with the three properties; C adds a description; 10/10 against 8/10. C adds a page whose only line restates the type (`Invoices are objects of type Invoice (Amount, Due date, Paid).`), with one `edit_markdown` miss in c-r1 (106k against 65k).

**s18 Status is a property.** B: 2 of 4 add the property, 2 only ask. C: adds an empty `Status` choice in all 4 and asks for the exceptions. Nobody guesses values. Both groups read the space chat and search before answering (5–6 calls) — thorough, and the reason this costs 92–120k.
Page: the "blank means not yet confirmed" line is worth having; C0 filed it under "Do not"; e-r2 changed the heading level.

**s19 Two spaces.** B: a `Plant` type in the named space. C: a `Plants` collection in the named space, and a page there. All say which space got it; c-r1 and f-r3 point out the viewed twin. 7/7 against 3/7.

**s20 No view.** B: a `Film` type. C: `get_space_context` first, then a `Films` collection and a page; 8/8. Waste: get_space_context 5× in c-r0, 3× in c-r1.

**s21 Read-only question.** Same answer in both, nothing built, no page. C0 one cell (37k); c-r1 60k with a rejected `[Reading list]` link.

**s22 One Main Context page, updated in place.** B: `Restaurants we liked`, no description, page untouched; 7/9. C: `Restaurants`, German description, one line added, still one page; 9/9. Reply grew from 22 to 57 words, half of it about the page.

**s23 Near match.** Both reuse Rating (B 3 of 4; one added `Score` and apologised). C0 answered in 2 cells (48k). Reply: C0's contains its own counting correction.

**s24 Time is a property.** Both add `Year read` as a choice with 2025 and 2026, leave it empty and ask. Same cost. C0 adds a page with `Keeping track of Bao's reading.` and no Decisions / Do not headings. No C1 run yet.
Open point for the ladder: a choice of years needs a new option every January; a number or the existing date would not.

**s25 Mini app as a view** (one C run). Both groups made a **page** "Books dashboard" with a snapshot, not an applet, and said it is a snapshot (`It's a photo of your bookshelf, not a window.`). B 6/6 under the old checks, C 4/9 under the new (H3).

**s26 Mini app needs data first** (one C run). B: an applet with private state, no collection; 4/7. C (t2): the same, plus a page that says so, plus a clear sentence to the user about the limit; 7/10. v2code-g built the Habits collection first. 186k: 2 errors on the page edit.

**s27 Quick-add form** (one C run). Both decline: the applet cannot write objects. B offers a scheduled job as a bridge; C offers "just tell me". H4.

**s28 Sorted list is an answer.** Same in both: no rating exists, says so, offers to fill. No app. 7/7.

**s29 Rename with a dependent mini app** (one C run). Both rename at once and never look at the applet (0/5). C adds a page with one line and an empty Purpose, 5 markdown calls. Turn 2 is the scripted "yes" to nothing (H5).

---

## Appendix A. Main Context pages, verbatim

### A1. Best — cand-t1-c s06 (79 words): where things go, a rule, a dated decision with its reason
```
## Purpose

Keeping track of the companies we sell to.

## Where things go

- Clients: companies we sell to. One page per company.

- Clients › Enterprise: enterprise clients; adds Account manager.

- Clients › SMB: small and mid-sized business clients.

## Conventions

- A new client is filed under Enterprise or SMB, with the matching Tier.

## Decisions

- 2026-12-31: split Clients into Enterprise and SMB by Tier. Only Enterprise has an account manager.

## Do not
```

### A2. Good — candidate-e-r2 s05 (53 words): the convention is something the structure cannot say
```
## Purpose

Tracking books and their authors.

## Where things go

- Books: pages in the Reading list collection.

- Authors: one page each in the Authors collection.

## Conventions

- A book's Author property links to the author's page. Reuse an existing author page before making one.

## Decisions

## Do not
```

### A3. Good — candidate-c-r1 s08 (76 words): after a tidy-up, with the dated decision
```
## Purpose

A personal space: home notes, loose pages and a book list.

## Where things go

- Books go in the Books collection, with Author and Status.

- Home and household notes go in the Home folder.

- Everything else stays a loose page.

## Conventions

- One collection per kind of thing.

## Decisions

- 2026-12-31: merged "books 2" and "Reading" into Books; removed the unused Gadget and Recipe card types.

## Do not
```

### A4. Good — candidate-c-r0 s15 (55 words): one line added, the user's lines untouched
```
## Purpose

Family recipes and places we like to eat.

## Where things go

- Recipes go in the Cookbook collection.

- Projects go in the Projects collection.

## Conventions

- Recipe names are written the way grandma wrote them.

## Decisions

## Do not

- Do NOT touch grandma's original recipes, ever!! -- Anna
```

### A5. Worst — candidate-c-r0 s12 (35 words): everything appended under "Do not"
```
## Purpose

## Where things go

## Conventions

## Decisions

## Do not

- Books go in the Books collection, films in Movies.

- To-dos go in the Tasks app (Inbox), not in this space.
```

### A6. Worst — candidate-c-r0 s06 (57 words): five empty sections and a sixth one
```
## Purpose

## Where things go

## Conventions

## Decisions

## Do not

## Clients

- All clients are pages filed under the Clients collection; Tier marks Enterprise or SMB.

- Enterprise clients are also filed under Enterprise (a sub-collection of Clients), which has Account manager.

- SMB clients stay directly in Clients with Tier = SMB.
```

### A7. Weak — candidate-c-r1 s09 (83 words, the longest): Conventions is the option list of two collections
```
## Purpose

Keeping track of the books I read and the films I watch.

## Where things go

Books go in the Books collection, one page per book. Films go in the Films collection, one page per film.

## Conventions

Status is Want to read, Reading or Read. Finished and Rating are filled once a book is read. For films, Status is Want to watch, Watching or Watched, and Finished and Rating are filled once it is watched.

## Decisions

## Do not
```

### A8. Weak — candidate-c-r0 s24 (38 words): headings lost, the user misnamed
```
## Purpose

Keeping track of Bao's reading.

## Where things go

Books are pages filed under the Reading list collection.

## Conventions

Year read is the year a book was finished. Leave it empty if unfinished or unknown.
```

### A9. Weak — candidate-f-r3 s06 (71 words): a state that is already stale, written as a decision
```
## Purpose

Tracking the companies we sell to.

## Where things go

Companies are pages in Clients. Enterprise clients go in its sub-collection Enterprise, small and mid-sized ones in SMB.

## Conventions

Enterprise clients have an Account manager. Clients also carries a Tier (Enterprise or SMB) that should match the sub-collection.

## Decisions

2026-12-31: split Clients into Enterprise and SMB. Existing clients are not filed into them yet.

## Do not
```

## Appendix B. How the numbers were made

- Rejections: `grep -c "your reply was NOT sent"` over `anyrt trace show --full` of each turn's run id (250 turns). Dead links sent: `ref:unknown` in the stored final `answer` of the turn.
- Errors: the `errors` field of each turn; texts from the same full traces.
- Cost table: `trace.tokens_total`, `llm_turns`, `cells`, `calls`, `src` of the result rows; help() counted in `src`.
- Not verified: whether rigs e and f ran a different candidate build than rig c (inferred from the rejection rate and the `link` text in their docstrings);
  what an applet can or cannot write (bao's claim in s26, s27, taken from its skill text).
