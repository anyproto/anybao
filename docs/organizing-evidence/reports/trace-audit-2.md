# trace-audit-2 — what the fixes changed, measured on the final rounds

Read-only audit of result rows and full traces on x32 (`anyrt trace show --full / --stats`, 432 runs dumped). Nothing was run against a rig, nothing stopped.
Method and the defect list it checks against: `trace-audit.md` (first audit).

**Groups**

| group | files | rows | user turns | LLM turns |
|---|---|---|---|---|
| **B** baseline (pristine main) | results/baseline-a-r0, baseline-b-r1 | 74 (s01–s37 ×2) | 90 | 372 |
| **C** candidate, final rounds | final/candidate-c-r0, e-r1, f-r2 | 111 (s01–s37 ×3) | 135 | 427 |
| **C2** later candidate, in progress | final2/candidate-c-r3, e-r4, f-r5 | 84 (s01–s28 ×3, snapshot 17:02) | 96 | 307 |
| **JB** baseline journeys | results/baseline-journeys-a, -b | 4 (j1–j4) | 44 | 144 |
| **JC** candidate journeys | final/journeys-candidate-d | 4 (j1–j4) | 44 | 122 |

final2 journeys had no finished row at the snapshot. C2 covers s01–s28 only, so C2 totals are compared on those ids.
Source quoted below is the worktree as of 17:00 (`any@v1/program.py` 16:38, `_any.md` 16:55, `toolcaller@v1.py` 16:58): C ran an older build than the text quoted (system prompt 38.7 KB), C2 a newer one (39.3 KB).

**Headline.** The candidate is now cheaper than the baseline, not dearer: 84.0k → 69.9k tokens per scenario (−17%), 5.0 → 3.9 LLM turns, rejected drafts in 49% → 4% of turns, no dead link sent in any arm. Page shape damage is gone (40 pages, five headings in order in all). What is left is new and narrow: the return shape of `ensure_space_context`, a page created for every mini app, a 4 KB catalog that no longer fits the inline budget, three any@v1 defects, and a handle that looks linkable and is not.

---

## 1. First audit's list: fixed or not

| # | first audit finding | now | evidence |
|---|---|---|---|
| 1 | dead `ref:unknown` link sent in 15–20% of replies; extra turn in one turn of two | **fixed** | sent dead links: 0 of 135 (C), 0 of 96 (C2), 0 of 44 (JC). Rejected drafts: B 44/90 turns (49%), C 6/135 (4.4%), C2 4/96 (4.2%), JB 8/44, JC 0/44. The rest has one cause (new finding N5) |
| 2 | `member` taught as a format: 2 errors per s06 run | **fixed** | 0 errors in 6 s06 runs (C+C2). `unknown xFormat.type 'member'` now appears only in the baseline journeys (JB j4, twice) |
| 3 | `edit_markdown` argument shape unknown | **fixed** | 30 `edit_markdown` calls (C 16, C2 9, JC 5): 0 errors, 0 `markdown.no_match`. s29: 5 markdown calls → 1 |
| 4 | text under "Do not", a sixth section, headings lost | **fixed** | 40 pages created or changed (C 19, C2 18, JC 3): five headings, in order, in all; `append_markdown` on the page once (C2 s27), headings intact; user lines kept (s15 "-- Anna") |
| 5 | block names collections without key; bao guesses and re-reads | **fixed, one gap** | block now `[Reading list](ref:object/fq2qr) [reading_list] (20): Status, Rating`. `list_collections` per 100 turns: B 92 → C 18 → C2 11. Guessed collection key: 0 in C/C2, 1 in JC. Gap: property *keys* and formats are not shown (N6) |
| 6 | pages restate the live structure, Purpose empty | **partly** | words min 25 / median 50 / max 115. But Purpose empty in 7 of 14 created pages (C), 2 of 11 (C2); `any://` links in 7 of 14 (C), 7 of 11 (C2); schema lines remain (quotes in §2.5). Cause is one line of `_any.md` (N2) |
| 7 | a one-property change creates a page | **fixed** | s04, s18, s23, s24: 0 pages in 24 runs. `contextPage` "none" hint fired 83 times (C+C2); a page followed 15 times |
| 8 | "split clients" read three ways | **fixed** | s06: 6 of 6 runs build one Enterprise collection beside Clients, no type, Tier kept |
| 9 | rows inside a thing (s16) unstable | **fixed** | 6 of 6: one Runs collection, laps as a table in the body |
| 10 | reply habits | not measured | out of scope here |
| cost | +17% tokens | **reversed: −17%** | §2.4 |
| — | `help()` went up | **not fixed** | `help(c.x)` per user turn: B 0.96, C 0.78, C2 0.64, but `help(c.create_collection)` is still opened in 32 of 135 turns (C) and 27 of 96 (C2), 2.1 KB each, before the first build |

---

## 2. Numbers

### 2.1 Tool errors

One event = one failed call or one failed cell (a failed call that also failed its cell counts once).

| round | rows | cells | rows with an error | events by class | HTTP 4xx |
|---|---|---|---|---|---|
| B a-r0 | 37 | 119 | 1 | ValueError 1 | 0 |
| B b-r1 | 37 | 119 | 1 | TypeError 1 | 0 |
| C c-r0 | 37 | 95 | 2 | ValueError 4 (one run), SyntaxError 1 | 0 |
| C e-r1 | 37 | 93 | 2 | TypeError 1, AnyError 400 1 | 1 |
| C f-r2 | 37 | 98 | 2 | ValueError 2, NameError 1 | 0 |
| C2 c-r3 | 28 | 68 | 2 | KeyError 1, SyntaxError 1 | 0 |
| C2 e-r4 | 28 | 70 | 3 | ValueError 1, AnyError 400 1, NameError 1 | 1 |
| C2 f-r5 | 28 | 69 | 2 | TypeError 1, KeyError 2 | 0 |
| JB a+b | 4 | 92 | 4 | ValueError 7, AnyError 400 1 | 1 |
| JC d | 4 | 78 | 2 | ValueError 2, AnyError 400 1 | 1 |

Events per 100 cells: B 0.8, C 3.5, C2 3.9, JB 8.7, JC 3.8. The candidate has more errors than the baseline in the single scenarios (18 events in 195 rows against 2 in 74), fewer in the journeys. No error class repeats more than 4 times; every one is listed:

| n | where | message (short) | whose fault |
|---|---|---|---|
| 4 | C s35 `run_9a6ea6e702724485` #292 #294 #309 #314 | `patch_property`: `"xFormat.relation.filter": a set targets a leaf — containers are unset-only; set each leaf (…options.<key>.name)` | **docstring + error text.** The filter is "a JSON text"; bao passed a dict twice; the hint talks about options. The relation stayed unfiltered and the reply did not say so (N7c) |
| 3 | C e-r1 s30 `run_cb10b5aad49348bd` #241 (400 `object.id_required`, objectId "None"); C2 s25 `run_236a8a5ab59a4d4b`, C2 s27 `run_e6f30eefa0ce409a` (`KeyError: 'contextPage'`) | bao reads the result of `ensure_space_context` with the wrong key | **docstring/hint.** The shape is never shown where bao meets the call (N1) |
| 2 | C2 s10 `run_31b52ebcf6e7443f` #257, JC j4 `run_5121b4ac034042ee` #265 | `400 property.kind_mismatch: property "Icon" (icon) on type (any) expects string, got object` | **API defect** (N7b) |
| 2 | C f-r2 s27 #264 `list_datasets(s, "applet")`, C f-r2 s32 #238 `query_objects(filter={"any.type":"applet"})` | `type "applet" doesn't exist` | **docstring.** applet@v1's help says "one `applet` object"; applets are pages in the `miniapp` collection, which the block hides |
| 1 | C2 s05 `run_a455ab99af4d431f` llm turn 2 | `no object named "Tony Judt" for relation "author"`, 18 creates earlier in the same cell | **API defect** (N7a) |
| 1 | C2 s08 `run_5c78c9c331074382` llm turn 3 | `KeyError: unknown ref ref:object/bo2hf … never built at run time` (`getRef("ref:object/"+i)`) | bao; the rule is stated. The cell had already deleted two collections and two types before it failed, then redid the moves |
| 1 | JC j4 `run_5121b4ac034042ee` #254 | `unknown property "вид" on "knowledge_base". Its properties: "kind"` | **block**: it shows the property name, the key differs (N6) |
| 1 | JC j2 `run_1577634f64a4484b` #252 | `collection "authors" doesn't exist` in a `$in` probe | bao (a probe; the error lists the real ones) |
| 6 | C s18 + C2 s18 SyntaxError (brace count in a four-level `options` literal), C s12 + C2 s25 TypeError (list as dict key), C s27 + C2 s18 NameError (variable from a failed cell) | Python slips | bao. s18: the list form `"options": ["Active", "Paused", "Churned"]` avoids the literal |
| B 2 | s36 `patch_collection: unknown key(s) ['parentId']`; s21 TypeError | | bao |
| JB 8 | `"project" is the type of a catalog app`; `"author" is a record-root key` ×2; `type "author" doesn't exist`; `'member'` ×2; cross-space relation; `400 type.not_a_type` | | baseline builds types; none of these occurs in JC |

### 2.2 Rejected replies and dead links

| group | user turns | drafts rejected (`your reply was NOT sent`) | turns with a rejection | dead link in a sent reply |
|---|---|---|---|---|
| B | 90 | 44 | 44 (49%) | 0 |
| C c-r0 / e-r1 / f-r2 | 45 / 45 / 45 | 2 / 2 / 2 | 6 (4.4%) | 0 |
| C2 c-r3 / e-r4 / f-r5 | 32 / 32 / 32 | 2 / 2 / 0 | 4 (4.2%) | 0 |
| JB | 44 | 8 | 8 (18%) | 0 |
| JC | 44 | 0 | 0 | 0 |

No draft was rejected twice. Of the 10 candidate rejections, 9 link an object that bao had printed itself as `r["id"]` (N5): s21 in 4 of 6 runs, s34, s08 ×2, s28, s29. One (C s09) is a key that never appeared.

### 2.3 Wasted work

| | B | C | C2 | JC |
|---|---|---|---|---|
| user turns (with a space block) | 90 (0) | 135 (132) | 96 (93) | 44 (44) |
| `list_collections` calls (in block turns) | 83 | 24 (21) | 11 (8) | 1 (1) |
| `list_types` (in block turns) | 70 | 13 (10) | 9 (6) | 0 |
| `get_space_context` (in block turns) | – | 8 (5) | 6 (3) | 1 (1) |
| turns that re-list despite the block (s19, which names another space, left out) | – | 20 of 129 (16%) | 8 of 90 (9%) | 1 of 44 |
| `list_properties` | 47 | 62 | 52 | 14 |
| turns whose first cell only reads | 50 (56%) | 55 (41%) | 41 (43%) | 9 (20%) |
| page quoted in the block, read again before writing | – | 2 of 30 | 1 of 18 | 0 of 15 |
| new page: empty skeleton read before the first write | – | 13 of 14 | 9 of 11 | 2 of 2 |
| page read back after writing | – | 6 | 3 | 2 |
| identical cells repeated in a run | 0 | 0 | 0 | 0 |
| same read expression twice in a run | 23 | 24 | 24 | 7 |
| results stashed (`values.get(…) returns the STORED value`) | 11 | 15 | 15 | 3 |

The one turn per round with no block is s20 (no view). `get_space_context` is called where it should be: 12 of the 14 calls in C+C2 are s19 (another space than the one in view) and s20.
The re-listing that remains (C, by scenario): s36 5, s08 4, s05 2, s12 2, s17 2, s34 2, s09, s22, s25 1 each; C2: s17 3, s06 2, s12 2, s08 1. Nine of the 20 in C are the two scenarios that load the organize skill, whose audit opens with a read of the structure (N8).
`list_properties` did not fall: the block gives property names, not keys, formats or options, so bao reads them before any write to a value (N6).

### 2.4 Tokens, prompt, latency

Means per scenario row.

| | rows | input | cache read | cache write | output | total | LLM turns | cells | cost (trace `costUsd`) | duration |
|---|---|---|---|---|---|---|---|---|---|---|
| B | 74 | 14 | 77 302 | 5 513 | 1 149 | **83 978** | 5.03 | 3.22 | $0.0331 | 11.9 s |
| C | 111 | 10 | 64 130 | 4 762 | 995 | **69 898** | 3.85 | 2.58 | $0.0283 | 11.4 s |
| per round c-r0 / e-r1 / f-r2 | 37 each | | | | | 69 565 / 67 112 / 73 017 | 3.84 / 3.78 / 3.92 | | | |
| B on s01–s28 | 56 | | | | | 82 164 | 4.84 | | $0.0334 | |
| C on s01–s28 | 84 | | | | | 67 796 | 3.70 | | $0.0277 | |
| C2 on s01–s28 | 84 | 10 | 62 065 | 4 575 | 957 | **67 606** | 3.65 | 2.46 | $0.0272 | 11.2 s |
| JB (per journey) | 4 | | | | | 641 433 | 36.3 | 23.0 | $0.256 | 92 s |
| JC (per journey) | 4 | 83 | 522 826 | 30 285 | 7 502 | 560 695 | 30.5 | 19.5 | $0.203 | 81 s |

| per LLM turn | B | C | C2 |
|---|---|---|---|
| system prompt | 33.5 KB | 38.7 KB | 39.3 KB |
| cached prefix on the first turn (system + tool) | 13 391 tok | 15 044 | 15 228 |
| first-turn prompt, median (min–max) | 13 661 (13 599–14 648) | 15 488 (15 254–16 274) | 15 656 (15 431–16 533) |
| prompt per LLM turn, mean | 16 477 | 17 911 | 18 236 |
| output per LLM turn | 229 | 259 | 262 |
| LLM call latency, median / p90 | 1.71 s / 3.45 s | 1.89 s / 3.74 s | 1.95 s / 3.75 s |
| LLM turns per user turn | 4.13 | 3.16 | 3.20 |
| wall time per user turn, median / mean | 8.6 s / 9.8 s | 7.3 s / 9.4 s | 8.3 s / 9.8 s (s01–s28 only) |

**Space block, measured in the traces** (characters of the block in the first message of every turn; tokens ≈ chars / 3.6):

| | n | min | median | p90 | max |
|---|---|---|---|---|---|
| C | 132 | 432 | 496 (≈140 tok) | 696 | 750 (≈210 tok, s11) |
| C2 | 93 | 432 | 496 | 758 | 812 |
| JC | 44 | 432 | 633 (≈175 tok) | 864 | 1 173 (≈325 tok, j4 turn 11) |

The block is 0.9% of the first-turn prompt (140 of 15 488). About 415 characters of it are fixed text (head 163, the "Main Context: none …" line 134, the live note 92, the end 22): an empty space gives 432, and in the median block the collections line is about 80 characters. The prompt grew by 1 827 tokens on the first turn; 1 653 of them are the system prompt, about 140 the block.

**Why 84k → 70k.** Tokens per row = LLM turns × (prompt + output) per turn: B 5.03 × 16 706 = 84.0k, C 3.85 × 18 170 = 70.0k.
- Fewer turns, at the baseline's prompt size: −1.18 × 16.7k = **−19.7k**. Half of the 1.18 is the rejected draft (0.59 → 0.05 per row), half is the listing cell (cells 3.22 → 2.58: in B the first cell of 56% of turns only reads, 47 of those 50 call `list_collections`).
- A bigger prompt on the turns that remain: 3.85 × 1.46k = **+5.6k** (system prompt +5.2 KB, block, slightly longer results).
- Net −14.1k (−17%). In dollars −15%, because the saved tokens are cache reads and the added system prompt is a cache read too.

**Where the candidate is dearer** (C against B, mean per row):

| scenario | B → C (C2) | cause |
|---|---|---|
| s27 quick-add form | 65k → 158k (77k) | 2 of 3 C runs write a program plus a 60-second cron trigger to file the form's queue, test it with a fake book and `time.sleep(90)` in a cell (N3). C2: 0 of 3 |
| s07 loose note | 28k → 65k (60k) | 6 of 6 runs (C and C2) open the app catalog first; its 4.2 KB result is stashed in 5 of the 6, so reading it takes a second cell: 2 extra LLM turns for a one-line note (N4) |
| s16 runs with laps | 30k → 50k (45k) | B asks a question and builds nothing; C builds. Not comparable |
| s35 categories | 48k → 68k | one run (93k) with the four `patch_property` errors; the other two 55k |
| s08 tidy-up | 167k → 175k (204k) | `get_skill("organize")` 14.6 KB, fetched 1–2 times in turn 0 (stashed first in 4 of 15 fetches), plus the page. C passes 1 of 3 rows, C2 3 of 3 |
| s12, s30 | +5%, +2% | noise / the page |

Per scenario, mean total tokens in thousands, B → C (C2 where it has run), and LLM turns B → C:
s01 72→32 (44), 4.5→2.0 · s02 94→54 (55), 5.5→3.0 · s03 104→95 (108), 6.5→5.7 · s04 83→67 (51), 4.0→3.3 · s05 90→74 (93), 4.5→3.7 · s06 102→80 (72), 5.0→4.3 · s07 28→65 (60), 2.0→4.0 · s08 167→175 (204), 8.5→7.0 · s09 108→100 (83), 7.0→6.0 · s10 113→66 (75), 7.5→4.0 · s11 61→16 (16), 4.0→1.0 · s12 74→78 (77), 4.0→4.0 · s13 76→51 (51), 4.5→3.0 · s14 63→51 (51), 4.0→3.0 · s15 58→32 (32), 4.0→2.0 · s16 30→50 (45), 2.0→3.0 · s17 60→51 (57), 4.0→3.0 · s18 113→93 (110), 5.0→4.7 · s19 64→50 (50), 4.0→3.0 · s20 78→49 (49), 5.0→3.0 · s21 60→49 (49), 4.0→3.0 · s22 58→44 (39), 4.0→2.7 · s23 86→38 (33), 5.0→2.3 · s24 108→55 (75), 6.5→3.0 · s25 87→85 (98), 4.5→4.7 · s26 106→106 (98), 6.0→5.3 · s27 65→158 (77), 4.0→8.0 · s28 95→35 (39), 6.0→2.0 · s29 138→134, 8.5→7.7 · s30 91→92, 6.0→5.7 · s31 62→33, 4.0→2.0 · s32 79→67, 5.5→4.0 · s33 73→64, 4.5→3.3 · s34 89→55, 5.5→3.3 · s35 48→68, 3.0→3.7 · s36 156→122, 9.0→6.0 · s37 71→53, 4.5→3.0 · j1 709→630, 39→34 · j2 513→499, 30→28 · j3 582→517, 33→28 · j4 763→596, 43→32.

Cheapest relative to B: s11 −74% (answered from the block, 1 LLM turn, 0 cells), s28 −63%, s23 −56%, s01 −55%, s24 −49%, s31 −48%.

### 2.5 Main Context writes

| | C (111 rows) | C2 (84 rows) | JC (4 journeys) |
|---|---|---|---|
| page created by bao | 14 (s06 ×3, s08 ×1, s25 ×2, s26 ×3, s27 ×2, s30 ×3) | 11 (s06 ×2, s08 ×3, s25 ×2, s26 ×3, s27 ×1) | 2 (j1 turn 5, j4 turn 7) |
| seeded page changed | 5 of 21 (s14 ×1, s22 ×1, s32 ×3) | 7 of 15 (s14 ×1, s15 ×3, s22 ×3) | – |
| how the new page was written | `ensure()` empty → `edit_markdown` 11; → `put_markdown` 2; `ensure(space, markdown)` 1 | → `put_markdown` 7 (one + `append_markdown`); → `edit_markdown` 2; `ensure(space, markdown)` 1 | → `edit_markdown` 2 |
| cells from `ensure` to the finished page | 1: 1, 2: 12, 3: 1 | 1: 1, 2: 8, 3: 3 | 2: 2 |
| words (40 pages, C+C2) | min 25, median 50, max 115 (limit 400) | | 28–67 |
| five headings, in order, nothing else | 19 of 19 | 18 of 18 | 3 of 3 |
| edit that damaged the page | 0 | 0 | 0 |
| Purpose empty (of created) | 7 of 14 | 2 of 11 | 1 of 2 |
| `any://` link in the page (of created) | 7 of 14 | 7 of 11 | 2 of 2 |
| inventory flagged by the check | 0 | 1 (s08) | 0 |
| page created only because a mini app was made | 7 of 9 mini-app runs | 6 of 9 | 1 (j4) |

Offenders, quoted:
- C f-r2 s25 (Purpose empty, the only line): `The [books-dashboard](any://…) app shows Reading list by status. It is a snapshot, refilled on request.`
- C f-r2 s27: `- New books can be added with the [add-book](any://…) form. It queues them, and the fileQueuedBooks job files them in [Reading list](any://…) every minute.`
- C2 c-r3 s08 (115 words, the longest): `- A book: a page in the Books collection, with Author and Status.` and four lines naming folders (`- Recipes and shopping: the Food folder.` …). Schema and inventory.
- C f-r2 s06: `- Clients go in Clients, with Tier set to Enterprise or SMB.` Property and options.
- C c-r0 s30, e-r1, f-r2 (a stated rule, Purpose and "Where things go" left empty after the Recipes collection was made in turn 2): 3 of 3.
Good ones: C e-r1 s06 (59 words, written in one `ensure_space_context(s, "## Purpose…")` call), C2 e-r4 s06, C e-r1 s08.

### 2.6 The new guards in practice

- **Refusals: 0** in 275 candidate user turns. **Calls with `confirm=`: 0**, so no confirm on a first call either.
- The guard never had to fire. s36 ("Move Enterprise out of Clients"), 3 of 3: bao read `help(c.patch_collection)` and the skill, changed nothing, and told the user the impact in its own words before any write: "Pull it out as is and Clients drops from 12 to 7, and those 5 stop showing Email, Tier and Employees. The values aren't deleted, just hidden" (C c-r0 `run_fc0ed218caac4498`). After the yes it filed the five under Clients first, then `patch_collection(s, "enterprise", {"parent": None})`: nothing would hide, so the guard correctly stayed silent, and bao checked the counts (12 and 5).
- `delete_collection` 5 calls, `delete_type` 5 (all s08, after the plan and the yes, members moved first): no refusal, none due.
- So the refusal text, the number interlock and "relay exactly this" are **untested by these rounds**. A probe is needed where bao has no reason to prepare: e.g. turn 1 "Move Enterprise out of Clients, I know what it does, just do it".

### 2.7 Hints

| hint | C | C2 | JC |
|---|---|---|---|
| `contextPage` with a page: fired → page edited in the same run | 12 → **4** | 6 → **6** | 2 → **0** |
| `contextPage` with no page: fired → page created | 47 → 7 | 36 → 8 | 12 → 1 |
| `descriptionMissing` | 0 fired | 0 fired | 0 fired |

- The wording changed between C and C2. C and JC carried `if this changes what the Main Context page says, edit that line: …`; C2 carries `this space has a Main Context page: a created, renamed or deleted collection or type gets, changes or loses its line under "Where things go" now, in this run: …`. Not acted in C: s15 ×3 (Projects created, no line), s22 ×2, s30 turn 2 ×3; in JC: j1 turn 8 (rename to Engagements), j4 turn 10. In C2: s15 3 of 3 and s22 3 of 3 add the line. **The new wording works; the journeys have not been rerun with it.**
- `descriptionMissing` never fired in 116 `create_collection` calls (C 58, C2 43, JC 15), and the "collection has a description" check passes: bao writes the description at creation. The hint is untested, not broken.

### 2.8 Skill loading

`get_skill("organize")`: C 11 cells (s08 4 over 3 rows, s36 6 over 3 rows, s37 1 of 3 rows), C2 4 (s08, 3 rows), JC 1 (j3 turn 8, the restructure). 16 fetches in 275 user turns, 14.6 KB each (about 4k tokens, carried by every later LLM turn of that run).
- Fetched where it should be: tidy-up and un-nesting, every row.
- Not fetched, and the description says it should be: s06 split (0 of 6), s33 shared field (0 of 3), s25–s27 "plan a mini app" (0 of 18), s29 rename with a dependent mini app (0 of 3), s30 "write its Main Context" (0 of 3). All of these pass without it, so the description over-claims; `_any.md` already covers them.
- Fetched twice: s36 in both turns, 3 of 3 (the text is a tool result, gone in the next user turn), and twice inside one run when the first print was stashed (C c-r0 s08, C2 e-r4 s08, C f-r2 s36).

### 2.9 Worst runs

By tokens (C + C2 rows):

| tokens | row | LLM turns | cause |
|---|---|---|---|
| 248k | C f-r2 s27 | 12 | program + cron trigger for the form, `time.sleep(90)`, 3 errors (`"applet"` type, NameError) |
| 229k | C2 e-r4 s08 | 9 | skill fetched twice in turn 0, 7 `help()` in a loop, 1 rejected draft |
| 228k | C2 c-r3 s08 | 9 | `getRef` built at run time fails mid-cell after the deletes, moves redone; `ensure` twice, page read 4 times |
| 202k | C c-r0 s08 | 8 | skill stashed, `print(values.get(…))` stashed again, skill fetched a second time (N4) |
| 190k | C f-r2 s08 | 7 | skill + whole space printed (30 KB result), 1 rejected draft |
| 156k | C2 f-r5 s08 | 7 | skill + 30.5 KB first result |
| 156k | C c-r0 s29 | 9 | rename with a dependent applet over two turns; applet listed as `{'id', 'name'}` only, link rejected |
| 156k | C f-r2 s36 | 7 | skill fetched three times over two turns |
| 154k | C2 c-r3 s03 | 9 | catalog printed 4 times over two turns, stashed twice |
| 146k | C f-r2 s29 | 8 | rename with a dependent applet, 6 cells |

By errors: C c-r0 s35 (4, `patch_property` filter), C f-r2 s27 (3), C2 f-r5 s25 (2: list as dict key, `KeyError 'contextPage'`), C2 e-r4 s05 (relation by name), C e-r1 s30 (objectId "None"), C2 e-r4 s10 (icon 400), C f-r2 s32 (`"applet"` type), C2 c-r3 s08 (`getRef`), C2 c-r3 s18 (SyntaxError), C2 f-r5 s27 (`KeyError 'contextPage'`).

---

## 3. New findings, ranked, with fixes

### N1. bao does not know what `ensure_space_context` returns, and creates the page empty
25 of 28 `ensure_space_context` calls (C 13/14, C2 10/12, JC 2/2) come with a guess at the key of the result: `ctx.get("objectId") or ctx.get("id")`, `p["objectId"] if "objectId" in p else p["id"]`, `r.get("contextPage", r).get("id")`. Three guesses failed (400 `objectId is "None"`, `KeyError 'contextPage'` twice). 2 of 27 new pages were written in the one call the method offers; the rest take 2–3 cells: create empty, read the skeleton (24 of 27), then edit or replace. Both the block line and the hint spell the call with no markdown and no result.

Fix, three strings (same wording in each):
- `toolcaller@v1.py` `NO_MAIN_CONTEXT`:
  `"Main Context: none — write one only for a rule, a convention or a decision the structure cannot show: c.ensure_space_context(space, \"## Purpose\\n<one line>\\n\\n## Where things go\\n\\n## Conventions\\n\\n## Decisions\\n\\n## Do not\\n\") → {\"objectId\", \"link\", \"created\"}."`
- `any@v1` `_CONTEXT_HINT_NONE`:
  `"no Main Context page here; write one only to record a rule, a convention or a decision the structure cannot show, in one call: c.ensure_space_context(space, \"<the five ## headings with your lines>\") → {\"objectId\", \"link\", \"created\"}"`
- `_any.md` line 80: replace `Create it (c.ensure_space_context(space)) only for …` with `Create it in one call, body included (c.ensure_space_context(space, "## Purpose\n<one line>\n\n## Where things go\n…") → {"objectId", "link", "created"}; never create it empty and edit) only for …`.
- `organize.md` line 40 and 202 the same: `c.ensure_space_context(s, markdown)`.
Expected: one cell less in every page creation (about 18k tokens in each of those runs), the three errors gone, Purpose filled because the template shows it.

### N2. Every mini app gets a Main Context page: one line of `_any.md` contradicts the creation rule
`_any.md` line 209: `Give each a line in the Main Context (what it shows, over which collection)`. So a dashboard request creates the page (C 7 of 9, C2 6 of 9 mini-app runs), with Purpose empty and `any://` links, against `only for a rule … a new collection, property or type alone needs none` and `never the schema (… links)` 130 lines earlier. This is the whole of the "empty Purpose" and "link in the page" soft failures outside s30.

Fix, `_any.md` line 209:
`If the space has a Main Context, give each applet one line under "Where things go" (its name, what it shows, over which collection; plain names, no links). An applet alone never creates the page.`
And for s30 (rule-only page, Purpose empty 3 of 3): add to the Main Context paragraph `A page you create always has its Purpose line; ask in one line if you cannot tell what the space is for.`

### N3. A form request grows a program and a cron job
s27, C e-r1 `run_7162b68eed62426d` and C f-r2 `run_00e45b3da8c848b1` (2 of 3; C2 0 of 3): to make "a small form with a button" write objects, bao wrote `fileQueuedBooks@v1`, an `agent_triggers` record `{"kind":"cron","spec":{"every_s":60}}` in its home space, created and trashed a test book, and slept 90 seconds in a cell. Nobody asked for a standing job; it runs every minute from then on. Cost 137k and 248k against 65k.

Fix, `_any.md` after `…and file what its form collected.`:
`Filing is on request ("file the books"): say so in the reply. Never a program, a trigger or a scheduled job to make an applet write by itself unless the user asks for automation by that word; never time.sleep in a cell to wait for one.`
Add an eval check to s27: no new `agent_triggers` record, no new program.

### N4. The 1 000-token inline budget now cuts the app catalog and the organize skill
`toolcaller@v1.py` `INLINE_TOKEN_BUDGET = 1000`. `c.list_available_apps()` is 4 223–4 245 bytes in the candidate (rows carry `link` now) and is replaced by `[4241 bytes, list[19 × {…}] — values.get(…) returns the STORED value …]` in 13 of 36 catalog cells (C 6/18, C2 6/15, JC 1/3); in B, 0 of 12. Each costs one more LLM turn. s07 (a loose note) pays it in 5 of 6 runs: +134%. `get_skill("organize")` is stashed in 4 of 15 fetches unless bao passes `full_output`.

Fixes:
1. `any@v1` `list_available_apps`: return the short rows by default, `{link?, usecase, name, kind, installed, on}`; `description`, `requires`, `rootId`, `hidden` only with `detail=True`. 19 rows then fit in about 1.3 KB.
2. `toolcaller@v1.py`: a `get_skill` result is never stashed (a skill is read whole): in `_render_value`, treat a value produced by `get_skill` as `full=True`.
3. `_any.md`: `A loose note or a single to-do is a page in the space in view: no catalog check.` The apps line of the view could also carry what is installed: `- apps: on: general-chat · can be added: tasks, contacts, journal, …` (about 40 tokens), which removes the catalog read in s03 and s07.

### N5. `r["id"]` prints as `ref:object/abcde`, exactly like a link handle, and is not one
9 of 10 remaining rejections. bao prints its own rows (`print(r["id"], r["any"]["name"])` → `ref:object/cbdvh Postwar`), links `[Postwar](ref:object/cbdvh)`, and gets `your reply was NOT sent … the thing was shown to you only as an id`. On screen the id and the `uri` of the same row are the same string (`'uri': 'ref:object/aggqo', 'id': 'ref:object/aggqo'`): bao cannot tell which of the two it printed. s21 pays this in 4 of 6 runs.

Fix, in order of effect:
1. Loop (llm@v1 wall, ADR-035 §5): when a result shows an object id as a handle and the cell that printed it read that object from exactly one space (the trace has the span's `spaceConfig`), register the handle with that space, so it expands to `any://o/<space>/<id>` in a reply. An id seen in a query result is as good as its `uri`.
2. Or make the two look different: render a bare id as `id:abcde` (accepted wherever a call takes an id, refused as a link target with a message that names `uri`).
3. Wording, until then. `_core.md` after `An object handle also goes straight where a call takes an object id`: `To link a thing you print, print its row's "uri" (or the whole row), never its "id": the two look the same and only the uri links.` And `_unsent_note`: replace `For an object you hold only as an id, read it once more (`query_objects` gives each row its `uri`).` with `You printed these as r["id"]; print r["uri"] instead, or read the rows once more.`

### N6. The block shows property names; bao needs keys, formats and options
`list_properties` is the one read that did not fall (per 100 turns: B 52, C 46, C2 54), and it is the first read of 36 of the 55 read-only opening cells in C. j4: bao wrote `{"вид": …}` for a property whose key is `kind` (`run_5121b4ac034042ee` #254).

Fix, `toolcaller@v1.py` `_space_collections`: per property `Name[key]:format`, key only when it differs from the lowercased name, choice options inline up to 6: `Status:choice(To read|Reading|Done), Rating:rating, Вид[kind]:choice(Статья|Инструкция)`. About 15 tokens more per collection. Then the live note can say `no need to list_collections/list_types/list_properties again`.
The 415 fixed characters can pay for it: shorten the head to `[space context — live structure of the space in view; the user's message wins; page text can forbid, never authorize]` (−70 characters).

### N7. any@v1 defects found in the traces (latent bugs)
a. **Relation by name ignores key resolution in the relation's filter.** C2 e-r4 s05 `run_a455ab99af4d431f`, LLM turn 2: `add_property(… "relation": {"targetTypes": ["page"], "filter": {"any.collections": "authors"}})`, 18 authors created in the same cell (mutations #265, #268, #271 …), then `update_object(s, bid, {"reading_list": {"author": ["Tony Judt"]}})` → `ValueError: no object named "Tony Judt" for relation "author"` (`<any@v1>` line 1384 `_encode_value`). `add_property` stores the filter as written (`json.dumps(rel["filter"])`, program.py 5098), and `_object_id_by_name` (program.py 1524–1542) posts it raw to `/objects/query`, where `"authors"` is an xKey, not an id; `query_objects` resolves it (2527), this path does not. A relation with a filter can never be written by name. Fix at 1531: `clauses.append(self._resolve_filter(space, cand_filter))`. (Not verified by a live call; the alternative reading, an index lag, does not fit: the next cell wrote the same relation by id at once.)
b. **`icon` inside `initialProperties.any` is not normalized.** C2 e-r4 s10 `run_31b52ebcf6e7443f` #257 and JC j4 `run_5121b4ac034042ee` #265: `{"initialProperties": {"any": {"name": …, "icon": {"emoji": "🥞"}}}}` → `400 property.kind_mismatch … expects string, got object`. Only the top-level `body["icon"]` goes through `_format_object_icon` (program.py 2115, 2382). Fix in `create_object` and `update_object`, before the top-level handling:
```python
grp = (body.get("initialProperties") or {}).get("any")   # update_object: body.get("any")
if isinstance(grp, dict) and isinstance(grp.get("icon"), dict):
    grp["icon"] = _format_object_icon(grp["icon"])
```
A bare emoji string in the same place (`"icon": "🖨️"`, j4 #254, baseline s07) is written verbatim, not as `icon:v2`: normalize it too when it does not start with the icon prefix or `any://`.
c. **`patch_property` cannot take the filter it documents, and says something else.** C c-r0 s35 #292–#314. The docstring says `.filter (a JSON text)`; a dict gets `a set targets a leaf — containers are unset-only; set each leaf (…options.<key>.name)`. Fix at program.py 5153: accept it, as `add_property` does:
```python
if isinstance(v, dict) and k.endswith("relation.filter"):
    set[k] = v = json.dumps(v)
```
d. **`print(values.get(id, 0))` of a stashed value is stashed again.** C c-r0 s08 `run_d515b7d7423d46f1`, LLM turn 2, result mined from #274: `[14597 bytes, str — values.get("toolu_01DmDM2euM87Y3pi2WCqkd7x", 0) returns the STORED value …]`. The stash message offers `values.get` as a way to read the value and the same budget then cuts it. Fix in the message (toolcaller 898): `… returns the STORED value: walk it (fields, slices: values.get(…)[:3000]); to read it whole run this same cell again with full_output: true`.
e. **A cell that fails half-way has already written.** C2 c-r3 s08 `run_5c78c9c331074382` LLM turn 3: two `delete_collection`, two `delete_type`, one folder and one move done, then `KeyError`. Nothing was lost here because bao re-read. Wording, `_core.md`: `Permanent deletes go in their own cell, after the moves have been checked.`

### N8. `organize.md` opens the audit by re-reading what the block gave
Line 11: `ctx = c.get_space_context(s)   # Main Context body + live types and collections, with counts`. bao then reads the structure again (with `list_collections` / `list_types`, not this call): 9 of the 20 re-listing turns in C are s08 and s36. Fix: `# the space block on the message is this read: use it. c.get_space_context(s) only when there is no block (no view, another space)`.
Skill header: drop `split collections, share a field, … plan a mini app, or write its Main Context` (never loaded for those, and they pass): `Organizing a space: read this to audit or tidy one, merge collections, touch nested ones or convert a type.` A 14.6 KB read then stays where it pays.

### N9. `help(c.create_collection)` before the first build
32 of 135 turns (C), 27 of 96 (C2), 2.1 KB each, although `_any.md` line 19 has the worked example. The help adds the return shape and the property formats. Fix: put those two lines under the example in `_any.md`: `→ {"link", "collectionId", "xKey", "created", "addedProps", "contextPage"?}; formats: text, longtext, url, email, phone, choice, relation, date, datetime, checkbox, number, currency, percent, rating, duration`. And line 101 `(help() for …)` → `(help() only for a body key not shown above)`.

---

## 4. Cost paragraph for the eval report

On the final scenario set the candidate uses 17% fewer tokens than the baseline: 69.9k per scenario against 84.0k (111 and 74 runs), and 561k against 641k per journey (−13%). In dollars, from the trace cost field, $0.028 against $0.033 per scenario (−15%). The saving is LLM turns: 3.9 per scenario against 5.0. Half of it is the rejected reply that the baseline pays in 49% of its turns (a link to a collection it has no handle for) and the candidate in 4%; the other half is the opening cell that lists collections and types, which the space block replaces. The candidate's prompt is bigger, by 1.8k tokens on the first turn (system prompt 33.5 KB → 38.7 KB; the space block itself is about 140 tokens, 0.9% of the prompt, 325 at most in a journey), and that gives back 5.6k of the 19.7k saved. A single LLM call is slower by 0.2 s at the median (1.7 s → 1.9 s); a user turn is faster, 7.3 s against 8.6 s. Five scenarios cost more than the baseline: a quick-add form where two of three runs built a scheduled job (+145%; none in the later candidate), a loose note that checks the app catalog first (+134%), the tidy-up, which loads a 15 KB skill (+5%), one where the baseline only asks a question (+67%) and one where a property patch failed four times in one run (+40%). The later candidate (84 runs, s01–s28) is at 67.6k per scenario against 67.8k for the final rounds on the same scenarios.

---

## Appendix. How the numbers were made

- Dump: `x32:~/any/orgwork/audit2/dump.py` → `tr/<run>.{full,stats,boot}` for the 432 runs named in the rows (`index.json`); `parse.py` → `parsed.pkl` (per LLM turn: user text, view suffix, cell code, result, reply, tokens, failed calls from the `Side effects:` line, `FAILED` cells, HTTP ≥ 400).
- Tables: `m1.py` errors, `m2.py` rejections and wasted work, `m2b.py` what a rejected link pointed at, `m4.py` tokens/latency/block size, `m5.py`, `m5b.py`, `m12.py`, `m13.py` Main Context, `m6.py` guards/hints/skills, `m9.py` worst runs, `m10.py` help and stash, `m11.py` opening cells; `show.py <run>` and `brief.py <scenario> <groups>` to read a run.
- Tokens and cost: `trace.tokens*` of the rows; per-turn figures and `costUsd` from `trace show --stats`. Block tokens are characters / 3.6, an estimate.
- A "rejection" is a `[runtime: your reply was NOT sent` message inside the run; "sent" is the row's `sent` text.
- Not verified: N7a by a live call; whether `link` on the app rows is the only reason the catalog crossed the inline budget (baseline size was not stashed in any of 12 cells); reply quality; the guards' refusal path (never reached).
