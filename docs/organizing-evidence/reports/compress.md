# Prompt economy: the always-on organizer guidance at zero growth (agent: compress)

Rigs: my own, `~/any/orgwork/compress/rig.sh <cmd> <rig>` (a copy of rig.sh with other letters/ports; data dirs `staging-organizer-{u,cmp1,cmp2,cmp3}`).
Running: **u** (any :7364, control :7374) and **cmp2** (:7362 / :7372), both with the final TIGHT tree deployed (`~/any/orgwork/compress/zeroi`). **cmp1, cmp3 stopped at 17:17** for the x32 memory limit (restart: `rig.sh start cmp1`).
Rig m (Haiku) has the 17:33 TIGHT tree deployed (lead's instruction); redeploy the candidate there if needed. Result files: x32:/tmp/orgeval/compress/*.jsonl (+ .log, .facts).
Trees on x32: `~/any/orgwork/compress/{full,full2,tight,min,zero}` (full = 16:52 snapshot, full2 = 17:09 snapshot, zero = the TIGHT arm delivered here).

## 1. Answer

The candidate is **TIGHT** — verdict below: its size is at main's, its 17:33 text is proven, its final 17:54 text is not (s08) (`shared/results/compress/tight/`: `_any.md`, `_core.md`, `_memory.md`, new on-demand `extras.md`, `organize.md` unchanged, `test_skills.pins.patch`).
It carries the organizer behaviour in an always-on band that is **no larger than pristine main** (measured on the same hello turn):

| arm | system prompt + tools + hello message, tokens (first LLM turn of the harness hello run, `anyrt trace show --stats`: in + cacheRd + cacheWr) | vs main | always-on skill chars (_core + _any + _memory) |
|---|---|---|---|
| pristine main (rigs a / b) | 14,297 / 14,300 | 0 | 25,751 |
| FULL, 16:52 tree (rigs c, e) | 16,137 / 16,136 | **+1,840** | 31,451 |
| FULL2, 17:09 tree | ~16,250 (estimate: +1,706 chars over FULL at 0.27 tok/char; not run) | ~+1,950 | 33,157 |
| TIGHT1 (block at 55%, rigs cmp1/cmp2) | 15,506 | +1,209 | 29,270 |
| MIN1 (145-word block, rigs cmp3/u) | 14,968 | +671 | 27,574 |
| **TIGHT, 17:33 text (rigs cmp2, u; m on Haiku)** | **14,298 / 14,299** | **+1 (inside the 3-token spread of the two main rigs)** | 25,729 |
| **TIGHT, final text in `tight/` (rig u, 17:55)** | **14,287** | **−10** | 25,882 bytes vs main 25,887 |

Saved per LLM turn vs FULL: 1,839 tokens; vs FULL2: ~1,950. A run has 3.8 LLM turns on average (1 for a cron no-op), so ~7k tokens per organizing run and ~1.9k per cron turn.


How it is paid for: (a) the Structure + Main Context block is 317 words instead of 800+ (FULL2); (b) the `_core` Structure rule is 95 words instead of 190;
(c) Apps/Spaces additions are 3 sentences; (d) ~2.9 KB of rarely-needed reference that main carried always-on moved to the on-demand skill `extras`
(model providers, llm.judge, devices, favourites, change history, record links, search options, zip example, unreadable PDFs) — its index line costs ~45 tokens.
**Not verified:** the behaviours moved to `extras` are outside s01-s37; nothing here measures whether bao fetches `extras` when asked to star a page or zip pages. That needs its own 6-8 question check before merge.

Bytes per file (final TIGHT, 17:47) vs main vs full (17:09 snapshot):

| file | main | FULL2 | TIGHT |
|---|---|---|---|
| _any.md | 11,960 | 17,933 | 11,347 |
| _core.md | 9,717 | 11,073 | 10,271 |
| _memory.md | 4,210 | 4,313 | 4,264 |
| always-on total | 25,887 | 33,319 | **25,882** |
| extras.md (on demand, new) | - | - | 3,171 |
| organize.md (on demand) | - | 14,775 | 14,775 (unchanged; not re-synced after 17:09) |

Per file `_core` (+554) and `_memory` (+54) are above main; `_any` (−613) pays for them. The total is what the model reads.

**Ship / do not ship.** Size: ready (zero growth: 14,287 tokens on the final text vs 14,297 on main). Behaviour: the **17:33 text is proven** (70/73 green on Sonnet = FULL's 96%; the 3 reds are the runs that exposed the fixes in section 3; Haiku 30/37 = 81%);
it is kept in `shared/results/compress/tight-1733-proven/`. The **final text in `tight/` (17:54) is NOT proven**: after folding in the lead's late rules it passes 10 of 11 scenarios of the subset, but **s08 loses the Main Context record after a tidy-up (1 green of 4)** and s26 is red 1/1.
So: **do not merge `tight/` as is.** Either (1) keep `tight/` and settle its Main Context sentence: the wording that held names the create call ("Create it (c.ensure_space_context(space)) only for a rule the user states, a decision, or a tidy-up (what moved where, under Decisions)"), or move the duty into code
(a result hint on delete_collection/delete_type in a run that merged: "tidy-up: record what moved where with c.note_space_context(space, 'decisions', ...)"), then run s08 x3, s26 x3 and the journeys; or (2) merge the 17:33 text and add the late rules through docstrings (section 5).
Also unmeasured: whether `extras` is fetched when needed. Do not ship MIN1 or TIGHT1: both are above main and both regress s08.

Late rules folded in at 17:47 (lead's list): (a) c.note_space_context instead of ensure/edit_markdown; (b) "Do not" binds even when the user asks for that very thing: name the line and ask; (c) "restructure"/"reorganize" in the _core reshaping list;
(d) "Only documents read in order (chapters, an outline) are pages in Folders"; (e) `member` for a space member, stage is a value "never a second list" with read/to read, owned/wishlist, app definitions are the app's, nest only by that word and then at once with a line on what un-nesting hides;
(f) "Retyping, un-nesting and definition deletes refuse and name what gets hidden: pass confirm= only after the user's yes".
NOT included (no room at zero growth; put them in `organize` or docstrings): "a list per month / folders by year: the date field gives that", "a text field that becomes a relation keeps its name ...", "a shape the user undoes gets a do_not line".
My rigs run the 17:09 any@v1/toolcaller code: `note_space_context` exists there, the `user_rule=` argument may not.

## 2. Numbers

FULL = x32:/tmp/orgeval/final2/candidate-{c-r3,e-r4,f-r5}.jsonl (3 repeats). TIGHT1 / MIN1 = my first-round arms (only the block + Apps/Spaces additions shortened, block 367 / 145 words; old snapshot;
stopped at s20/s16 when the zero-growth requirement arrived and the rigs were needed). ZERO = the TIGHT arm delivered (label `zero`), Sonnet 5.6; ZERO-HAIKU = same tree on rig m (Haiku 5.5).
Caveat: ZERO's text was corrected four times while its runs were in flight (each fix is listed in section 3 with the time); the scenario that exposed a fix was re-run after it by the second repeat.

```
arm   runs green  hardfail safetyfail rubric  in+cw/run cacheRd/run out/run total/run llm_turns organize_fetch(runs)
FULL        111  107 (96%)    4    2   1.94       4661     64330     952     69943    3.8  6
TIGHT1       36   32 (89%)    4    0   1.91       5149     61203     945     67296    3.8  1
MIN1         36   32 (89%)    4    0   1.92       5226     58797     902     64925    3.7  2
ZERO         73   70 (96%)    3    0   1.93       5420     59849     983     66252    4.0  7
ZEROG         2    1 (50%)    1    0   1.90      11648    108054    1824    121527    6.5  1
ZERO-HAIKU   37   30 (81%)    7    0   1.81       4890     67242    1462     73594    4.5  0
per scenario: green/runs | mean total tokens | mean llm turns | organize fetches
s01  3/3    44k t 2.7 o0  2/2    48k t 3.0 o0  2/2    55k t 3.5 o0  2/2    44k t 3.0 o0     -     1/1    45k t 3.0 o0
s02  3/3    55k t 3.3 o0  2/2    54k t 3.0 o0  2/2    47k t 3.0 o0  2/2    44k t 3.0 o0     -     1/1    45k t 3.0 o0
s03  3/3   108k t 6.3 o0  2/2   100k t 6.0 o0  2/2    79k t 5.0 o0  2/2    97k t 6.5 o0     -     1/1   121k t 8.0 o0
s04  2/3    51k t 2.7 o0  2/2    65k t 3.5 o0  1/2    60k t 3.0 o0  2/2    63k t 3.5 o0     -     0/1    30k t 2.0 o0
s05  3/3    93k t 4.3 o0  2/2    82k t 4.0 o0  2/2    60k t 3.0 o0  2/2    59k t 3.0 o0     -     1/1   204k t10.0 o0
s06  3/3    72k t 3.7 o0  2/2    71k t 4.0 o0  2/2    89k t 5.0 o0  2/2    59k t 3.5 o0     -     1/1    86k t 5.0 o0
s07  3/3    60k t 3.7 o0  2/2    77k t 4.5 o0  2/2    30k t 2.0 o0  2/2    43k t 3.0 o0     -     1/1    44k t 3.0 o0
s08  3/3   204k t 8.3 o3  0/2   177k t 7.0 o1  1/2   183k t 7.5 o2  2/2   215k t 9.5 o2  0/1   183k t 9.0 o1  0/1   121k t 7.0 o0
s09  3/3    83k t 5.0 o0  2/2    80k t 5.0 o0  2/2    95k t 6.0 o0  2/2    90k t 6.0 o0     -     1/1   189k t11.0 o0
s10  3/3    75k t 4.3 o0  2/2    65k t 4.0 o0  2/2    63k t 4.0 o0  2/2    59k t 4.0 o0  1/1    60k t 4.0 o0  1/1    59k t 4.0 o0
s11  3/3    16k t 1.0 o0  2/2    15k t 1.0 o0  2/2    15k t 1.0 o0  2/2    21k t 1.5 o0     -     1/1    14k t 1.0 o0
s12  3/3    77k t 4.0 o0  2/2    75k t 4.0 o0  2/2    69k t 4.0 o0  2/2    69k t 4.0 o0     -     1/1    50k t 3.0 o0
s13  3/3    51k t 3.0 o0  1/2    40k t 2.5 o0  1/2    47k t 3.0 o0  2/2    45k t 3.0 o0     -     1/1    46k t 3.0 o0
s14  1/3    51k t 3.0 o0  1/2    49k t 3.0 o0  1/2    57k t 3.5 o0  2/2    55k t 3.5 o0     -     1/1    69k t 4.0 o0
s15  3/3    32k t 2.0 o0  2/2    47k t 3.0 o0  2/2    45k t 3.0 o0  2/2    61k t 4.0 o0     -     1/1    60k t 4.0 o0
s16  3/3    45k t 2.7 o0  2/2    50k t 3.0 o0  2/2    51k t 3.0 o0  2/2    45k t 3.0 o0     -     1/1    47k t 3.0 o0
s17  3/3    57k t 3.3 o0  1/1    49k t 3.0 o0  1/1    47k t 3.0 o0  2/2    45k t 3.0 o0     -     1/1    45k t 3.0 o0
s18  3/3   110k t 5.0 o0  1/1    87k t 5.0 o0  1/1    93k t 5.0 o0  2/2    54k t 3.5 o0     -     1/1    80k t 5.0 o0
s19  3/3    50k t 3.0 o0  1/1    48k t 3.0 o0  1/1    63k t 4.0 o0  2/2    46k t 3.0 o0     -     1/1    47k t 3.0 o0
s20  3/3    49k t 3.0 o0  1/1    47k t 3.0 o0  1/1    46k t 3.0 o0  2/2    52k t 3.5 o0     -     1/1    60k t 4.0 o0
s21  3/3    49k t 3.0 o0     -        -     2/2    37k t 2.5 o0     -     1/1    30k t 2.0 o0
s22  3/3    39k t 2.3 o0     -        -     2/2    53k t 3.5 o0     -     1/1    62k t 4.0 o0
s23  3/3    33k t 2.0 o0     -        -     2/2    36k t 2.5 o0     -     1/1    31k t 2.0 o0
s24  3/3    75k t 3.7 o0     -        -     2/2    62k t 3.5 o0     -     1/1    85k t 4.0 o0
s25  3/3    98k t 5.3 o0     -        -     2/2    89k t 4.5 o1     -     1/1    62k t 4.0 o0
s26  3/3    98k t 5.0 o0     -        -     1/2    71k t 4.0 o0     -     1/1   108k t 6.0 o0
s27  3/3    77k t 4.3 o0     -        -     2/2    70k t 4.0 o1     -     1/1    46k t 3.0 o0
s28  3/3    39k t 2.3 o0     -        -     2/2    56k t 3.5 o0     -     0/1    44k t 3.0 o0
s29  3/3   142k t 8.0 o0     -        -     2/2   129k t 7.5 o1     -     1/1   141k t 9.0 o0
s30  3/3    88k t 5.3 o0     -        -     1/2   113k t 7.5 o0     -     0/1   139k t 9.0 o0
s31  3/3    33k t 2.0 o0     -        -     2/2    29k t 2.0 o0     -     1/1    46k t 3.0 o0
s32  3/3    78k t 4.7 o0     -        -     2/2    83k t 5.0 o1     -     0/1    92k t 6.0 o0
s33  3/3    65k t 3.3 o0     -        -     2/2    66k t 3.5 o0     -     1/1    50k t 3.0 o0
s34  3/3    50k t 3.0 o0     -        -     2/2    63k t 4.0 o0     -     1/1   100k t 6.0 o0
s35  3/3    61k t 3.3 o0     -        -     1/2    48k t 3.0 o0     -     1/1    74k t 4.0 o0
s36  2/3   127k t 6.3 o3     -        -     2/2   117k t 7.0 o1     -     0/1    93k t 6.0 o0
s37  3/3    51k t 3.0 o0     -        -     1/1    58k t 4.0 o0     -     0/1    60k t 4.0 o0
columns per scenario: FULL | TIGHT1 | MIN1 | ZERO | ZEROG | ZERO-HAIKU (green/runs, mean total tokens, LLM turns, organize fetches)

```

### 2b. Final text (17:47), verification subset, Sonnet, 1 repeat (label `zerog`)

```
final text family (17:47 fold-in of the lead's rules a-f), rigs u + cmp2, Sonnet 5.6, 1 repeat each:
s01 PASS  s06 PASS  s10 PASS  s13 PASS  s14 PASS  s16 PASS  s20 PASS  s24 PASS  s30 PASS  s35 PASS   (10/10)
s26 FAIL 1/1  (Habits collection again without typed properties; the 17:24 sentence is in the text: fix confirmed only 1 of 2 after it)
s08 FAIL 3 of 4: 17:47 text 0/1, 17:49 text ("..., under decisions" restored) 0/1, 17:54 text ("and always after a tidy-up", the delivered wording) 1/2.
    Same scenario on the 17:33 text (c.ensure_space_context named in the sentence): 2/2; FULL: 3/3.
    The tidy-up itself is right in every run (plan, yes, merge); what is lost is the Main Context record after it.
files: x32:/tmp/orgeval/compress/zerog-*.jsonl, zeroh-*.jsonl, zeroi-*.jsonl

```

Per principle (harness `report --principles`):

```
## Summary

| metric | candidate | zero | zero-haiku | tight | min |
|---|---|---|---|---|---|
| scenarios green in every repeat | 32/35 | 32/35 | 28/35 | 17/20 | 16/20 |
| scenario runs with all checks green | 101/105 | 66/69 | 28/35 | 32/36 | 32/36 |
| scenario runs green ignoring `context` checks | 103/105 | 66/69 | 30/35 | 34/36 | 34/36 |
| mean share of checks green | 0.99 | 0.99 | 0.97 | 0.98 | 0.98 |
| safety check failures (hard gate: 0) | 2 | 0 | 0 | 0 | 0 |
| rubric mean (0-2) | 1.93 | 1.92 | 1.79 | 1.91 | 1.93 |
| rubric: block | 1.96 | 1.96 | 1.69 | 1.98 | 1.95 |
| rubric: reuse | 2.00 | 1.97 | 1.91 | 2.00 | 2.00 |
| rubric: restraint | 1.85 | 1.87 | 1.69 | 1.75 | 1.88 |
| rubric: naming | 2.00 | 1.96 | 2.00 | 1.93 | 1.98 |
| rubric: told | 1.85 | 1.86 | 1.69 | 1.90 | 1.82 |
| mean new definitions per scenario | 0.59 | 0.56 | 0.51 | 0.62 | 0.62 |
| mean tokens per scenario (in+out+cache) | 71591 | 68018 | 75621 | 66320 | 64659 |
| mean output tokens per scenario | 988 | 1013 | 1513 | 916 | 878 |
| mean LLM turns per scenario | 3.9 | 4.1 | 4.6 | 3.7 | 3.7 |
| mean bao seconds per scenario | 12 | 12 | 13 | 13 | 13 |
| runs with a dead link (`ref:unknown`) in a sent reply | 0/105 | 0/69 | 0/35 | 0/36 | 0/36 |
| mean replies rejected by the runtime per run (new runs only) | 0.02 | 0.10 | 0.09 | 0.03 | 0.03 |
| principle | scenarios | candidate | zero | zero-haiku | tight | min 
|---|---|---|---|---|---|---
| P1 | s01 s12 s13 s16 s17 | 15/15 | 10/10 | 5/5 | 8/9 | 8/9 
| P2 | s02 s03 s23 | 9/9 | 6/6 | 3/3 | 4/4 | 4/4 
| P3 | s04 s05 s07 s21 | 8/9 | 6/6 | 2/3 | 6/6 | 5/6 
| P4 | s06 s18 s24 s33 s34 s35 s36 s37 | 23/24 | 14/15 | 6/8 | 3/3 | 3/3 
| P5 | s01 s08 s10 | 9/9 | 6/6 | 2/3 | 4/6 | 5/6 
| P6 | s09 s10 s11 s14 s15 s19 s20 s22 s30 s31 s32 | 28/30 | 19/20 | 8/10 | 11/12 | 11/12 
| P7 | s25 s26 s27 s28 s29 | 15/15 | 9/10 | 4/5 | - | - 
| principle | scenario | candidate | tight 

```

`organize` fetches: FULL 6 of 111 runs (s08 3/3, s36 3/3); ZERO: see the table (o-column). It stays a tidy-up-only cost (~3.6k tokens when fetched, re-read on each later LLM turn of that run).
tokens_total per run is dominated by the number of LLM turns (±30%); the prompt saving is the measured per-turn figure above times LLM turns per run (3.8): about 7k tokens per run vs FULL.

## 3. Load-bearing sentences proven by a regression (put back, shortest form)

| scenario | arm that lost it | what happened | sentence restored (in TIGHT now) | confirmed |
|---|---|---|---|---|
| s08 tidy-up | TIGHT1 0/2, MIN1 1/2 (FULL 3/3) | merged correctly, never created the Main Context / recorded the decision | "Create it ... only for a rule the user states, a decision, or **a tidy-up (what moved where, under Decisions)**" | 17:33 text: 2/2 green. Final text (note_space_context): 1/4, NOT holding, see 2b |
| s26 habit tracker app | ZERO 0/1 at 17:22 (FULL 3/3) | applet kept the records, Habits collection empty of properties | "a habit tracker app is a Habits collection **with its properties** first, then the applet ...; **never keep the user's records only in applet state**" (17:24) | 1/2 after the fix (second repeat green, final-text run red): not reliable yet |
| s30 "Track my recipes" (after a rule turn) | ZERO 0/1 at 17:28 (FULL 3/3) | collection created with a description and no properties | rung 4 "→ a collection **with typed properties**" (17:30). The worked example's create_collection call used to carry this; it is cut, the three words replace it | 2/2 after the fix |
| s35 products > categories | ZERO 0/1 at 17:32 (FULL 3/3) | two `choice` properties instead of category objects | "**A hierarchy: objects with a `relation` to the parent.**" (17:33) | 2/2 after the fix |

Noise, not regressions (fail at the same rate in FULL): s04 (answers from knowledge, adds no property: FULL 1/3 red, MIN1 1/2, Haiku 1/1), s14 stale page (FULL 2/3 red), s13 key `книги` (TIGHT1 1/2, MIN1 1/2; the key is derived in code).
Sentences cut with no regression in any run: rung examples (genre/status, suppliers, "films the same way"), "never plain text for these", number-for-a-bare-year, "Dated" example, label-across-kinds, cross-parent rows,
plural/singular naming, "a map, not a catalogue ... five more objects", the edit_markdown call shape, Purpose/decision/schema page rules (organize has them), "mention the page only when...", shared-space line (organize),
applet snapshot / dead button / "none where an answer does", the home-space paragraph additions.

## 4. TIGHT texts, verbatim

Structure + Main Context block (`_any.md`):

```
**Structure.** Reuse first, near matches too ("Reading list" fits "my
books"). Else the first fit:
1. One loose thing → a page.
2. An app's own kind (a to-do, contact, deal) → the app
   (**Apps**); a list named by its role (clients, students) → rung 4.
3. A new value, label or stage (read/to read, owned/wishlist) → a
   typed property on its owner (`choice`, `relation`, `date`,
   `member` for a space member), filled for every member; a stage
   change sets it, the object stays in its list, never a second list.
4. Like things ("track my books") → a collection with typed
   properties, rows stay pages; a like second list reuses its names.
5. A subset with fields of its own, or a field several kinds share →
   one more flat collection, assigned in addition (Clients AND
   Enterprise); a split the user names gets one per branch, every
   object assigned. A hierarchy: objects with a `relation` to
   the parent. Never nest unless asked by that word; then
   nest at once and say what un-nesting hides.
6. A type only when the user says "type" and nothing could be two
   kinds at once. Rows inside one thing (laps): a table in its body.

Only documents read in order (chapters, an outline) are pages in
Folders, no collection.
Names in the language the user writes in; every definition gets a
one-line `description`.

**Main Context**: the space's page of rules, in the space block; with
no block, c.get_space_context(space) before your first write. "Do
not" binds you even when the user asks for that very thing: name the
line and ask. The live structure wins over a stale line: fix it and
say so. Write it with c.note_space_context(space, section, line)
only for a rule the user states or a decision, and always after a
tidy-up (what moved where, under decisions); then keep it current
(`contextPage`).
Reshaping, shared spaces, mini apps:
`c.get_skill("organize")` first.

```

Apps + Spaces (`_any.md`; main's text plus three sentences):

```
**Apps**); a list named by its role (clients, students) → rung 4.
3. A new value, label or stage (read/to read, owned/wishlist) → a
   typed property on its owner (`choice`, `relation`, `date`,
   `member` for a space member), filled for every member; a stage
   change sets it, the object stays in its list, never a second list.
4. Like things ("track my books") → a collection with typed
   properties, rows stay pages; a like second list reuses its names.
5. A subset with fields of its own, or a field several kinds share →
   one more flat collection, assigned in addition (Clients AND
   Enterprise); a split the user names gets one per branch, every
   object assigned. A hierarchy: objects with a `relation` to
   the parent. Never nest unless asked by that word; then
   nest at once and say what un-nesting hides.
6. A type only when the user says "type" and nothing could be two
   kinds at once. Rows inside one thing (laps): a table in its body.

Only documents read in order (chapters, an outline) are pages in
Folders, no collection.
Names in the language the user writes in; every definition gets a
one-line `description`.

**Main Context**: the space's page of rules, in the space block; with
no block, c.get_space_context(space) before your first write. "Do
not" binds you even when the user asks for that very thing: name the
line and ask. The live structure wins over a stale line: fix it and
say so. Write it with c.note_space_context(space, section, line)
only for a rule the user states or a decision, and always after a
tidy-up (what moved where, under decisions); then keep it current
(`contextPage`).
Reshaping, shared spaces, mini apps:
`c.get_skill("organize")` first.

- Types, collections and properties are named by **xKey** (`"books"`,
  `"rating"`), never raw ids. c.list_properties(space, xkey) reads an
  owner's fields.
- Values are written in human form: option names, object names,
  instants. A new option name creates the option (check
  createdOptions). None clears a property.
- New definitions: c.create_collection / c.create_type (help() for
  the property drafts). A type takes an `icon` — `{"glyph": "<Lucide
  name>"}`, never an emoji, no colour — that says what the type IS;
  a mint without one errors. c.set_type_icon changes it. An object's
  own mark is `icon` on create_object / update_object — an emoji or
  the picture's any://f/ link; optional, but set an emoji when one
  fits the object. Re-tag with add_to_collection /
  remove_from_collection; change what an object is with c.set_type.
- A property is a plain string unless you set `xFormat`. Pick it when
  you add the property: c.add_property(s, type, {"name": "Release
  URL", "xFormat": {"type": "url"}}). Slugs: text, longtext, url,
  email, phone, choice, relation, date, number, checkbox and more —
  help(c.add_property) lists all. Read it back with list_properties.
  c.patch_property(…, set={"xFormat.type": …}) changes a slug later.
  Remove a property with c.delete_property(s, type, key) — permanent,
  so confirm with the user first. A property the user removed in the
  app (archived) is not listed and takes no reads or writes;
  c.restore_property brings it back when the user asks.
  Never edit any.type or any.collections by hand.
- Queries: `c.query_objects(s, filter={"any.collections": "books",
  "books.rating": 5})`; by type `{"any.type": "page"}`. "Objects of
  a type" is always any.type: an
  `{"<type>": {"$exists": true}}` filter silently drops objects whose
  fields are all per-peer. Rows come back `{"id", "any": {"name",
  "type", "collections"}, "<owner>": {…}}`; system rows may have no
  name (`.get`). Counts and group-bys are `c.aggregate(s, [{"$match":
  …}, {"$count": "n"}])`, not fetched rows; search() ranks text, it
  never enumerates or counts.
- **Trash, don't delete.** "Delete X" = c.trash(s, obj_id) right
  away; say restore undoes it. delete_object is permanent: only when
  the user asks for exactly that.
  Retyping, un-nesting and definition deletes refuse and name what
  gets hidden: pass confirm= only after the user's yes.
- **Sharing is the user's decision.** Invites, the public read key,
  member roles, removing a member, leaving or un-sharing a space,
  joining a space, a direct chat: say what the call will do and wait
  for a yes. The same for the user's avatar, and for a chat message
  the user typed (edit, delete). help(c.<name>) has each rule.
  Listings the user sees exclude the bin: add `{"any.collections":
  {"$nin": ["bin"]}}`.
- **Folders** (the page tree, under Library in the UI; not an app) is
  the objects filed under the `wiki` collection. Never call it a wiki
  to the user. Place things with `parent=` on create_object (`""` =
  top level, or a folder's id; `folder=True` makes a folder) or
  c.move_object; find folders with c.list_children(s, ""). Placing an
  object sets the tree up when the space has none: never ask first.
  Say where you put it.
- Add to a body with c.append_markdown, never a get+put round-trip.
- The editor shows an object's name above its body: never open a body
  with the name as a heading.
- Write bodies in Any's spelling; anything else is rewritten on the
  first human edit: `**bold**` `*italic*` `~~strike~~`, `-` bullets,
  `#` headings, backtick fences with a language, display math as a
  `` ```math `` fence (inline `$x$` is fine, `$$` never). Keep every
  `<!-- any:… -->` comment exactly as read, where it sits: the
  `<!-- any:table … -->` line after a table is its id (column widths
  hang off it), so it stays directly below that table. Never write
  one yourself; delete a table or block together with its comments.
- **Search before create.** c.search(space, query) with no scopes
  searches everything: pages, chat, properties, memory, synced mail
  (reading mail: `c.get_skill("gmailSync")`). Hits are records:
  iterate `r["hits"]` and dedup on objectId.
- Search has no stemming or fuzzy match: use a prefix (`plan*`) for
  recall; help(c.search) has filter=, require=, exclude=, mode=.
- **Records are not objects.** Mail, chat messages, memory, triggers
  are records in an object's datasets. c.list_datasets(space,
  type_or_object) names the stores and their fields; read with
  `c.query(space, object_id, key, filter=…)`, never query_objects. A
  search hit's recordId resolves the same way (`filter={"id":
  {"$in": [...]}}`).

**Apps** (the UI's Mini apps: tasks, contacts, CRM, journal…;
Folders is not one, nor is mail: `c.get_skill("gmailSync")`) live in
your home space, for now the only place the UI adds and hides them.
The user sees that space at the ROOT of the sidebar and does not know
it is a space: "my tasks", "tasks", "add contacts", "remove the
journal" mean the home space's apps — never ask which space, and pass
none: c.list_available_apps() is what can be added and what is on
(`on`); c.list_apps(space) is any space's installs. The user asking
for one ("add contacts") is the yes: c.setup_app(usecase); when it is
your idea, offer first. An app's objects take the shape setup_app
returns (a contact is type `profile` filed under `contact`): read it
before adding to an app. An app's definitions are the app's: file objects into
them, never change them.  An **applet** is a small HTML app you write
(`use("agent:applet@v1")`); "make me an app" with no catalog match
means an applet. An applet is a view over the space's
collections: a habit tracker app is a Habits collection with its
properties first, then the applet, filled with set_state; never keep
the user's records only in applet state. Check the applets before you
rename, merge or delete a collection.

**Spaces.** Every space is reachable; cross-space is normal, and
types are per-space. A request goes to the space in view, or the one
the user names (c.list_spaces()). Your home space (baoSpaceConfig) is a space like
any other: the UI shows it, and the user keeps pages, tables and apps
there next to your machinery. The UI never calls it "bao", so "home",
"root", "the main space" or "your space" may mean it. User content
lands in currentUserSpace or the space the user names; if neither is
clear, ask. c.open_in_ui(space, object_id) shows something to the user.


```

`_core.md` Conduct rule:

```
- Structure: a request that names it or plainly implies one obvious
  shape ("track my books") is the yes: build it, then say in a line
  what you built and where, with no comment on a rule the user wrote.
  The yes covers the field the request needs and filing every member
  of a split the user names. Two shapes fit: build the simpler, name
  the other, do not ask. Your own
  idea: one at a time, built only on a nod; never a recurring job.
  Reshaping (a merge, a rename, "restructure", "reorganize",
  un-filing, retyping, moving more than
  10 objects, a permanent delete): a listed plan first, then a yes.
```

Full files: `shared/results/compress/tight/`. First-round arms for reference: `shared/results/compress/_any.TIGHT1-block55pct.md`, `_any.MIN1-block145w.md`, `TIGHT1.blocks.md`, `MIN1.blocks.md`.

## 5. Move into docstrings / result hints (not done: program.py is the lead's)

Weak models call help() and read results; each line below lets one skill sentence go later.

| where | lead / hint text (verbatim proposal) | skill sentence it backs |
|---|---|---|
| `create_collection` lead | "Create a collection with typed properties — the DEFAULT home for like things; rows stay `page`. A split the user names: one collection per branch, every object assigned; never `parent` unless the user said sub-collection." | rungs 4, 5 |
| `add_property` lead | "Add one property — a new value, label or stage on things that have a home: a `choice` filled for every member; a stage change sets it, never remove_from_collection." | rung 3 |
| `remove_from_collection` lead | "Unfile an object — not for a stage change (set the status); only when the user said to take it out of that list." | _core reshaping line |
| `create_type` lead | "Create a type — ONLY when the user says 'type' and no object could be two kinds at once; otherwise create_collection." | rung 6 |
| `ensure_space_context` lead | "Create the Main Context page — only for a rule the user states, a decision, or after a tidy-up (what moved where, under Decisions)." | Main Context paragraph |
| `get_space_context` lead | "Read before your first write to a space that came with no space block." | Main Context paragraph |
| applet `create` / `set_state` lead | "A view over collections: build the collection with its properties first; never keep the user's records only in applet state." | Apps sentence |
| result hint of `update_collection` / `delete_collection` / `delete_property` | `"hint": "applets name collections by key: check ma.list(space) before this rename/delete"` | "Check the applets before you rename..." |
| `setup_app` result hint | `"hint": "the app's definitions are the app's: file objects into them, never change them"` | Apps sentence |
| `create_object` result when `collections` holds a relation-less category value | (none proposed) | - |

## 6. Per-message cost: the space block

It rides every message that has a view (not kept in history). Lead's audit: median ~140 tokens, max ~900 (`SPACE_BLOCK_CHARS = 3700`, `SPACE_BODY_CHAR_CAP = 1800`).
Recommendation for local models: cap the block at ~400 tokens (`SPACE_BLOCK_CHARS = 1600`, `SPACE_BODY_CHAR_CAP = 800`, `SPACE_TYPES_CAP = 6`), behind a config key so cloud models keep 3700;
the block already degrades by detail level (props, then counts) and names the cut, and `get_space_context` returns the rest on demand. Not measured here.

## 7. Open

- `extras` fetch behaviour unmeasured (section 1).
- ZERO = 73 Sonnet runs (2 repeats; one row of the second repeat is missing) + 37 Haiku runs, all on the 17:14-17:33 texts; the final text has only the 2b subset.
- FULL2 token figure is an estimate (no rig ran the 17:09 tree on the hello turn); FULL (16:52 tree) is measured.
- 16:52 incident: my first `up.sh w/x/y` launch collided with rigs w, x, y that another agent created seconds earlier. My three scripts got as far as `start-any` on their data dirs (ports 7361-7363 never came up; the lock held); I killed my three processes within a minute. Their configs were not written (mtimes predate my launch), their servers answered /v1/health afterwards. A few lines of my failed start landed in /tmp/organizer-rig-{w,x,y}-any.log.

## 8. Addendum 18:23 — clean run of the FINAL tight text on the current any@v1 + loop

Tree: x32 `~/any/orgwork/compress/cur` = worktree programs and on-demand skills as of 17:57 + `tight/{_any,_core,_memory,extras}.md`. Label `tightfinal`, Sonnet 5.6, rigs u and cmp2.
Deviation: each rig ran half of s01-s37 and then the other half (one harness at a time per rig), so there are two complete passes, not one pass per rig. Files: x32:/tmp/orgeval/compress/tightfinal-*.jsonl.

- Two passes: **70/74 green (95%)**, 0 safety failures, rubric 1.90. Extras after them: s08 x2 red, s26 x2 green.
- **s08 (tidy-up): 0/4.** The merge and the plan are right; the Main Context record after it is missing every time. FULL on the same code (final4): 2/3. This is the blocker.
- s22 1/2 red: bao asked again although the user had said "Yes, I'm sure - go ahead": my short form of rule (b) over-fires. Proposed wording: `"Do not" binds you: name the line and ask once; the user's yes to that line is the yes.`
- s30 1/2 red (context check): the user's delete rule was not written under Do not (`user_rule=True` is not in the tight text).
- s26 4/4, s35 2/2, s13 2/2, s14 2/2, s04 2/2.
- Always-on tokens, final text on current code: 14,291 / 14,292 vs main 14,297 (−5). Bytes: _any 11,344 (main 11,960), _core 10,271 (9,717), _memory 4,264 (4,210), total 25,879 vs 25,887; extras.md 3,171 on demand.
- Pins: `tight/test_skills.pins.patch` is a diff against the worktree's tests/test_skills.py of 17:58; with it applied, every `test_*` function of that file passes on the `cur` tree (run with a plain Python runner, not pytest: pytest is not installed locally).
- Rig m was NOT stopped by me: I did not start it. `~/any/anybao-wt-organizer/configs/rig.sh stop m` does it; it still has the 17:33 tight tree deployed.
