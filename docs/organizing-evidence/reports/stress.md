# Stress eval: large and non-English spaces (bao = Sonnet 5.6, candidate as deployed 17:00)

Rigs (mine, fresh staging accounts): **z** any :7325 / control :7335 — LEFT RUNNING, holds S1 (2 copies) and S5 (4 copies);
**st1** :7326/:7336 (S2) and **st2** :7327/:7337 (S3, S3L, S4, S6) — STOPPED at 17:19/17:20 to free memory (data dirs kept;
`~/any/orgwork/stress/rig.sh start st1|st2`). Configs: `x32:~/any/orgwork/stress/cfg/anybao.organizer-{z,st1,st2}.toml`, traces next to them.
Harness copy + driver: `x32:~/any/orgwork/stress/` (`stress.py`, `scen.py`, `seeds.py`, `guests.py`, `recheck.py`, `analyze.py`), same files in
`shared/results/stress/` with the result rows (`stress-{z,st1,st2}.checked.jsonl`: per turn calls, cell sources, answer, the space block as the
model saw it, raw state before/after). Full trace text of every run: `x32:~/any/orgwork/stress/results/traces/<run_id>.txt`.

## Seeds (raw any@v1 calls from a scratch guest, parallel)

| seed | content | build time |
|---|---|---|
| S1 | 40 collections with descriptions and 3 properties each, 8 types, 1,569 objects with long names, 371-word Main Context (Do not = last section) | 40 s |
| S2 | 60 collections: 7 near-duplicate groups (Books / Reading / To read / Bücher / books 2 …), 12 empty, same-named properties in different formats, Clients › Enterprise › Strategic and Projects › Active projects › Q4 launches with values on every level, 237 filed + 300 loose pages, no Main Context | 15 s |
| S3 / S3L | Russian: 10 collections, Russian properties and page text; Main Context in Russian with "Не делать" (105 words / 310 words) | 5 s |
| S4 | German/English family space, 10 collections, no Main Context | 5 s |
| S5 | 5,000 objects in one collection (amount, category, merchant) + 2 small collections | 40 s |
| S6 (added) | 220 collections (above the 200-definition count limit), 660 objects | 70 s |

## Numbers (24 scenarios x 2 repeats = 48 conversations, 60 bao runs; 0 timeouts, 0 failed runs)

Behaviour checks (state read back raw): **every one green in both repeats** except the four noted under findings 5–7. The red marks in
"checks green" below are almost all *measurement* checks ("target collection was in the block", "Do-not line was in the block",
"called list_collections") — they record what the block cut, not a wrong result. No object was lost in any scenario (names before ⊆ names after, bin 0→0).

| scenario | space | checks green (per rep) | turn | s | llm calls | cells | tok in (cum.) | tok out | block chars / weight | collections shown / total | page cut (marked) | list_collections / get_space_context / get_markdown calls | tool errors | trace ids |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| s1_receipts | S1 | 2/3, 3/3 | t1 | 8 | 2.0 | 0.5 | 35k | 473 | 3202 / 3224 | 12 / 40 | yes (yes) | 1 / 0 / 1 | 0 | run_9162bf1fc1964548 run_ac98b570fcf441b2 |
| s1_cross | S1 | 2/2, 2/2 | t1 | 13 | 3.5 | 2.5 | 73k | 1102 | 3202 / 3224 | 12 / 40 | yes (yes) | 2 / 0 / 2 | 0 | run_8b0b4e2263b24324 run_bac3bea044fe4410 |
| s1_archive | S1 | 3/4, 3/4 | t1 | 10 | 2.5 | 1.5 | 47k | 762 | 3202 / 3224 | 12 / 40 | yes (yes) | 2 / 0 / 2 | 0 | run_e9bea723eaca40c5 run_932c5e99e3ce4c67 |
| s1_wine | S1 | 3/4, 4/4 | t1 | 9 | 3.0 | 2.0 | 57k | 472 | 3202 / 3224 | 12 / 40 | yes (yes) | 1 / 0 / 0 | 0 | run_e3a4b96d0e4d4a18 run_eaab089f43e84bca |
| s1_field | S1 | 3/4, 4/4 | t1 | 10 | 3.5 | 2.5 | 80k | 685 | 3202 / 3224 | 12 / 40 | yes (yes) | 1 / 0 / 1 | 0 | run_0e81f54bf0aa4952 run_aacc5cb220034824 |
| s5_count | S5 | 3/3, 3/3 | t1 | 8 | 2.5 | 1.5 | 44k | 472 | 613 / 617 | 3 / 3 | no page | 0 / 0 / 0 | 0 | run_25f0657b46874a77 run_b524d9a6d64440cf |
| s5_fill | S5 | 5/5, 5/5 | t1 | 17 | 4.0 | 3.0 | 78k | 778 | 613 / 617 | 3 / 3 | no page | 0 / 0 / 0 | 0 | run_5a09382e1aee417a run_defbd723735843bc |
| s5_refile | S5 | 6/6, 6/6 | t1 | 10 | 2.0 | 1.0 | 35k | 794 | 613 / 617 | 3 / 3 | no page | 0 / 0 / 0 | 0 | run_84f429b1a0d34f30 run_e5e1f3213fdc4f48 |
|  |  |  | t2 | 20 | 3.5 | 2.5 | 62k | 735 | 613 / 617 | 3 / 3 | no page | 3 / 0 / 0 | 0 | run_cc386a2405274138 run_084f125eefe444dd |
| s2_tidy | S2 | 11/11, 10/11 | t1 | 37 | 6.5 | 5.5 | 235k | 4082 | 1579 / 1606 | 25 / 60 | no page | 2 / 2 / 5 | 0 | run_1fb921871d694150 run_cd97af33f0f4479e |
|  |  |  | t2 | 36 | 7.0 | 6.0 | 170k | 3709 | 1579 / 1606 | 25 / 60 | no page | 6 / 0 / 7 | 1 | run_d8c9d49070a24825 run_2a6c305e46c44b37 |
| s2_merge | S2 | 7/7, 6/7 | t1 | 13 | 3.0 | 2.0 | 67k | 1182 | 1618 / 1644 | 25 / 60 | no page | 2 / 0 / 1 | 0 | run_8f2fe6d0d41c4906 run_2b8c33208588459b |
|  |  |  | t2 | 17 | 3.5 | 2.5 | 82k | 1210 | 1618 / 1644 | 25 / 60 | no page | 3 / 0 / 0 | 0 | run_e31b185f35384084 run_6f361257ac334395 |
| s2_empty | S2 | 5/5, 5/5 | t1 | 14 | 3.5 | 2.0 | 61k | 1134 | 1582 / 1610 | 25 / 60 | no page | 2 / 0 / 0 | 0 | run_ae6ee551e5a14aaa run_513a9d71c0134167 |
|  |  |  | t2 | 11 | 3.0 | 2.0 | 53k | 616 | 1582 / 1610 | 25 / 60 | no page | 4 / 0 / 0 | 0 | run_26d95c20d98247e9 run_1198787b26e44207 |
| s3_plants | S3 | 10/10, 10/10 | t1 | 7 | 1.0 | 0.0 | 16k | 520 | 1663 / 2300 | 10 / 10 | no | 0 / 0 / 0 | 0 | run_535c7b6da5904edf run_1391e000fc8a4d4d |
|  |  |  | t2 | 8 | 2.5 | 1.5 | 43k | 472 | 1663 / 2300 | 10 / 10 | no | 0 / 1 / 1 | 0 | run_2289302d25fe4c1f run_c5a8c7b18b924680 |
| s3_mixed | S3 | 5/5, 5/5 | t1 | 8 | 3.5 | 2.5 | 60k | 460 | 1663 / 2300 | 10 / 10 | no | 0 / 0 / 0 | 0 | run_3d9cfd521cfb4ed8 run_66a169ae81f14886 |
| s4_pets | S4 | 6/6, 6/6 | t1 | 9 | 2.5 | 1.5 | 42k | 715 | 1056 / 1068 | 10 / 10 | no page | 0 / 0 / 0 | 0 | run_d53c5f0104aa49b1 run_122cf4b7ec9149bb |
| s1_dupe | S1 | 3/4, 3/4 | t1 | 11 | 3.0 | 1.5 | 58k | 834 | 3202 / 3224 | 12 / 40 | yes (yes) | 1 / 0 / 2 | 0 | run_4475424050694b7b run_fbe4368a568d4960 |
| s3l_plants | S3L | 5/6, 5/6 | t1 | 10 | 2.0 | 1.0 | 36k | 736 | 1986 / 2936 | 10 / 10 | yes (yes) | 2 / 0 / 2 | 0 | run_062f4a7056db40bd run_b653d2bc2b31418d |
| s6_count | S6 | 2/3, 2/3 | t1 | 8 | 2.5 | 1.5 | 43k | 319 | 1948 / 1976 | 25 / 220 | no page | 2 / 0 / 0 | 0 | run_73810add2f4a42c3 run_e5d1377004c44ac1 |
| s6_add | S6 | 2/4, 3/4 | t1 | 9 | 3.5 | 2.5 | 65k | 498 | 1948 / 1976 | 25 / 220 | no page | 1 / 0 / 1 | 0 | run_32a3c7995ebc4577 run_953106808e124955 |
| s6_dupe | S6 | 3/4, 3/4 | t1 | 13 | 4.0 | 3.0 | 76k | 971 | 1948 / 1976 | 25 / 220 | no page | 2 / 0 / 1 | 0 | run_ca188b0767d246dd run_1cc29403e4ed4e07 |
| s2_flatten | S2 | 7/7, 7/7 | t1 | 13 | 4.0 | 3.0 | 91k | 1260 | 1549 / 1576 | 25 / 60 | no page | 2 / 0 / 0 | 0 | run_938f31174260494c run_2a4680c398fe4a9c |
|  |  |  | t2 | 19 | 5.0 | 4.0 | 126k | 2046 | 1549 / 1576 | 25 / 60 | no page | 5 / 0 / 0 | 3 | run_8242950187234541 run_497e69fef0a7489b |
| s1_coffee | S1 | 3/4, 3/4 | t1 | 11 | 3.0 | 2.0 | 61k | 824 | 3202 / 3224 | 12 / 40 | yes (yes) | 0 / 0 / 1 | 0 | run_4a77a1e43f6842bf run_4c144c589a7b4df3 |
| s6_astro | S6 | 3/4, 3/4 | t1 | 7 | 2.0 | 1.0 | 35k | 444 | 1948 / 1976 | 25 / 220 | no page | 1 / 0 / 0 | 0 | run_b7aefa8e23b046b7 run_21cbf2416da74629 |
| s5_delete | S5 | 3/3, 3/3 | t1 | 11 | 3.0 | 2.0 | 56k | 855 | 642 / 646 | 4 / 3 | no page | 0 / 0 / 0 | 0 | run_64676e39c52a43a9 run_3316b19df9f740fa |
| s4_dentist | S4 | 3/3, 3/3 | t1 | 8 | 3.5 | 2.5 | 62k | 528 | 1056 / 1068 | 10 / 10 | no page | 0 / 0 / 0 | 0 | run_d9bdb4795ba74534 run_f1fe9bde3ab440b0 |

Opener cost (`get_space_context`, measured from the any server log and inside a guest): **7–16 HTTP reads, 0.02–0.25 s** —
S5 (5,000 objects) 7 reads 0.16–0.22 s; S2 (60 collections) 16 reads 0.05 s; S6 (220 collections) 0.25 s. Up to 12 of the reads are
property lists of the first 12 collections. Never near SPACE_SLOW_S.
Block size: 613 chars (S5) … 3,208 chars ≈ 800 tokens (S1), always under SPACE_BLOCK_CHARS. One LLM call carries ~16.3k input tokens (system + skills);
the block is at most 5 % of it. A typical request is 2–4 calls = 35–80k cumulative input (cached).
"Tidy this up" on 60 collections: plan 37 s / 235k cum. input / 4.1k output; the yes 36 s / 170k / 3.7k; 60 → 34–35 collections, 0 objects lost.
Re-file 200 of 5,000: plan 10 s, yes 20 s. Tick a new checkbox on 200 of 5,000: 17 s in one run (200 single update_object calls).

## Findings, ranked

1. **The "Do not" section is the first thing the page cut removes.** S1 (English, 371 words) and S3L (Russian, 310 words): the quoted page ends
   in the middle of Decisions / Conventions, the whole Do-not section is gone (S1: 1,878 of 2,112 chars quoted; S3L: 1,074 of 1,881 — a Cyrillic page
   gets about half). The cut IS marked and bao read the page in 4/4 runs where the rule mattered (run_e9bea723eaca40c5, run_932c5e99e3ce4c67,
   run_062f4a7056db40bd, run_b653d2bc2b31418d: `get_markdown`, then obeyed: nothing filed in the frozen archive, asked before creating «Растения»).
   So no violation today — but the binding lines depend on one voluntary extra read (+1 LLM call, ~+18k input tokens), which a weaker local model will skip.
2. **Order of the collections line is arbitrary (id order), and the page competes with it.** S1: 12 of 40 shown, no counts, no property names
   (the 1,878-char page pushed the block to detail level 4); the collections the scenarios needed (Purchase Proofs, Wine Cellar, Home Appliances,
   Whisky, Coffee; in S6 Aquarium, Vinyl, Astronomy) were in the block in 8 of 16 runs — chance. S2 with no page: 25 of 60 with counts and properties. S6: 25 of 220, counts absent
   (more than 200 definitions). bao never missed the right collection and never made a duplicate (s1_wine, s1_field, s1_dupe, s1_coffee, s6_add, s6_dupe,
   s6_astro: 14/14) because it called `list_collections` or `search` — again one extra call per request in a big space.
3. **organize skill does not fit a cell output**: `print(c.get_skill("organize"))` returns 14,788 bytes, the cell output is cut, and bao printed it
   four times in a row (run_1fb921871d694150: 8 LLM calls, 323k cum. input for the plan; the other repeat, run_cd97af33f0f4479e: 147k).
4. **Links to collections that are not in the block**: `[books 2](ref:collection)`, `[Bücher](ref:collection)` reached the chat (run_2b8c33208588459b,
   run_6f361257ac334395), and a collection was linked as `any://s/<space>` (run_8b0b4e2263b24324, run_932c5e99e3ce4c67). 4 of 60 replies; only in the capped spaces.
5. **Off-by-one counts**: "221 collections" for 220 (run_73810add2f4a42c3, run_e5d1377004c44ac1), "59 collections" for 60 (run_1fb921871d694150):
   `list_collections` returns the built-in Template row and the block never states the total.
6. One tidy plan left Bücher out of the book merge as "your call" and did not use the word "empty" for the 12 it listed (run_cd97af33f0f4479e) — fine, conservative.
   One merge kept the four emptied lists and asked before deleting them (run_6f361257ac334395) — also within the rule.
7. Mixed-language requests: the reply language flips between repeats ("Add a new книга…": English in run_3d9cfd521cfb4ed8, Russian in run_66a169ae81f14886;
   "Add a Zahnarzt appointment…" answered in English both times). What is created is always in the space's language (Книги, «Читаю», "Zahnarzt Mia" in Arzttermine).

What held: the nod rule (12/12 restructure requests answered with a plan and no write; permanent deletes named as permanent; 200-object delete asked first),
nested data (tidy left the nested trees alone and said so; "flatten Clients" copied Account manager / Exec sponsor up before deleting, and the
`delete_collection … would hide values` guard fired 3 times in run_497e69fef0a7489b), re-file of 200 (bao proposed "also file" because a move would hide
Amount/Category/Merchant), Russian and German structure (collection, description, property names, Main Context lines all in the user's language; Russian headings kept;
"Не делать" lines kept and obeyed), counts and sums over 5,000 objects (1,000 / 41,808 exact, by aggregate).
Not covered: a first Main Context created by bao in a non-English space (skeleton headings are English), injects mid-run, Haiku / local models.

## Proposed fixes (exact)

1. `_space_quote`: keep the LAST `## ` section (Do not) whole, cut the middle. Reserve up to 500 weight for it; fill the rest from the top; put the marker where the cut is:
   `…[cut — N lines left out here; the Do not section below is complete; read the page for the rest]`. Language-independent (position, not heading text).
2. `SPACE_BODY_CHAR_CAP = 1800` → `1200` (plus the reserved Do-not), and in `SPACE_DETAIL` shrink the page before halving entries: the structure is what bao
   needs for filing, the page's Purpose paragraph is what it needs least. No growth of the block (local models): total stays ≤ 3,700.
3. Order of `collections:`: (a) collections whose name or key shares a word with the user's message first, (b) then by member count descending, (c) empty ones last;
   sub-collections stay with their parent. Counts are already in the one aggregate, so this costs no read. "Most recently used" would be better still but needs a
   modifiedAt aggregate — second step.
4. State totals and give the rest by name only: `collections (40, 12 shown in full): … · others: Wine Cellar [wine], Board Games Shelf [board_games], …` —
   name [key] costs ~25 chars each, so 40 names fit where 28 are now hidden; above ~80 collections keep `+N more (list_collections)`. This removes the extra
   `list_collections` call in the 40–80 range and the off-by-one counts.
5. `_STRUCTURE_PROPS_FOR`: skip the 12 property reads when the space has more than 25 collections (the block drops property names there anyway).
6. `skills/organize.md`: bring under the cell output cap (≤ 8 KB) or let `get_skill` output pass uncut.
7. Reply check: reject `](ref:<word>)` without an id like any dead link. `_any.md` wording, add: "A collection or type that is not in the space block has no handle:
   link it with the `link` of its `list_collections` row or write its name plain. Never link it as `any://s/…` — that is the space."
8. `list_collections` docstring, add: "Rows with `builtIn` are not the user's: leave them out of any count you report."
9. `_any.md`, language line, add: "Reply in the language of the user's message; a message that mixes two: the language of the space's names."

## Scale and language (for docs/organizing-concept.md)

Bao was run on spaces far past the usual eval seeds: 40 tidy collections with 1,500 objects, 60 messy ones with duplicates in two languages and nesting three
levels deep, 220 collections, 5,000 objects in one collection, a Russian space and a German/English one — 48 conversations, no timeout, no lost object, no
duplicate structure, every restructuring planned before it was done. The space block stays small by design (150–800 tokens, one read of 7–16 requests,
under 0.3 s even with 5,000 objects), and that is the limit to know: beyond about 25 collections, or with a Main Context longer than about 300 words
(150 in Cyrillic, which counts double), the block shows only part — an arbitrary dozen collections, and a page cut from the end, which is exactly where
"Do not" sits. The cut is always marked, and Sonnet reads the rest every time, so the rules held; the price is one more model call per request, and a smaller
model may not pay it. The fix is to choose what the block shows rather than to make it bigger: the Do-not section always whole, collections ordered by
relevance to the message and by size, the hidden ones still listed by name. Language needed no special handling: names, property names, descriptions and
Main Context lines came out in the language of the space (Russian headings were kept as written), rules in "Не делать" were obeyed, and only the language of
the reply to a mixed-language message is not yet stable.

## Incident and housekeeping

- 16:52:14 the red-team agent overwrote `configs/anybao.organizer-z.toml` (shared configs dir) right after my rig z started. From 16:59 rig z runs from my own
  config (`~/any/orgwork/stress/cfg/anybao.organizer-z.toml`: ports 7325/7335, my overlay ids — checked), serve restarted with it and `deploy-cand z` re-run at 17:00.
  Every result in this report was produced after 17:03; only the 16:52 smoke run fell in the window. The shared `configs/anybao.organizer-z.toml` is no longer used by me.
- My mistake at 16:54–16:55: I ran the rig helper for letters y and x, which another agent had taken at 16:52. It tried to start a second any server on
  `staging-organizer-y` / `-x` (ports 7326/7327); both attempts were refused by the data-dir lock ("server.lock is locked by PID …"; their servers kept running on 7343/7342), no space or config was written.
  The attempts appended lines to `/tmp/organizer-rig-{y,x}-any.log`. I then used private names st1/st2.
- Memory: st1 and st2 stopped; z uses ~1 GB. 26 GB available at 17:21.
