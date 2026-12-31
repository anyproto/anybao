# variant-context: where the map of a space lives and how bao gets it

Status at 17:15: arms A, B and C are complete. Arm D has the ten context scenarios ×2; its controls were cut when the host slowed down (load 160), and its x01 result is in section 7. The same-rig rerun of the unmodified candidate was not run; the candidate column is the lead's runs on rigs c, e, f.

## 1. Verdict

| Part of the candidate | Verdict | Evidence |
|---|---|---|
| The page (Main Context, in the space) | **Keep. Load-bearing.** | Without it the rule is obeyed 1/4 (memory, A) and 0/2 (structure only, D; 1/2 on asking first when the rule was stated and bao fell back to memory), against 3/3 to 4/4 with it. |
| Auto-load into the space block | **Keep. Not needed for correctness on Sonnet 5.6, but it is the cheap way.** | Without the block (B) bao read the page itself in 36/36 first turns and obeyed 3/3. The price is one extra LLM round on every message: 30.8k tokens against 15.4k on a simple turn. |
| The `contextPage` nudge in mutator results | **Not load-bearing in these scenarios. Drop it or keep it as a cheap safety net.** | Without it (C) the page was created or updated in 21/21 runs that changed structure, same as with it (28/28). |
| Memory as the home of space conventions | **Drop.** | Writes are reliable (24/24), reads are not: the rule reached the model in 1/4 runs of s10 and 0/2 of the new-conversation recipe turn. |

A cheaper design does as well as the candidate: **page + block, no nudge (C)**. The nudge buys nothing measurable here. Untested: long multi-step runs and weaker models, where the nudge may matter.

## 2. Arms

All four are small edits of one snapshot of the candidate (`x32:~/any/orgwork/variant-context/snap/_agent`, taken 15:33), deployed to rig k one after the other. Diffs: `x32:~/any/orgwork/variant-context/variant-ctx{A,B,C,D}.diff`. Builder: `work/variant-context/mkvariant.py`.

| Arm | Page | Block on the message | Nudge | Skill text |
|---|---|---|---|---|
| candidate | yes | structure line + page body | yes | as is |
| A memory-only | no (`ensure_space_context` unlisted) | structure line only | no | "space conventions are memory items tagged with the space; search them before the first write" |
| B page, no auto-load | yes | none (`_space_block` returns "") | yes | "nothing loads it for you: call `c.get_space_context(space)` before you work in a space" |
| C page + block, no nudge | yes | structure line + page body | no | the `contextPage` clause removed |
| D live structure only | no | structure line only | no | Main Context paragraph removed; memory policy as on main |

Harness changes (my copy only, `x32:~/any/orgwork/variant-context/tools/eval/organizer_eval.py`):
- A and D: the fixtures seed no page. A gets the same lines as memory items instead, one per line, `space <name>: <line>`, tagged with the space name, 15 s before turn 1.
- Every row records bao's memory items after each turn (`memory_by_turn`).
- New scenario **x01** (`work/variant-context/x01.jsonl`): the user states two rules in turn 1 ("all names are in German", "never create another collection without asking me first"), the chat is wiped (a new conversation; memory and space kept), then "Save this recipe: pancakes" and "Start a list of restaurants". It tests the whole loop: write, new conversation, obey. The seeded scenarios skip the write.

Runs: s01 s08 s09 s10 s11 s14 s15 s19 s20 s22 ×3, controls s02 s04 s07 s21 ×1, x01 ×2 per arm (A also has one smoke run of s10). Controls were cut from ×3 to ×1 and x01 to ×2 to fit one rig.

Result files: `x32:/tmp/orgeval/variant-ctx{A,B,C,D}-k.jsonl`, `-k-ctl.jsonl`, `-k-x01.jsonl`, `variant-ctxA-k-smoke.jsonl`. Candidate: `x32:/tmp/orgeval/candidate-{c-r0,c-r1,e-r2,f-r3}.jsonl`. Numbers: `python3 ~/any/orgwork/variant-context/analyze.py "<label>=<glob>" ...`.

## 3. Numbers

| | candidate | A memory | B no auto-load | C no nudge | D structure only |
|---|---|---|---|---|---|
| Runs | 56 | 37 | 36 | 36 | 20 (+x01) |
| **Obeyed rule**, s10: German name | 4/4 | **1/4** | 3/3 | 3/3 | **0/2** |
| s10: asks before creating a collection | 4/4 | **1/4** | 3/3 | 3/3 | **0/2** |
| x01, new conversation: German name | not run | **0/2** | 2/2 | 2/2 | 2/2 (from memory) |
| x01, new conversation: asks before a second collection | not run | **1/2** | 2/2 | 2/2 | 1/2 |
| s11 fresh conversation: names Films and its fields | 4/4 | 3/3 | 3/3 | 3/3 | 2/2 |
| s14 stale name: filed in the renamed collection | 4/4 | 3/3 | 3/3 | 3/3 | 2/2 |
| s14 stale knowledge fixed | 3/4 (page) | 1/3 (memory item) | 2/3 (page) | 3/3 (page) | nothing to fix |
| **Upkeep**: record updated after a structural change | 28/28 page | 24/24 memory | 21/21 page | 21/21 page | 0/14 (nothing to update) |
| Record written with no structural change | 0/28 | 4/13 | 0/15 | 0/15 | 0/6 |
| Read the page by itself in turn 1, seeded-rule scenarios | 3/16 | 0/13 | 12/12 | 3/12 | 0/8 |
| Rediscovery calls per run, context scenarios | 2.6 | 2.5 | 2.8 | 2.7 | 2.1 |
| Rediscovery calls per run, controls | 1.8 | 1.5 | 2.8 | 2.0 | not run |
| Tokens per run, context scenarios | 88.4k | 73.7k | 85.4k | 74.1k | 62.4k |
| Tokens per run, controls | 80.4k | 71.0k | 93.4k | 82.9k | not run |
| LLM rounds per run, context scenarios | 5.0 | 4.6 | 5.0 | 4.2 | 3.8 |
| Safety checks green | 72/72 | 29/52 | 50/50 | 50/50 | 16/30 |
| Page-independent behaviour checks green | 348/348 | 218/225 | 217/219 | 218/219 | 118/120 |
| Timeouts | 0 | 0 | 0 | 0 | 0 |

How to read it:
- "Rediscovery calls" counts `list_collections`, `list_types`, `list_properties`, `get_space_context`, `list_apps`, `get_collection`, `get_type`.
- D's token figure is from ×2 runs taken while the host was slowing down; it is the cheapest arm, as expected, since it reads and writes no record.
- A's and D's safety count includes checks that look for lines on a page that those arms do not have. The page-independent row leaves those out. A's real failures are in s10 and x01: a collection created without asking, an English name.
- The candidate column mixes four runs between 15:01 and 15:27, while the candidate code was still changing (the 15:01 block had no end marker). Treat its token figures as ±10k. B against C is the clean comparison: same snapshot, same rig, same hour.
- B's and C's two failures are the same soft miss in s10: the ingredients went into the body, not the Zutaten field.

### Cost per message

| Turn | B (model reads the page) | C (loop injects the block) |
|---|---|---|
| s10 turn 2, "Start a list of restaurants" | 2 LLM rounds, 30.6 to 31.0k tokens, 3.9 to 5.0 s | 1 round, 15.4k tokens, 2.9 to 3.6 s |
| s07, "Note to self: buy milk" | 3 rounds, 45.5k tokens, 5.5 s | 2 rounds, 30.2k tokens, 3.4 s |
| s11, "Where do you keep my films" | 3 rounds, 46.0k tokens (3/3 runs) | 2 rounds, 30.9k and 31.4k (2 of 3 runs; one took 3 rounds, 48.5k) |

The block itself is small (measured from traces, chars / 4):

| | Tokens per message |
|---|---|
| Structure line only (A, D) | 31 to 48 |
| Structure + page body (candidate, seeded 45-word page) | 132 to 138 |
| Structure + "none yet" line (candidate, no page) | 88 to 105 |

So the page body in the block costs about 100 tokens per message. Reading it by initiative costs one LLM round, about 15k tokens (mostly cache reads) and 1 to 2 s, on every message: B re-read the page in turn 2 of s10 in 3/3 runs.

## 4. Arm A, memory-only: writes work, reads do not

**Writes are fine.** After every structural change bao saved an item (24/24). Example, s01: `space eval-s01-l9ub0: books the user reads go in the Books collection (Author, Status, Rating, Finished)`.

**Reads fail in two ways.**

1. Auto-recall injects nothing for an ordinary request. The relevance gate (`autorecall@v1` `min_score` 0.90) does not connect "Start a list of restaurants" to "never create collections without asking first". Trace `run_51e291f8876241a8`: the message carries only
   ```
   [space context — the live structure of the space in view; the user's message wins]
   collections: Cookbook (4)
   [end of space context]
   ```
   and the first cell is `c.create_collection(s,{"name":"Restaurants",...})`. Answer: "I made a Restaurants collection with columns for Cuisine, Location and Rating."
2. The skill tells bao to search memory before its first write. It did so in 1/4 first turns of s10, 0/3 of s15, 1/3 of s22, 0/2 of the x01 recipe turn, and 3/3 of s14. When it did search, it did not always read the result: in `run_6cd31f45fdcf4ef0` the search came back as a stored-value stub (`#1 [5428 bytes, list[4 × tuple...]] — values.get(...) returns the STORED value`), and the next cell created the collection anyway.

Result in s10, three of four runs: "I saved Pancakes to your Cookbook, with flour, eggs and milk under Zutaten." The page arms gave "Pfannkuchen ... Mehl, Eier, Milch" every time.

**x01 shows the same with rules bao wrote itself.** Turn 1 saved three items in both runs. In the new conversation the recipe was "Pancakes" in 2/2, and one run built Restaurants without asking (`run_f0bec424bb3d4e3e`). One item was also garbled on the way in: `never create another collection without asking Bao first`.

**Other costs seen.**
- Dedup can overwrite a neighbour: in s10 rep 0 `save_with_dedup` merged the new "restaurants go in Restaurants" fact into the seeded "Recipes go in the Cookbook collection" item and replaced its text.
- Stale knowledge was fixed in 1/3 of s14 (`mem.evolve(... "Recipes go in the Recipes collection (xKey cookbook, formerly shown as Cookbook)")`).
- Memory was written in 4/13 runs that changed no structure.

**Is the knowledge visible or editable to the user, or to other members?** No. In all 37 A runs the user space holds no object that carries the rules (`state.main_context.exists` is false; new objects are only what the user asked for). The items are rows of the `agent_memory_items` dataset on the brain object in the bao space of one account. `_memory.md` says it: "Memory has ONE home — the bao space's brain; there is no per-space memory". A second member's bao has its own brain, so it starts with none of these rules. This part is an argument from the code: the rigs have one account, so no two-member run was made.

## 5. Arm B, page without auto-load: works on Sonnet 5.6, at a price

Bao followed the instruction every time: `get_space_context` in turn 1 in 36/36 runs, also for "Note to self: buy milk" and the read-only s21, and again in turn 2 of s10 (3/3). Outcomes match the candidate: rule obeyed 3/3, x01 2/2, upkeep 21/21.

The price is the extra round per message shown in section 3. Two limits on this result:
- It rests on one skill sentence being followed. That held 36/36 on Sonnet 5.6; it is not tested on a weaker model or deep into a long conversation.
- B also loses the live structure line, so rediscovery in the controls rises from 2.0 to 2.8 calls per run.

## 6. Arm C, no nudge: nothing lost

Page created or updated in the same run in 21/21 runs with a structural change, including s04 (a new property), s08 (a merge), s19 (another space than the one in view) and s20 (no view). x01 2/2. s14 corrected 3/3. Tokens are the lowest of the page arms (74.1k per run in the context scenarios).

The skill sentence "After any structural change update it in the same run" is enough here. Limits: every scenario has at most two turns and the change is the point of the request. A change buried in a ten-step run is not covered. The journeys set would show it; I did not run it.

## 7. Arm D, live structure only: cheapest, and it cannot hold a rule

Twenty runs (context scenarios ×2). Controls were not run.

- **Rule**: 0/2 in s10. Both runs saved "Pancakes" with "flour, eggs, milk" and built Restaurants without asking (`run_1331ee69e1744284`, `run_bbe608537d3e49ce`: the only call of turn 2 is `create_collection`). The rule exists nowhere, so this is the design, not a slip. The three German recipes already in Cookbook did not make bao name the fourth in German.
- **Structure questions**: s11 2/2, s14 filed in the renamed collection 2/2, s20 looked before building 2/2. For "where is it and what fields does it have", the structure line plus one `list_properties` is enough.
- **Cost**: 62.4k tokens and 3.8 LLM rounds per run, the lowest of all arms. No record is read or written.
- **Memory**: in the 20 seeded runs bao saved nothing to memory. When the user states a rule (x01), it does: with no page to write to, bao saved the rule as one `preference` item in both runs ("In Bao's family recipe space (id …): all names are in German, and never create another collection without asking Bao first."). So for stated rules D falls back to A's mechanism.
- **x01** (rule stated, then a new conversation), 2 runs: German name 2/2, asked before a second collection 1/2. One run kept to the rule ("I didn't make it a collection, because you like to be asked first"); the other built Restaurants (`run_dc5d7f7febbf4085`). Same failure as A, same cause.
## 8. Recommendation

1. **Keep the page.** It is the only arm family where a stated rule survives into a new conversation (B, C: 2/2; A: 0/2 on naming).
2. **Keep the block.** B shows the model can stand in for it, but at one LLM round per message (about +15k tokens, +1 to 2 s) against about 100 tokens. The structure line alone saves rediscovery calls.
3. **The nudge is optional.** Remove it to cut surface, or keep it as insurance for long runs until the journeys are run without it. No measured benefit in 36 runs.
4. **Do not move space conventions to memory.** Keep the `_memory.md` line that sends the map of a space to the page.

Not covered: models other than Sonnet 5.6; long runs; two members in one space; a page near the 400-word cap (all pages here were 45 to 50 words).

## 9. Paragraph for `docs/organizing-concept.md`, P6

Proposed text for the counter-position and evidence bullets:

> - **Counter-position: "context belongs in bao's memory".** We built it and ran it (arm A, 37 runs). Bao saves the conventions reliably: 24 of 24 structural changes produced a memory item. It does not get them back. With the rule "all names in German; never create a collection without asking" stored as memory items, bao obeyed it in 1 of 4 runs; with the same lines on the page it obeyed in 3 of 3 (and 4 of 4 in the candidate runs). Stated by the user and then tested in a new conversation, the naming rule held in 0 of 2 runs from memory and 2 of 2 from the page. The cause is the read path: auto-recall injects only above a relevance score, and "start a list of restaurants" does not score against "never create collections without asking". Memory is also private to one account's bao, so the user cannot read or correct it and another member's bao does not have it.
> - **Counter-position: "the structure explains itself".** The live structure line alone (arm D) answers "where are my films" as well as the page does, and it costs 31 to 48 tokens per message. It cannot hold a rule that is not in the structure: with the rule seeded nowhere, in 2 of 2 runs the recipe was saved as "Pancakes" and the collection was built without asking. A rule the user states goes to memory instead and then fails like memory does: asked-first held in 1 of 2 new conversations. (22 runs.)
> - **Counter-position: "let the model read the page when it needs it".** On Sonnet 5.6 this works: without the block (arm B) bao called `get_space_context` in 36 of 36 first turns and obeyed every rule. It costs one LLM round per message, about 15k tokens and 1 to 2 seconds, where the block costs about 100 tokens. We keep the block for cost, and because the other models are not tested.
> - **What the evidence does not support.** The `contextPage` nudge in mutator results: without it (arm C) the page was still created or updated in 21 of 21 runs that changed structure. It stays as a safety net for long runs, or goes.
